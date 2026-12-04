# SPDX-License-Identifier: GPL-2.0-or-later
"""UMA-only viewport presentation. No pose, rig or animation edits."""
import json

PROFILE = 'UMA_MUSUME_MMD_HYBRID'
MODE_KEY = 'saberrig_view_mode'
SOURCE_KEY = 'saberrig_source_hide_snapshot'  # legacy edit visibility snapshot
POSE_SOURCE_KEY = 'saberrig_uma_pose_hide_snapshot'
FRONT_KEY = 'saberrig_prev_show_in_front'
COLLECTION_KEY = 'saberrig_uma_a1_technical_collections'
ACTIVE_KEY = 'saberrig_uma_a1_view'
SHAPES_KEY = 'saberrig_uma_a1_previous_show_shapes'
ACTIVE_LIMBS_KEY = 'saberrig_uma_active_limb_widgets'
HIDDEN_HAIR_HELPERS_KEY = 'saberrig_uma_hidden_hair_helper_widgets'
BOARD_KEY = 'saberrig_uma_face_board'
PRESET_KEY = 'saberrig_uma_visibility_preset'
EFFECTIVE_PRESET_KEY = 'saberrig_uma_effective_visibility_preset'
PRESETS = {
    'HEAD_FOCUS': 'Head detail', 'ALL': 'All Controls', 'BODY': 'Body', 'HANDS': 'Hands',
    'FACE': 'Face', 'SECONDARY': 'Secondary Motion', 'FEET': 'Feet',
    'ESSENTIALS': 'Essential Controls',
}


def semantic_groups(pb):
    """Classify only explicitly owned controls; keep unfamiliar shapes accessible."""
    b = pb.bone
    if not b.get('saberrig_generated'):
        return {'UNCLASSIFIED'}
    kind = str(b.get('saberrig_kind', '')).upper()
    if kind == 'MCH':
        return {'MECHANISM'}
    if kind != 'CTRL':
        return {'UNCLASSIFIED'}
    component = str(b.get('saberrig_component', '')).upper()
    role = str(b.get('saberrig_semantic_role', '')).lower()
    stem = role.split('.')[0]
    if component == 'BODY_CONTROLS':
        if role in ('body.master', 'body.root', 'body.cog'):
            return {'GLOBAL', 'BODY'}
        return {'BODY'}
    if component == 'FINGER_CONTROLS':
        return {'HANDS'}
    if component in ('UMA_HAIR_FK', 'UMA_EAR_FK', 'UMA_TAIL_FK'):
        return {'SECONDARY'}
    if component in ('ARMS_FK', 'ARMS_IK'):
        if not role:
            return {'BODY', 'UNCLASSIFIED'}
        return {'BODY', 'HANDS'} if stem in ('hand', 'hand_ik') else {'BODY'}
    if component in ('LEGS_FK', 'LEGS_IK'):
        if not role:
            return {'BODY', 'UNCLASSIFIED'}
        if stem in ('heel_roll', 'ball_roll', 'toe_roll', 'foot_ik_pivot'):
            return {'FEET'}
        if stem in ('foot', 'toe', 'foot_master_ik'):
            return {'BODY', 'FEET'}
        return {'BODY'}
    if stem in ('face', 'facial', 'eye', 'eyes', 'eyelid', 'brow', 'jaw', 'mouth'):
        return {'FACE'}
    return {'UNCLASSIFIED'}


# Only explicit generated core roles are eligible for the compact view.
# Retain the ankle rotation control: it is independent of Foot Master.
_ESSENTIAL_ROLES = {
    'BODY_CONTROLS': {'body.master', 'body.root', 'body.cog', 'body.hips',
                      'body.spine', 'body.chest', 'body.neck', 'body.head'},
    'ARMS_FK': {'clavicle', 'upper_arm', 'forearm', 'hand'},
    'ARMS_IK': {'hand_ik', 'elbow_pole'},
    'LEGS_FK': {'thigh', 'shin', 'foot'},
    'LEGS_IK': {'foot_master_ik', 'foot_ik_pivot', 'knee_pole'},
}


