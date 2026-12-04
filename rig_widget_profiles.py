# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared animator shapes for non-UMA rigs. Visual changes only."""
import json
import re

from . import uma_widget_design as design, uma_widget_layout as layout
from . import uma_hand_widget_fit as hand_fit, uma_head_widget_fit as head_fit
from . import uma_rig_colors as colors

VERSION = 'Animator-Profiles-1'

BODY = dict(master='master', root='root', cog='cog', hips='hips', pelvis='hips',
            spine='spine', spine1='spine', chest='chest', neck='spine', head='head')
ROLL = dict(foot_master_ik='foot_master', foot_ik_pivot='foot_ik', heel_roll='heel_roll',
            ball_roll='ball_roll', toe_roll='toe_roll', hand_ik='hand_ik',
            elbow_pole='pole', knee_pole='pole', fingers='fingers')
LIMB = {'clavicle', 'upper_arm', 'upperarm', 'forearm', 'hand', 'thigh', 'shin', 'calf', 'foot', 'toe'}
AE_COMPONENTS = {'AE_BIPED_IK_L_E1', 'AE_BIPED_IK_R_E1',
                 'AE_BIPED_IK_LL_E1', 'AE_BIPED_IK_LR_E1'}
FGO = re.compile(r'SR_CTRL_FGO36_(ARM|LEG)_([LR])_(FK_[012]|IK_Target|IK_Pole)$')
SIMPLE_SCALE = dict(master=(1.65,)*3, root=(1.35,)*3, cog=(1.1,)*3, hips=(1.,)*3,
                    chest=(.95,)*3, spine=(.85,)*3, head=(.85,)*3,
                    fk=(.88,.94,.88), finger_fk=(.65,.78,.65), hand_ik=(.78,1.02,.78),
                    foot_master=(.62,1.12,.62), foot_ik=(.7,.86,.7), pole=(.79,)*3,
                    heel_roll=(.65,)*3, ball_roll=(.58,)*3, toe_roll=(.5,)*3,
                    fingers=(.72,.60,.72), hair_fk=(.54,.70,.54),
                    ear_fk=(.60,.78,.60), tail_fk=(.66,.82,.66), generic=(.68,)*3)


def classify(bone):
    """Known generated controls only. Never assign display shapes to native or solver bones."""
    if not bone.get('saberrig_generated') or not bone.name.startswith('SR_CTRL_') or bone.use_deform:
        return None
    component = str(bone.get('saberrig_component', ''))
    role = str(bone.get('saberrig_semantic_role', '')).lower()
    parts = role.split('.')
    side = next((p.upper() for p in parts[1:] if p in ('l', 'r')), '')
    if component == 'AE_BIPED_FOUNDATION':
        base, _, side = bone.name.removeprefix('SR_CTRL_AE_').partition('.')
        base = base.lower()
        key = BODY.get(base, 'fk' if base in LIMB else '')
        return (key, side, base) if key else None
    if component in AE_COMPONENTS:
        m = re.fullmatch(r'SR_CTRL_AE_IK_(Hand|Foot|ElbowPole|KneePole)\.([LR])', bone.name)
        if m:
            base, side = m.groups()
            return ('pole' if base.endswith('Pole') else 'hand_ik' if base == 'Hand' else 'foot_master',
                    side, base.lower())
        return None
    if bone.get('saberrig_kind') != 'CTRL' or not component:
        return None
    if component == 'FGO36_IKFK':
        match = FGO.fullmatch(bone.name)
        if not match:
            return None
        limb, side, tag = match.groups()
        key = 'fk' if tag.startswith('FK_') else 'pole' if tag == 'IK_Pole' else (
            'hand_ik' if limb == 'ARM' else 'foot_master')
        return key, side, limb.lower()+'.'+tag
    if parts[0] == 'body':
        base = parts[-1]
        return BODY.get(base, 'generic'), '', base
    if parts[0] in ('hair', 'ear', 'tail') and parts[1:] == ['fk']:
        return parts[0]+'_fk', side, parts[0]
    if parts[0] == 'finger_fk':
        return 'finger_fk', side, 'finger'
    if parts[0] in ROLL:
        return ROLL[parts[0]], side, parts[0]
    if parts[0] in LIMB:
        return 'fk', side, parts[0]
    return 'generic', side, parts[0]


