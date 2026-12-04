# SPDX-License-Identifier: GPL-2.0-or-later
"""Rest-space sizing of owned UMA widgets. Never edits the rig or pose."""
import json
import math
from . import uma_widget_clearance as clearance, uma_widget_interaction as interaction

ENABLED = 'saberrig_uma_adaptive_widgets'
SNAPSHOT = 'saberrig_uma_widget_layout_snapshot'


def length(value):
    try:
        v = float(value)
        return v if math.isfinite(v) and v > 1e-12 else None
    except (TypeError, ValueError, OverflowError):
        return None


def source(arm, bone):
    b = arm.data.bones.get(str(bone.get('saberrig_source_bone', '')))
    return b if b is not None and not b.get('saberrig_generated') else None


def distance(a, b):
    try:
        return length(math.dist(tuple(a.head_local), tuple(b.head_local)))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def anatomy(arm):
    """Use named, owned control roles and their actual source links, not mesh bounds."""
    def original(name):
        b = arm.data.bones.get(name)
        return source(arm, b) if b is not None and b.get('saberrig_generated') else None
    torso = distance(original('SR_CTRL_Head'), original('SR_CTRL_Hips'))
    shoulder = distance(original('SR_CTRL_UpperArmFK.L'), original('SR_CTRL_UpperArmFK.R'))
    hip = distance(original('SR_CTRL_ThighFK.L'), original('SR_CTRL_ThighFK.R'))
    if torso:
        # Reject dubious widths, e.g. both source links refer to the same bone.
        shoulder = shoulder if shoulder and .12 * torso <= shoulder <= 1.4 * torso else None
        hip = hip if hip and .08 * torso <= hip <= 1.1 * torso else None
    return {'torso': torso, 'shoulder': shoulder, 'hip': hip}


def plan(role, name, bone_len, source_len, metrics):
    """Return absolute armature-local widget scale and local display offset.

    No world units, pose matrices or hard-coded character names are used.
    Missing or implausible evidence leaves the previous layout untouched.
    """
    b, s, t = length(bone_len), length(source_len), length(metrics.get('torso'))
    if not b or not s:
        return None
    # Controls with source lengths far outside the torso range are often
    # import artifacts; leave these on the previous bone-relative layout.
    if t and not .0001 * t <= s <= 2.5 * t and role not in ('master', 'root', 'cog'):
        return None
    z = (0., 0., 0.)
    if role in ('master', 'root', 'cog', 'hips', 'spine', 'chest', 'head'):
        if not t:
            return None
        sh = length(metrics.get('shoulder')) or .52*t
        hp = length(metrics.get('hip')) or .36*t
        if role == 'master': sc = (.69*t, .69*t, .69*t)
        elif role == 'root': sc = (.55*t, .55*t, .55*t)
        elif role == 'cog': sc = (.48*t, .22*t, .36*t)
        elif role == 'hips': sc = (max(hp*.92, .30*t), .24*t, .36*t)
        elif role == 'head':
            r = min(.29*t, max(.17*t, s*.78)); sc = (r,r,r)
            z = (0., min(.20*s,.075*t), 0.)
        elif name == 'SR_CTRL_Neck': sc = (.20*t,.20*t,.20*t)
        elif role == 'chest':
            sc = (max(sh*.84,.40*t),.30*t,.35*t)
            z = (0., min(.25*s,.07*t), 0.)
        else:
            sc = (.43*t,.30*t,.36*t)
            z = (0., min(.30*s,.07*t), 0.)
    elif role == 'fk':
        # Keep the outline inside the actual control segment.
        sc = (.92*b,.94*b,.92*b)
    elif role in ('finger_fk','hair_fk','ear_fk','tail_fk'):
        k = {'finger_fk':.66,'hair_fk':.62,'ear_fk':.82,'tail_fk':.78}[role]
        sc = (k*b,.82*b,k*b)
    elif role == 'hand_ik': sc = (.70*s,1.05*s,.70*s)
    elif role == 'pole':
        r = min(.18*s,.105*t) if t else .18*s
        sc = (r,r,r)
    elif role == 'foot_master': sc = (.62*s,1.15*s,.62*s)
    elif role == 'foot_ik': sc = (.48*s,.65*s,.48*s)
    elif role == 'heel_roll': sc = (.55*s,.52*s,.55*s)
    elif role == 'ball_roll': sc = (.56*s,.55*s,.56*s)
    elif role == 'toe_roll': sc = (.48*s,.48*s,.48*s)
    elif role == 'fingers':
        sc = (.65*s,.54*s,.65*s)
        z = (0., -.32*s, 0.)
    else:
        return None
    if not all(math.isfinite(x) and x > 0 for x in sc):
        return None
    return {'scale': list(sc), 'translation': list(z), 'bone_size': False}