def essential_control(pb):
    b = pb.bone
    if not b.get('saberrig_generated') or b.get('saberrig_kind') != 'CTRL':
        return False
    component = b.get('saberrig_component')
    role = str(b.get('saberrig_semantic_role', '')).lower()
    if component != 'BODY_CONTROLS':
        role = role.split('.')[0]
    return role in _ESSENTIAL_ROLES.get(component, ())


def current_preset(arm):
    value = arm.get(PRESET_KEY, 'ALL')
    return value if isinstance(value, str) and value in PRESETS else 'ALL'


def preset_counts(arm):
    """Count eligible target controls after IK/FK filtering, without mutating."""
    names = _limb_visible_names(arm)
    counts = dict.fromkeys(PRESETS, 0)
    for pb in arm.pose.bones:
        if pb.name not in names:
            continue
        groups = semantic_groups(pb)
        if 'MECHANISM' in groups:
            continue
        if FAMILIES.get(family(pb), 0) & int(arm.get(FOCUS_KEY, 0)):
            counts['HEAD_FOCUS'] += 1
        counts['ALL'] += 1
        for key in groups.intersection(PRESETS):
            counts[key] += 1
    essential_names = _limb_visible_names(arm, force_active=True)
    counts['ESSENTIALS'] = sum(pb.name in essential_names and essential_control(pb)
                               for pb in arm.pose.bones)
    if arm.get(BOARD_KEY, False) and arm.pose.bones.get('SR_CTRL_Head'):
        counts['HEAD_FOCUS'] = max(1, counts['HEAD_FOCUS'])
    return counts


def set_preset(arm, preset):
    if not applies(arm) or not editable(arm) or arm.mode not in ('OBJECT', 'POSE'):
        raise RuntimeError('Visibility presets require a local single-user UMA rig outside Edit Mode')
    if preset not in PRESETS:
        raise ValueError('Unknown visibility preset: ' + str(preset))
    if not preset_counts(arm)[preset]:
        raise RuntimeError('No eligible controls for ' + PRESETS[preset])
    previous = arm.get(PRESET_KEY)
    had = PRESET_KEY in arm
    arm[PRESET_KEY] = preset
    try:
        return set_view(arm, 'CONTROLS')
    except Exception:
        if had:
            arm[PRESET_KEY] = previous
        else:
            del arm[PRESET_KEY]
        raise



def applies(arm):
    return arm is not None and arm.get('saberrig_profile_id') == PROFILE


def editable(arm):
    return (getattr(arm.data, 'users', 1) == 1 and
            all(getattr(x, 'library', None) is None and
                getattr(x, 'override_library', None) is None for x in (arm, arm.data)))


def _visibility_target(arm, bone):
    """Blender 5 separates PoseBone.hide from Bone.hide (edit mode)."""
    pb = arm.pose.bones.get(bone.name)
    return pb if pb is not None and hasattr(pb, 'hide') else bone


def is_hidden(arm, bone):
    return bool(_visibility_target(arm, bone).hide)


def _hide(arm, bone, value):
    _visibility_target(arm, bone).hide = bool(value)


def _snapshot_slot(arm):
    # The legacy fallback supports old API/test environments. Do not treat
    # an Edit Mode snapshot as a Pose Mode snapshot on Blender 5.
    if any(hasattr(pb, 'hide') for pb in arm.pose.bones):
        return arm, POSE_SOURCE_KEY
    return arm.data, SOURCE_KEY


def generated(bone):
    return bool(bone.get('saberrig_generated', False)) or bone.name.startswith(('SR_CTRL_', 'SR_MCH_'))


def hidden_hair_helpers(arm):
    return set(str(arm.get(HIDDEN_HAIR_HELPERS_KEY, '')).splitlines())


def shaped_names(arm):
    return {pb.name for pb in arm.pose.bones if pb.custom_shape is not None}



def active_limbs_only(arm):
    # Animator View defaults to the driven control set; All IK/FK is an
    # explicit inspection mode, not the default for new or unset rigs.
    return bool(arm.get(ACTIVE_LIMBS_KEY, True))