def has_controls(arm):
    return any(classify(b) for b in arm.data.bones) if arm and arm.type == 'ARMATURE' else False


def canonical(obj, catalog):
    """Validate actual geometry before migrating; names or ownership flags alone are not enough."""
    if obj is None or obj.type != 'MESH' or obj.library or obj.override_library or not design.managed_shape(obj):
        return False
    for name in sorted(catalog, key=len, reverse=True):
        if obj.name == name or re.fullmatch(re.escape(name) + r'[._]\d{3,}', obj.name):
            return design.matches_geometry(obj, catalog[name])
    return False


def _fit(arm, pb, key, base, metrics, hands, crown):
    b = pb.bone
    source = layout.source(arm, b)
    # Specialized AE/FGO own their rest axes. Keep local Y; do not inherit UMA's
    # PMX-specific roll or offset unless generic finger/anatomical data proves it.
    if not str(b.get('saberrig_component', '')).startswith(('AE_', 'FGO')):
        measured = hand_fit.plan(arm, pb, key, hands)
        if measured is not None:
            return measured
    if key == 'head' and crown is not None:
        measured = head_fit._crown(b, crown, None)
        if measured is not None:
            return measured
    s = layout.length(b.length)
    if not s:
        return None
    # A short IK target or pole bone is only a transform pivot. For specialized
    # rigs, derive useful display size from the mapped FK chain instead.
    side = pb.name[-1] if pb.name.endswith(('.L','.R')) else None
    reference = source
    if b.get('saberrig_component') in AE_COMPONENTS and side:
        stem = ('Hand' if key == 'hand_ik' else 'Foot' if key == 'foot_master'
                else 'Forearm' if base == 'elbowpole' else 'Calf')
        reference = arm.data.bones.get('SR_CTRL_AE_'+stem+'.'+side)
    elif b.get('saberrig_component') == 'FGO36_IKFK' and key != 'fk':
        limb, side, _ = FGO.fullmatch(pb.name).groups()
        ref = arm.data.bones.get(f'SR_CTRL_FGO36_{limb}_{side}_FK_{1 if key == "pole" else 2}')
        reference = layout.source(arm, ref) if ref is not None else None
    t = layout.length(getattr(reference, 'length', None)) or s
    if key in ('hand_ik','foot_master','foot_ik','fingers'):
        s = min(max(t, .55*s), 3.5*s)
    if key == 'pole':
        s = max(.45*s, min(.42*t, 1.4*s))
    if key in ('master','root','cog','hips','spine','chest','head') and base != 'neck' and metrics.get('torso'):
        plan = layout.plan(key, pb.name, s, t, metrics)
        if plan is not None:
            return plan
    return dict(scale=[s*v for v in SIMPLE_SCALE[key]], translation=[0.,0.,0.],
                bone_size=False, rotation=[0.,0.,0.])


def _color(pb, key, side):
    # Keep existing user palettes and avoid writing persistent display changes
    # onto a shared armature datablock.
    if (pb.color.palette != 'DEFAULT' or pb.bone.color.palette != 'DEFAULT'
            or pb.get(colors.BACKUP) is not None):
        return
    category = ({'master':'GLOBAL','root':'GLOBAL','cog':'GLOBAL','hair_fk':'HAIR',
                 'ear_fk':'EAR','tail_fk':'TAIL'}.get(key)
                or {'L':'LEFT','R':'RIGHT'}.get(side)
                or ('BODY' if key in BODY.values() else 'AUX'))
    pb[colors.BACKUP] = json.dumps(colors._read(pb.color))
    rgb = colors.PALETTE[category]
    col = pb.color
    col.palette = 'CUSTOM'
    col.custom.normal = tuple(v/255 for v in rgb)
    col.custom.select = tuple(min(1., v/255+.16) for v in rgb)
    col.custom.active = tuple(min(1., v/255+.30) for v in rgb)