def state(pb):
    return {'scale': list(pb.custom_shape_scale_xyz),
            'translation': list(pb.custom_shape_translation),
            'bone_size': bool(pb.use_custom_shape_bone_size),
            'rotation': list(getattr(pb, 'custom_shape_rotation_euler', (0.,0.,0.)))}


def equal(a, b):
    try:
        return (a['bone_size'] == b['bone_size'] and
                all(len(a.get(k,(0,0,0))) == len(b.get(k,(0,0,0))) == 3 and all(math.isclose(float(x), float(y), rel_tol=2e-6, abs_tol=1e-12)
                    for x,y in zip(a.get(k,(0,0,0)),b.get(k,(0,0,0)))) for k in ('scale','translation','rotation'))
                and all(k in a and k in b for k in ('scale','translation')))
    except (TypeError, KeyError, ValueError, OverflowError):
        return False


def write(pb, value):
    pb.use_custom_shape_bone_size = value['bone_size']
    pb.custom_shape_scale_xyz = value['scale']
    pb.custom_shape_translation = value['translation']
    pb.custom_shape_rotation_euler = value.get('rotation', (0.,0.,0.))


def apply(pb, desired, legacy_scale, legacy_bone_size, enabled=True):
    """Migrate defaults, preserve user overrides, restore only untouched fits."""
    if not all(hasattr(pb,k) for k in ('custom_shape_translation','custom_shape_scale_xyz','use_custom_shape_bone_size','custom_shape_rotation_euler','custom_shape_transform')):
        return 'UNSUPPORTED'
    if pb.custom_shape_transform is not None:
        return 'CUSTOM'
    current = state(pb)
    raw = pb.get(SNAPSHOT)
    snap = None
    if raw is not None:
        try:
            snap = json.loads(raw)
            if not isinstance(snap,dict) or not equal(snap['original'],snap['original']) or not equal(snap['applied'],snap['applied']):
                return 'CUSTOM'
        except (ValueError,TypeError,KeyError):
            return 'CUSTOM'
        if not equal(current,snap['applied']):
            return 'CUSTOM'
    if snap is None and any(abs(x)>1e-7 for x in current['rotation']):
        return 'CUSTOM'
    if not enabled:
        if snap is None:
            return 'PRESERVED'
        try:
            write(pb,snap['original'])
            del pb[SNAPSHOT]
        except Exception:
            write(pb,current)
            raise
        return 'RESTORED'
    if desired is None:
        return 'NO_EVIDENCE'
    if snap is None and not equal(current, {'scale':legacy_scale,'translation':(0,0,0),'bone_size':legacy_bone_size}):
        return 'CUSTOM'
    if snap is not None and equal(current,desired):
        return 'UNCHANGED'
    try:
        write(pb,desired)
        pb[SNAPSHOT] = json.dumps({'original':snap['original'] if snap else current,'applied':state(pb)},separators=(',',':'))
    except Exception:
        write(pb,current)
        raise
    return 'FITTED'


def _local_vector(bone, vec):
    """Rest rotation only: project armature-space vector onto local axes."""
    try:
        m = bone.matrix_local
        result = tuple(sum(float(m[i][j])*float(vec[i]) for i in range(3)) for j in range(3))
        return result if all(math.isfinite(x) for x in result) else None
    except (AttributeError, IndexError, TypeError, ValueError, OverflowError):
        return None


def _delta(a, b):
    try:
        v = tuple(float(a[i])-float(b[i]) for i in range(3))
        return v if all(math.isfinite(x) for x in v) else None
    except (AttributeError, IndexError, TypeError, ValueError, OverflowError):
        return None