def _limb_visible_names(arm, *, force_active=False):
    """Hide inactive IK/FK controls; never hide a lone partial limb."""
    names = shaped_names(arm) - hidden_hair_helpers(arm)
    if not (force_active or active_limbs_only(arm)):
        return names
    groups = {}
    for pb in arm.pose.bones:
        b = pb.bone
        if (pb.name not in names or not b.get('saberrig_generated') or
                str(b.get('saberrig_kind', '')).upper() != 'CTRL'):
            continue
        component = str(b.get('saberrig_component', ''))
        if component not in ('ARMS_FK', 'ARMS_IK', 'LEGS_FK', 'LEGS_IK'):
            continue
        side = pb.name.rsplit('.', 1)[-1]
        if side not in ('L', 'R'):
            continue
        limb, mode = component.split('_')
        groups.setdefault((limb, side, mode), set()).add(pb.name)
    for limb, key in (('ARMS', 'arm'), ('LEGS', 'leg')):
        if not (arm.get(f'saberrig_{limb.lower()}_fk_built') and arm.get(f'saberrig_{limb.lower()}_ik_built')):
            continue
        for side in ('L', 'R'):
            mode = arm.get(f'saberrig_{key}_mode_{side}')
            fk = groups.get((limb, side, 'FK'), set())
            ik = groups.get((limb, side, 'IK'), set())
            if fk and ik and mode in ('FK', 'IK'):
                names.difference_update(ik if mode == 'FK' else fk)
    return names


def _preset_selection(arm):
    """Intersect task visibility with the active IK/FK display policy.

    Collection visibility stays independent. Never move or remove bones.
    If a previously selected task is no longer available, expose the full
    animator set rather than leaving only the global controls visible.
    """
    preset = current_preset(arm) if applies(arm) else 'ALL'
    names = _limb_visible_names(arm, force_active=preset == 'ESSENTIALS')
    if not applies(arm):
        return names, 'ALL'
    groups = {pb.name: semantic_groups(pb) for pb in arm.pose.bones if pb.name in names}
    base = {name for name, tags in groups.items() if 'MECHANISM' not in tags}
    if preset == 'HEAD_FOCUS':
        mask = int(arm.get(FOCUS_KEY, 0))
        focus = {name for name in base if FAMILIES.get(family(arm.pose.bones[name]), 0) & mask}
        if arm.get(BOARD_KEY, False):
            return focus | ({'SR_CTRL_Head'} & base), preset
        return (focus, preset) if focus else (base, 'ALL')
    if preset == 'ESSENTIALS':
        essential = {pb.name for pb in arm.pose.bones
                     if pb.name in base and essential_control(pb)}
        # A partial/legacy rig without recognized roles must not disappear.
        return (essential, preset) if essential else (base, 'ALL')
    if preset == 'ALL' or not any(preset in groups[name] for name in base):
        return base, 'ALL'
    return {name for name in base if groups[name].intersection({preset, 'GLOBAL', 'UNCLASSIFIED'})}, preset


def visible_names(arm):
    return _preset_selection(arm)[0]


def refresh_active_limbs(arm):
    if ISOLATE_KEY in arm:
        return
    if (applies(arm) and editable(arm) and arm.mode in ('OBJECT', 'POSE')
            and arm.get(MODE_KEY) == 'CONTROLS'
            and (active_limbs_only(arm) or current_preset(arm) == 'ESSENTIALS')):
        names, effective = _preset_selection(arm)
        if arm.get(EFFECTIVE_PRESET_KEY, effective) != effective:
            # A partial rig can lose all controls for a task when switching modes.
            # Reapply the full view only when the effective preset changes.
            set_view(arm, 'CONTROLS')
            return
        arm[EFFECTIVE_PRESET_KEY] = effective
        for b in arm.data.bones:
            # Update limb controls only; do not reset manually hidden hair, etc.
            if (b.get('saberrig_generated') and str(b.get('saberrig_kind', '')).upper() == 'CTRL'
                    and b.get('saberrig_component') in ('ARMS_FK', 'ARMS_IK', 'LEGS_FK', 'LEGS_IK')):
                _hide(arm, b, b.name not in names)


