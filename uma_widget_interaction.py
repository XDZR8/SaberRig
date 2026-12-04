# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded rest-space control density and reversible native wire thickness."""
import json
import math

ENABLED = 'saberrig_uma_widget_ergonomics'
BACKUP = 'saberrig_uma_widget_wire_snapshot'
MAX_PER_FAMILY = 256
FAMILIES = {'FINGER_CONTROLS': 'finger_fk', 'UMA_HAIR_FK': 'hair_fk'}
WIDTHS = {'master': 2.8, 'root': 2.3, 'cog': 2.5, 'hips': 2., 'spine': 1.8,
          'chest': 2., 'head': 2., 'hand_ik': 2.2, 'foot_master': 2.2,
          'fk': 1.8, 'pole': 1.5, 'foot_ik': 1.6, 'fingers': 1.8,
          'heel_roll': 1.2, 'ball_roll': 1.2, 'toe_roll': 1.2,
          'finger_fk': 1., 'hair_fk': 1., 'ear_fk': 1.2, 'tail_fk': 1.2}


def _segment(b):
    try:
        h,t = tuple(map(float,b.head_local)),tuple(map(float,b.tail_local))
        if len(h)!=3 or len(t)!=3 or not all(math.isfinite(x) for x in h+t):
            return None
        size = math.dist(h,t)
        if size <= 1e-12:
            return None
        return tuple((x+y)*.5 for x,y in zip(h,t)), size
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def collect(arm):
    """Return per-control density ratios from actual source segment midpoints.

    Compare only like families and distinct source bones. Skip oversized or
    ambiguous families rather than making an unbounded proximity pass.
    """
    groups = {}
    for pb in arm.pose.bones:
        b = pb.bone
        family = FAMILIES.get(b.get('saberrig_component'))
        if not family or not b.get('saberrig_generated') or b.get('saberrig_kind') != 'CTRL':
            continue
        role = str(b.get('saberrig_semantic_role',''))
        if family == 'finger_fk':
            tokens = role.split('.')
            if len(tokens)!=4 or tokens[0] not in ('finger','finger_fk') or tokens[2] not in ('L','R') or tokens[3] not in ('1','2','3'):
                continue
            family += '.'+tokens[2]
        src = arm.data.bones.get(str(b.get('saberrig_source_bone','')))
        if src is None or src.get('saberrig_generated'):
            continue
        seg = _segment(src)
        if seg:
            groups.setdefault(family, []).append((pb.name,src.name,*seg))
    result = {}
    for rows in groups.values():
        if len(rows)>MAX_PER_FAMILY or len({r[1] for r in rows})!=len(rows):
            continue
        for name,src,mid,size in rows:
            nearest = min((math.dist(mid,other)/min(size,length) for _,s,other,length in rows if s!=src),default=math.inf)
            if math.isfinite(nearest):
                result[name] = nearest
    return result


def refine(name, role, target, ratios):
    """Compact crowded segments around the existing visual midpoint.

    Run before mesh clearance; do not touch global/limb controls or rotation.
    A rest midpoint heuristic is not a viewport overlap solver.
    """
    if target is None or role not in ('finger_fk','hair_fk') or target.get('bone_size'):
        return target, 'NOT_APPLICABLE'
    ratio = ratios.get(name)
    if ratio is None or not math.isfinite(ratio) or ratio >= .85 or ratio < 0:
        return target, 'SPACED_OR_UNKNOWN'
    try:
        scale = list(map(float,target['scale']))
        offset = list(map(float,target['translation']))
        if len(scale)!=3 or len(offset)!=3 or min(scale)<=0 or not all(math.isfinite(x) for x in scale+offset):
            return target, 'INVALID_PLAN'
        # Never narrow below 78%, or shorten below 82%. Preserve midpoint
        # of the canonical segment (Y bounds .04 ... .88).
        f = max(0.,min(1.,ratio/.85))
        radial = .78+.22*f
        axial = .82+.18*f
        offset[1] += .46*scale[1]*(1.-axial)
        scale = [scale[0]*radial,scale[1]*axial,scale[2]*radial]
        return dict(target,scale=scale,translation=offset), 'COMPACTED'
    except (KeyError,TypeError,ValueError,OverflowError):
        return target, 'INVALID_PLAN'


def _same(a,b):
    return math.isclose(a,b,rel_tol=1e-5,abs_tol=1e-5)


def _valid(value):
    return isinstance(value,(int,float)) and math.isfinite(value) and 1. <= value <= 16.


def wire(pb, role, enabled):
    """Preserve custom width; restore only the last untouched automatic value."""
    if not hasattr(pb,'custom_shape_wire_width') or getattr(pb,'custom_shape_transform',None) is not None:
        return 'UNSUPPORTED'
    current = float(pb.custom_shape_wire_width)
    if not _valid(current):
        return 'UNSUPPORTED'
    raw = pb.get(BACKUP)
    original = current
    if raw is not None:
        try:
            snap = json.loads(raw)
            original, applied = snap['original'],snap['applied']
            if not _valid(original) or not _valid(applied) or not _same(current,applied):
                return 'CUSTOM'
        except (ValueError, TypeError, KeyError):
            return 'CUSTOM'
    elif not _same(current,1.):
        return 'CUSTOM'
    if not enabled:
        if raw is None:
            return 'PRESERVED'
        target = original
    else:
        target = WIDTHS.get(role)
        if target is None or _same(current,target):
            return 'UNCHANGED'
    try:
        pb.custom_shape_wire_width = target
        if enabled:
            pb[BACKUP] = json.dumps({'original':original,'applied':float(pb.custom_shape_wire_width)},separators=(',',':'))
        else:
            del pb[BACKUP]
    except Exception:
        pb.custom_shape_wire_width = current
        raise
    return 'STYLED' if enabled else 'RESTORED'