def _point(bone, other):
    try:
        return _local_vector(bone, _delta(other.head_local, bone.head_local))
    except AttributeError:
        return None


def _owned(arm, name, component, role):
    b = arm.data.bones.get(name)
    if (b is not None and b.get('saberrig_generated') and b.get('saberrig_kind') == 'CTRL'
            and b.get('saberrig_component') == component and b.get('saberrig_semantic_role') == role):
        return b
    return None


def anatomical_plan(arm, pb, role, target):
    """Refine only when owned rest-space landmarks agree with local axes.

    Shape offsets and rotations are display-only; the source/control rest
    matrices, pivots, constraints and pose channels are never modified.
    """
    if target is None or role not in ('hand_ik', 'foot_master'):
        return target
    side = pb.name.rsplit('.',1)[-1]
    if side not in ('L','R'):
        return target
    bone = pb.bone
    src = source(arm,bone)
    s = length(getattr(src,'length',None))
    if not s:
        return target
    if role == 'hand_ik':
        if _owned(arm,pb.name,'ARMS_IK',f'hand_ik.{side}') is None:
            return target
        roots = {}
        for b in arm.data.bones:
            tag = str(b.get('saberrig_semantic_role','')).split('.')
            if (not b.get('saberrig_generated') or b.get('saberrig_component') != 'FINGER_CONTROLS'
                    or len(tag)!=4 or tag[0] not in ('finger','finger_fk') or tag[2:] != [side,'1']
                    or tag[1] not in ('index','middle','ring','pinky','little')):
                continue
            original = source(arm,b)
            if original is None:
                continue
            key = 'pinky' if tag[1]=='little' else tag[1]
            if key in roots and roots[key].name != original.name:
                return target
            roots[key] = original
        if len(roots)<3 or not {'index','pinky'} <= roots.keys():
            return target
        points = {k:_point(bone,v) for k,v in roots.items()}
        if any(v is None for v in points.values()):
            return target
        # All knuckle roots must be in front of the wrist along local +Y.
        if not all(.20*s <= v[1] <= 2.0*s for v in points.values()):
            return target
        x,y,z = _delta(points['index'],points['pinky'])
        span = math.hypot(x,z)
        if not .12*s <= span <= 1.6*s or abs(y) > .45*span:
            return target
        # Symmetric contour: align X with the knuckle span modulo pi, so
        # right and left hands never need a mirrored thumb assumption.
        angle = math.atan2(-z,x)
        angle = (angle+math.pi/2)%math.pi-math.pi/2
        forward = max(v[1] for v in points.values())
        out = dict(target)
        out['scale'] = [span*1.30/1.04, forward*1.12/.92, max(.35*s,.45*span)]
        out['rotation'] = [0.,angle,0.]
        return out
    if _owned(arm,pb.name,'LEGS_IK',f'foot_master_ik.{side}') is None:
        return target
    heel = _owned(arm,f'SR_CTRL_HeelRoll.{side}','LEGS_IK',f'heel_roll.{side}')
    ball = _owned(arm,f'SR_CTRL_BallRoll.{side}','LEGS_IK',f'ball_roll.{side}')
    toe = _owned(arm,f'SR_CTRL_ToeRoll.{side}','LEGS_IK',f'toe_roll.{side}')
    if any(b is None for b in (heel,ball,toe)):
        return target
    h,b,t = (_point(bone,x) for x in (heel,ball,toe))
    if any(v is None for v in (h,b,t)):
        return target
    span = t[1]-h[1]
    if not (.45*s <= span <= 5*s and math.hypot(*h) <= .08*span
            and .25*span <= b[1]-h[1] <= .95*span
            and all(math.hypot(v[0]-h[0],v[2]-h[2]) <= .15*span for v in (b,t))):
        return target
    try:
        up = _local_vector(bone, tuple(heel.matrix_local[i][2] for i in range(3)))
    except (AttributeError,IndexError,TypeError):
        return target
    if up is None or abs(up[1])>.15 or math.hypot(up[0],up[2])<.9:
        return target
    out = dict(target)
    out['scale'] = [.38*span,span/1.08,.38*span]
    out['rotation'] = [0.,math.atan2(up[0],up[2]),0.]
    return out