def collections(arm):
    return list(arm.data.collections_all)


def _read_snapshot(owner, key):
    raw = owner.get(key)
    if raw is None:
        return {}
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError('Invalid visibility snapshot: ' + key)
    return result


def _capture_source(arm):
    # Old Controls Only stored this same snapshot; never replace it with
    # the already-hidden source bones during migration.
    owner, key = _snapshot_slot(arm)
    snap = _read_snapshot(owner, key)
    for b in arm.data.bones:
        if not generated(b):
            snap.setdefault(b.name, is_hidden(arm, b))
    owner[key] = json.dumps(snap, ensure_ascii=False)
    if FRONT_KEY not in arm:
        arm[FRONT_KEY] = bool(arm.show_in_front)
    if hasattr(arm.data, 'show_bone_custom_shapes') and SHAPES_KEY not in arm.data:
        arm.data[SHAPES_KEY] = bool(arm.data.show_bone_custom_shapes)


def _show_technical_collections(arm):
    snap = _read_snapshot(arm.data, COLLECTION_KEY)
    for c in collections(arm):
        snap.setdefault(c.name, [bool(c.is_visible), bool(c.is_solo)])
    arm.data[COLLECTION_KEY] = json.dumps(snap, ensure_ascii=False)
    for c in collections(arm):
        c.is_solo = False
        c.is_visible = True


def _restore_technical_collections(arm):
    if COLLECTION_KEY not in arm.data:
        return
    snap = _read_snapshot(arm.data, COLLECTION_KEY)
    for c in collections(arm):
        if c.name in snap:
            c.is_visible = bool(snap[c.name][0])
            c.is_solo = bool(snap[c.name][1])
    del arm.data[COLLECTION_KEY]


def set_view(arm, mode):
    if not applies(arm) or not editable(arm):
        raise RuntimeError('UMA Animator View requires a local single-user UMA armature')
    if getattr(arm, 'mode', 'OBJECT') == 'EDIT':
        raise RuntimeError('Leave Edit Mode before changing rig visibility')
    if mode not in ('CONTROLS', 'SOURCE', 'TECHNICAL'):
        raise ValueError('Unknown UMA view: ' + str(mode))
    shapes, effective = _preset_selection(arm) if mode == 'CONTROLS' else (shaped_names(arm), None)
    if mode == 'CONTROLS' and not shapes:
        raise RuntimeError('No custom shapes found. Build controls or refresh rig widgets first')
    # Parse existing snapshots before any mutation (including legacy data).
    owner, key = _snapshot_slot(arm)
    original = _read_snapshot(owner, key)
    legacy = _read_snapshot(arm.data, SOURCE_KEY)
    _read_snapshot(arm.data, COLLECTION_KEY)
    restore_isolation(arm)
    if mode != 'TECHNICAL':
        _restore_technical_collections(arm)
    if mode in ('CONTROLS', 'TECHNICAL'):
        _capture_source(arm)
        if mode == 'TECHNICAL':
            _show_technical_collections(arm)
        for b in arm.data.bones:
            _hide(arm, b, (b.name not in shapes) if mode == 'CONTROLS' else False)
        arm.show_in_front = True
        if hasattr(arm.data, 'show_bone_custom_shapes'):
            arm.data.show_bone_custom_shapes = True
    else:
        # Source-only: restore imported hide flags and suppress all generated
        # bones. Do not modify collection choices, weights or pose matrices.
        for b in arm.data.bones:
            _hide(arm, b, True if generated(b) else original.get(b.name, is_hidden(arm, b)))
            # Restore edit visibility left behind by old versions once, using
            # the original source snapshot rather than overwriting new edits.
            if key == POSE_SOURCE_KEY and b.name in legacy and not generated(b):
                b.hide = bool(legacy[b.name])
        if key in owner:
            del owner[key]
        if SOURCE_KEY in arm.data:
            del arm.data[SOURCE_KEY]
        if FRONT_KEY in arm:
            arm.show_in_front = bool(arm[FRONT_KEY])
            del arm[FRONT_KEY]
        if SHAPES_KEY in arm.data:
            arm.data.show_bone_custom_shapes = bool(arm.data[SHAPES_KEY])
            del arm.data[SHAPES_KEY]
    if effective is not None:
        arm[EFFECTIVE_PRESET_KEY] = effective
    arm[MODE_KEY] = mode
    arm[ACTIVE_KEY] = True
    return len(shapes)


