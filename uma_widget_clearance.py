# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative rest-mesh evidence for UMA display-only widget clearance.

Reads original mesh vertices, not evaluated modifiers or animated poses. No
writes to meshes, bones, groups, constraints, or animation. Missing, excessive
or ambiguous evidence falls back to the anatomical layout.
"""
import math
from collections import defaultdict
from contextlib import contextmanager

_DEFERRED = set()


def _key(arm):
    return arm.as_pointer() if hasattr(arm, "as_pointer") else id(arm)


@contextmanager
def defer(arm):
    key = _key(arm)
    already = key in _DEFERRED
    _DEFERRED.add(key)
    try:
        yield
    finally:
        if not already:
            _DEFERRED.discard(key)


def deferred(arm):
    return _key(arm) in _DEFERRED


ENABLED = 'saberrig_uma_mesh_clearance'
MAX_VERTICES = 350_000
MAX_POINTS = 600_000
MIN_WEIGHT = .25
MIN_POINTS = 8
ROLES = frozenset(('head','spine','chest','hips','hand_ik','foot_master',
                   'finger_fk','hair_fk','ear_fk','tail_fk'))


def _finite3(v):
    p = tuple(float(x) for x in v)
    if len(p) != 3 or not all(math.isfinite(x) for x in p):
        raise ValueError('Invalid rest vertex')
    return p


class Evidence:
    def __init__(self, status='NO_MESH', points=None, head_sources=()):
        self.status = status
        self.points = points or {}
        self.head_sources = tuple(head_sources)


def collect(arm):
    """One bounded scan per refresh, only meshes unambiguously skinned to arm.

    Source-group names are drawn from owned controls, not mesh naming rules.
    Clothing and hair are included when weighted to these original bones.
    """
    try:
        scenes = tuple(getattr(arm, 'users_scene', ()))
        if len(scenes) != 1:
            return Evidence('NO_SINGLE_SCENE')
        source_names, head_sources = set(), set()
        for b in arm.data.bones:
            if not b.get('saberrig_generated') or b.get('saberrig_kind') != 'CTRL':
                continue
            name = str(b.get('saberrig_source_bone',''))
            src = arm.data.bones.get(name)
            if src is None or src.get('saberrig_generated'):
                continue
            source_names.add(name)
            if b.get('saberrig_component') in ('UMA_HAIR_FK','UMA_EAR_FK'):
                head_sources.add(name)
        if not source_names:
            return Evidence('NO_SOURCE_GROUPS')
        inv = arm.matrix_world.inverted()
        meshes = []
        total = 0
        for obj in scenes[0].objects:
            if (obj.type != 'MESH' or obj.get('saberrig_widget') or obj.mode != 'OBJECT'
                    or getattr(obj, 'hide_viewport', False)):
                continue
            mods = [m for m in obj.modifiers if m.type == 'ARMATURE']
            if len(mods) != 1 or mods[0].object != arm or not mods[0].use_vertex_groups:
                continue
            # A mask on the modifier makes binding evidence ambiguous.
            if getattr(mods[0], 'vertex_group', ''):
                continue
            groups = {g.index:g.name for g in obj.vertex_groups if g.name in source_names}
            if not groups:
                continue
            total += len(obj.data.vertices)
            if total > MAX_VERTICES:
                return Evidence('VERTEX_BUDGET')
            meshes.append((obj, groups))
        points = defaultdict(list)
        count = 0
        for obj, groups in meshes:
            matrix = inv @ obj.matrix_world
            for v in obj.data.vertices:
                names = [groups[g.group] for g in v.groups if g.group in groups and g.weight >= MIN_WEIGHT]
                if not names:
                    continue
                p = _finite3(matrix @ v.co)
                for name in names:
                    points[name].append(p)
                    count += 1
                    if count > MAX_POINTS:
                        return Evidence('POINT_BUDGET')
        return Evidence('READY' if points else 'NO_MESH', dict(points), sorted(head_sources))
    except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError, ReferenceError):
        return Evidence('UNRESOLVED_MESH')


def matches_geometry(obj, geometry):
    """Do not fit an edited wire shape against a different canonical outline."""
    try:
        verts, edges = geometry
        mesh = obj.data
        if len(mesh.vertices)!=len(verts) or len(mesh.edges)!=len(edges) or len(mesh.polygons):
            return False
        return (all(all(math.isclose(float(a),float(b),rel_tol=1e-6,abs_tol=1e-7) for a,b in zip(v.co,p)) for v,p in zip(mesh.vertices,verts))
                and sorted(tuple(sorted(e.vertices)) for e in mesh.edges)==sorted(tuple(sorted(e)) for e in edges))
    except (AttributeError,TypeError,ValueError,RuntimeError,ReferenceError):
        return False


def _local(bone, p, angle):
    """Armature-rest point to widget axes (layout uses only local Y roll)."""
    m = bone.matrix_local
    d = tuple(p[i]-float(bone.head_local[i]) for i in range(3))
    x,y,z = (sum(float(m[i][j])*d[i] for i in range(3)) for j in range(3))
    c,s = math.cos(angle),math.sin(angle)
    return _finite3((c*x-s*z,y,s*x+c*z))


def refine(pb, role, target, evidence, geometry):
    """Return (display plan, status). No changes if fit exceeds safety bounds.

    Rings expand in their local section; palm and sole use only the skinned
    local envelope. Small secondary shapes can move to the nearer Z side.
    This is vertex-envelope clearance, not triangle collision detection.
    """
    if target is None or role not in ROLES:
        return target, 'NOT_APPLICABLE'
    if evidence.status != 'READY':
        return target, evidence.status
    try:
        src = str(pb.bone.get('saberrig_source_bone',''))
        if not src or len(evidence.points.get(src,())) < MIN_POINTS:
            return target, 'NO_LOCAL_EVIDENCE'
        sc = list(_finite3(target['scale']))
        tr = list(_finite3(target['translation']))
        rot = _finite3(target.get('rotation',(0,0,0)))
        if min(sc)<=0 or target['bone_size'] or abs(rot[0])+abs(rot[2])>1e-8:
            return target, 'UNSUPPORTED_TRANSFORM'
        # Translation is bone-local, rotation is widget-local. Project both.
        c,s = math.cos(rot[1]),math.sin(rot[1])
        origin = (c*tr[0]-s*tr[2],tr[1],s*tr[0]+c*tr[2])
        names = {src}
        if role=='head':
            names.update(evidence.head_sources)
        pts = [_local(pb.bone,p,rot[1]) for name in sorted(names) for p in evidence.points.get(name,())]
        verts = geometry[0]
        low = [min(v[i]*sc[i] for v in verts)+origin[i] for i in range(3)]
        high = [max(v[i]*sc[i] for v in verts)+origin[i] for i in range(3)]
        delta = [0.,0.,0.]
        new = sc.copy()
        if role == 'head':
            # Crown stays above the local upper envelope of head / hair.
            local = [p for p in pts if math.hypot(p[0]-origin[0],p[2]-origin[2]) <= 1.6*max(sc[0],sc[2])]
            if len(local)<MIN_POINTS:
                return target,'NO_LOCAL_EVIDENCE'
            delta[1] = max(0.,max(p[1] for p in local)+.08*sc[1]-low[1])
            if delta[1] > .85*sc[1]:
                return target,'CLEARANCE_LIMIT'
        elif role in ('spine','chest','hips'):
            # Restrict to a thin slice around the actual ring or cage.
            pad = .22*sc[1]
            local = [p for p in pts if low[1]-pad<=p[1]<=high[1]+pad]
            if len(local)<MIN_POINTS:
                return target,'NO_LOCAL_EVIDENCE'
            ax = max(abs(v[0]) for v in verts); az=max(abs(v[2]) for v in verts)
            if min(ax,az)<=0:
                return target,'UNSUPPORTED_TRANSFORM'
            if role in ('spine','chest'):
                # Uniform radial expansion, rather than only enclosing an AABB.
                ratio = max(math.hypot((p[0]-origin[0])/(ax*sc[0]),(p[2]-origin[2])/(az*sc[2])) for p in local)*1.07
                new[0]*=max(1.,ratio);new[2]*=max(1.,ratio)
            else:
                for i,a in ((0,ax),(2,az)):
                    new[i]=max(sc[i],max(abs(p[i]-origin[i]) for p in local)*1.07/a)
        elif role == 'hand_ik':
            # Do not extend toward the fingertips; only palm cross section.
            local=[p for p in pts if low[1]<=p[1]<=high[1]]
            if len(local)<MIN_POINTS:
                return target,'NO_LOCAL_EVIDENCE'
            for i,a in ((0,.32),(2,.16)):
                if i==0:
                    # Trapezoid is narrower at the wrist; use actual section width.
                    required=max(abs(p[0]-origin[0])*1.06/(.32+.20*min(1.,max(0.,(p[1]-low[1])/(high[1]-low[1])))) for p in local)
                else:
                    required=max(abs(p[2]-origin[2]) for p in local)*1.06/a
                new[i]=max(sc[i],required)
        elif role == 'foot_master':
            local=[p for p in pts if low[1]<=p[1]<=high[1]]
            if len(local)<MIN_POINTS:
                return target,'NO_LOCAL_EVIDENCE'
            # Sole plane remains parallel to anatomical roll; no pivot movement.
            delta[2]=min(0.,min(p[2] for p in local)-.04*sc[2]-origin[2])
            if abs(delta[2])>.40*sc[2]:
                return target,'CLEARANCE_LIMIT'
            new[0]=max(sc[0],max(abs(p[0]-origin[0]) for p in local)*1.06/.43)
        else:
            local=[p for p in pts if low[1]<=p[1]<=high[1]]
            if len(local)<MIN_POINTS:
                return target,'NO_LOCAL_EVIDENCE'
            # Keep longitudinal position and transverse X separation. Move only
            # the display on Z, choosing the nearer surface with a stable tie.
            positive=max(0.,max(p[2] for p in local)+.04*sc[2]-low[2])
            negative=min(0.,min(p[2] for p in local)-.04*sc[2]-high[2])
            delta[2]=positive if positive<=abs(negative)+.02*sc[2] else negative
            if abs(delta[2])>.55*sc[1]:
                return target,'CLEARANCE_LIMIT'
        if any(n>1.65*o for n,o in zip(new,sc)):
            return target,'CLEARANCE_LIMIT'
        if all(math.isclose(a,b,rel_tol=1e-6) for a,b in zip(new,sc)) and all(abs(x)<=1e-6*max(sc) for x in delta):
            return target,'ALREADY_CLEAR'
        out=dict(target)
        out['scale']=new
        out['translation']=[tr[0]+c*delta[0]+s*delta[2],tr[1]+delta[1],tr[2]-s*delta[0]+c*delta[2]]
        return out,'CLEARANCE_FIT'
    except (AttributeError,KeyError,IndexError,TypeError,ValueError,OverflowError,ZeroDivisionError):
        return target,'UNRESOLVED_LOCAL'