def refresh(arm, *, widget_factory, legacy_catalog, is_display_animated):
    rows = [(pb, r) for pb in arm.pose.bones if (r := classify(pb.bone))]
    if not rows:
        return 0
    if not all(x.is_editable and not x.library and not x.override_library for x in (arm, arm.data)):
        raise RuntimeError('Refresh requires a local rig')
    if arm.data.users != 1 or arm.mode not in ('OBJECT','POSE'):
        raise RuntimeError('Refresh requires a single-user rig in Object or Pose Mode')
    if is_display_animated(arm):
        return 0
    catalog = {**legacy_catalog, **{design.PREFIX+k:v for k,v in design.geometry().items()}}
    metrics = layout.anatomy(arm)
    hands = hand_fit.collect(arm)
    crown = head_fit.collect(arm)
    named = {base: pb.bone for pb,(key,side,base) in rows if not side and key in BODY.values()}
    if not crown and named.get('head') and (pelvis := (named.get('hips') or named.get('pelvis'))):
        head = named['head']
        up = head.head_local - pelvis.head_local
        axes = hand_fit._basis(up, head.matrix_local.to_3x3().col[0].copy())
        torso = layout.length(up.length)
        if axes is not None and torso:
            crown = dict(head=head, axes=axes, torso=torso)
            metrics = {**metrics, 'torso': torso}

    widgets = None
    count = 0
    verified = {}
    for pb,(key,side,base) in rows:
        old = pb.custom_shape
        if pb.custom_shape_transform is not None:
            continue
        if old is not None:
            if old not in verified:
                verified[old] = canonical(old, catalog)
            if not verified[old]:
                continue
        desired = _fit(arm, pb, key, base, metrics, hands, crown)
        if desired is None:
            continue
        state = layout.state(pb)
        # Preserve a manually fitted legacy shape as a unit: replacing just
        # its geometry under the user's offsets would still change its appearance.
        defaults = LEGACY_SCALES.get(key, ())
        legacy = next((x for x in defaults if layout.equal(state, dict(
                      scale=x, rotation=(0,)*3, translation=(0,)*3, bone_size=True))), None)
        if old is None:
            # Empty visual slots still preserve any explicit transforms.
            legacy = next((x for x in ((1.,)*3,) if layout.equal(state, dict(
                          scale=x, rotation=(0,)*3, translation=(0,)*3, bone_size=True))), None)
        if old is not None and legacy is None and pb.get(layout.SNAPSHOT) is None:
            continue
        if widgets is None:
            widgets = widget_factory()
        if (legacy is not None or pb.get(layout.SNAPSHOT) is not None):
            if layout.apply(pb, desired, legacy or (1.,)*3, True) == 'CUSTOM':
                continue
        pb.custom_shape = widgets[key]
        _color(pb, key, side)
        count += 1
    arm['saberrig_widget_library_ready'] = bool(count)
    arm['saberrig_widget_library_version'] = VERSION
    arm['saberrig_widget_control_count'] = count
    arm['saberrig_widget_object_count'] = len(widgets or ())
    return count


LEGACY_SCALES = dict(
    fk=tuple((x,)*3 for x in (.7,.9,1.,.92,1.1,.95)),
    hand_ik=((1.35,)*3,(.65,)*3), foot_master=((1.35,)*3,(.65,)*3),
    foot_ik=((.68,)*3,), pole=((1.8,)*3,(.65,)*3), finger_fk=((.44,.72,.44),(.85,)*3),
    fingers=((.86,)*3,), head=((.92,)*3,), master=((2.5,)*3,), root=((1.75,)*3,),
    cog=((1.45,)*3,), hips=((1.05,)*3,), spine=((1.15,)*3,(.82,)*3), chest=((1.2,)*3,),
    heel_roll=((.90,)*3,), ball_roll=((.78,)*3,), toe_roll=((.72,)*3,), generic=((.85,)*3,))