def reapply(arm, default=False):
    """Explicit builder/refresh boundary; never run from a frame handler."""
    if not applies(arm) or not editable(arm):
        return
    mode = arm.get(MODE_KEY, 'SOURCE')
    if arm.get(ACTIVE_KEY) or mode == 'CONTROLS':
        if mode == 'CONTROLS' and not shaped_names(arm):
            set_view(arm, 'SOURCE')
        else:
            set_view(arm, mode)
    elif default and shaped_names(arm):
        set_view(arm, 'CONTROLS')

# Combine close-up families independently. Hair isolation stores exact hide flags.
FOCUS_KEY = 'saberrig_head_focus_mask'
ISOLATE_KEY = 'saberrig_hair_visibility_before_isolation'
FAMILIES = {'FACE': 1, 'HAIR': 2, 'EARS': 4}

def family(pb):
    if 'FACE' in semantic_groups(pb):
        return 'FACE'
    if pb.bone.get('saberrig_generated') and pb.bone.get('saberrig_kind') == 'CTRL':
        return {'UMA_HAIR_FK': 'HAIR', 'UMA_EAR_FK': 'EARS'}.get(pb.bone.get('saberrig_component'))
    return None

def toggle_family(arm, key):
    old = int(arm.get(FOCUS_KEY, 0))
    active = current_preset(arm) if arm.get(MODE_KEY) == 'CONTROLS' else None
    mask = old if active == 'HEAD_FOCUS' else (1 if active == 'FACE' else 0)
    if not mask & FAMILIES[key] and not any(p.custom_shape and family(p) == key for p in arm.pose.bones):
        raise RuntimeError('No matching controls on this rig')
    mask ^= FAMILIES[key]
    arm[FOCUS_KEY] = mask
    try:
        set_preset(arm, 'HEAD_FOCUS' if mask else 'ALL')
    except Exception:
        arm[FOCUS_KEY] = old
        raise

def restore_isolation(arm):
    if ISOLATE_KEY in arm:
        snapshot = json.loads(arm[ISOLATE_KEY])
        for b in arm.data.bones:
            if b.name in snapshot:
                _hide(arm, b, snapshot[b.name])
        del arm[ISOLATE_KEY]

def isolate_chain(arm, selected):
    if arm.get(MODE_KEY) != 'CONTROLS' or not selected or family(selected) != 'HAIR':
        raise RuntimeError('Select a hair control in Controls view')
    hidden = hidden_hair_helpers(arm)
    if selected.name in hidden:
        raise RuntimeError('Select a deforming hair strand')
    sources = {p.bone.get('saberrig_source_bone'): p.name for p in arm.pose.bones
               if family(p) == 'HAIR' and p.custom_shape and p.name not in hidden}
    node = arm.data.bones.get(selected.bone.get('saberrig_source_bone',''))
    if node is None or node.name not in sources:
        raise RuntimeError('Hair control has no mapped source')
    names = {sources[node.name]}
    tip = node
    while node.parent and node.parent.name in sources:
        node = node.parent
        names.add(sources[node.name])
    while True:
        children = [b for b in tip.children if b.name in sources]
        if len(children) != 1:
            break
        tip = children[0]
        names.add(sources[tip.name])
    if ISOLATE_KEY not in arm:
        arm[ISOLATE_KEY] = json.dumps({b.name:is_hidden(arm,b) for b in arm.data.bones})
    for b in arm.data.bones:
        _hide(arm,b,b.name not in names)
