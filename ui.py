# SPDX-License-Identifier: GPL-2.0-or-later
# -*- coding: utf-8 -*-
"""SaberRig sidebar: profile navigation, status and operator controls.

Every supported game profile remains visible for discoverability. For an
incompatible selected armature, the corresponding section draws a read-only
feature preview rather than exposing a callable rigging operator.

This module owns interface presentation only. Geometry, constraint, FK/IK,
manifest and restoration changes belong to the underlying rigging modules.
Keep user-visible names descriptive; retain registered ``bl_idname`` values.
"""

import os
import json
import bpy
import bpy.utils.previews
from . import uma_animator_collections as uma_collections
from . import rig_widget_profiles, uma_face_board, uma_closeup, uma_pose_tools, uma_contact_lock, uma_build, uma_animator_view, rig_integrity, rig_transaction
from bpy.types import Panel
from . import ae_biped, ae_ik, ae_ik_arm_r, ae_ik_leg_l, ae_ik_leg_r, ae_leg_foot_follow, ae_fx_attachments, ae_auto_attachments
from .engine import (
    ADDON_VERSION, SR_SUPPORTED_PROFILE_IDS,
    _FGO_AUTO_SETUP_REPORT_KEY,
    _detect_profile,
    _fgo_knee_follow_manifest,
    _fgo_auto_setup_state,
    _fgo_limb_rig_manifest,
    _fgo_is_candidate,
    _foundation_is_prepared,
    _resolve_armature,
    _secondary_preset_for_profile,
)


# The optional native Blender preview icon is not a rig-preparation dependency.
# The image is stored in the installed add-on package.
_BRAND_PREVIEWS = None
_BRAND_ICON_ID = 0


def _register_brand_icon():
    global _BRAND_PREVIEWS, _BRAND_ICON_ID
    if _BRAND_PREVIEWS is not None:
        return
    previews = None
    try:
        asset_path = os.path.join(os.path.dirname(__file__), 'assets', 'SaberRig_icon.png')
        if not os.path.isfile(asset_path):
            return
        previews = bpy.utils.previews.new()
        previews.load('saberrig_logo', asset_path, 'IMAGE')
        _BRAND_ICON_ID = int(previews['saberrig_logo'].icon_id)
        _BRAND_PREVIEWS = previews
    except Exception as exc:
        if previews is not None:
            try:
                bpy.utils.previews.remove(previews)
            except Exception:
                pass
        _BRAND_PREVIEWS = None
        _BRAND_ICON_ID = 0
        print('SaberRig: optional header icon unavailable:', exc)


def _unregister_brand_icon():
    global _BRAND_PREVIEWS, _BRAND_ICON_ID
    previews = _BRAND_PREVIEWS
    _BRAND_PREVIEWS = None
    _BRAND_ICON_ID = 0
    if previews is not None:
        try:
            bpy.utils.previews.remove(previews)
        except Exception:
            pass


def _current_profile(context, arm):
    """Read profile without assuming that another armature's analysis is current."""
    if arm is None:
        return None
    if _fgo_is_candidate(arm):
        return 'FGO_ARCADE'
    state = context.scene.saberrig_state
    registered = str(arm.get('saberrig_profile_id', '')).strip()
    if registered in SR_SUPPORTED_PROFILE_IDS or registered == 'GENERIC_HUMANOID':
        return registered
    if bool(state.analyzed) and state.armature_name == arm.name:
        return state.profile_id or 'GENERIC_HUMANOID'
    # Profile identification uses bone names until a full analysis is requested; the
    # active profile must remain visible before pressing Analyze/Prepare.
    try:
        profile, _score, _evidence, _scores = _detect_profile([b.name for b in arm.data.bones])
        return str(profile['id'])
    except Exception:
        return 'GENERIC_HUMANOID'


def _profile_label(profile_id):
    return {
        'FGO_ARCADE': 'FGO Arcade',
        'UMA_MUSUME_MMD_HYBRID': 'Uma Musume',
        'MMD_STANDARD': 'General / MMD',
        'GENERIC_HUMANOID': 'General / MMD',
        'ENDFIELD_SEGMENTED': 'Endfield (Segmented)',
        'ENDFIELD_BIPED': 'Endfield (Biped)',
    }.get(profile_id, 'General / MMD')


def _profile_preview(layout, profile_id, required_profile, features):
    """Describe another game's tools without exposing incompatible operators.

    Profile panels remain discoverable regardless of the selected armature.
    The preview is informational only: it deliberately does not instantiate
    rigging operators, run audits, or read profile-specific rig manifests.
    """
    notice = layout.box()
    notice.label(text='Available for: ' + required_profile, icon='INFO')
    if profile_id is None:
        notice.label(text='Select a compatible armature to enable these tools')
    else:
        notice.label(text='Current rig: ' + _profile_label(profile_id))
        notice.label(text='Select a compatible armature to enable these tools')
    preview = layout.column(align=True)
    preview.enabled = False
    for title, icon in features:
        preview.label(text=title, icon=icon)


# Public feature previews for incompatible profiles. This is a UI-only index:
# entries must match real tools, and must never become clickable shortcuts that
# bypass per-profile operator guards.
_GENERAL_FEATURES = (
    ('Body / COG controls', 'CON_TRACKTO'),
    ('Arms FK / IK and Legs IK', 'CON_KINEMATIC'),
    ('Finger controls and animation spaces', 'HAND'),
    ('Secondary motion', 'PHYSICS'),
    ('IK / FK switching and rig views', 'BONE_DATA'),
)
_UMA_FEATURES = (
    ('Uma / MMD hybrid rig controls', 'BONE_DATA'),
    ('Arms and legs FK / IK', 'CON_KINEMATIC'),
    ('Finger and thumb controls', 'HAND'),
    ('Secondary motion', 'PHYSICS'),
    ('Animation spaces and rig views', 'ARMATURE_DATA'),
)
_ENDFIELD_FEATURES = (
    ('AE Biped FK foundation / preflight', 'ARMATURE_DATA'),
    ('Left and right arm FK / IK', 'CONSTRAINT_BONE'),
    ('Left and right leg FK / IK', 'CON_KINEMATIC'),
    ('Foot Follow and knee poles', 'EMPTY_ARROWS'),
    ('Rigid attachments and bone collections', 'GROUP_BONE'),
    ('Restore / remove AE controls', 'LOOP_BACK'),
    ('Segmented rig: generic builders', 'BONE_DATA'),
)
_FGO_FEATURES = (
    ('Skeleton and IK / FK preparation', 'ARMATURE_DATA'),
    ('Arms, thighs and auxiliary bindings', 'BONE_DATA'),
    ('Knee Follow and pole guides', 'CON_KINEMATIC'),
    ('Squat and torso lean', 'CONSTRAINT_BONE'),
)
_FGO_ANIMATION_FEATURES = (
    ('Left / right arm FK / IK', 'HAND'),
    ('Left / right leg FK / IK', 'CON_KINEMATIC'),
    ('Find hand and foot IK controls', 'VIEWZOOM'),
    ('Controls in front', 'HIDE_OFF'),
)
_FGO_POSE_FEATURES = (
    ('Select pelvis / squat and lean', 'BONE_DATA'),
    ('Knee pole: Foot Follow / Original Pole', 'CON_KINEMATIC'),
    ('Verify torso lean', 'CHECKMARK'),
)
_FGO_QA_FEATURES = (
    ('Analyze FGO / bridge report', 'VIEWZOOM'),
    ('Knee and squat QA', 'CON_KINEMATIC'),
    ('Lean verification and JSON reports', 'EXPORT'),
)

def _generic_builders(layout, arm, profile_name, experimental=False):
    """Draw shared rigging controls only for a supported, prepared armature.

    Operator execution still enforces its own preconditions; hiding or disabling
    a button is not a substitute for validation inside the engine.
    """
    prepared = _foundation_is_prepared(arm)
    status = layout.box()
    status.label(text=profile_name + ' / Shared Rigging Tools', icon='ARMATURE_DATA')
    status.label(text='Foundation ready' if prepared else ('Run Build SaberRig first' if profile_name == 'Uma Musume' else 'Run Prepare SaberRig first'),
                 icon='CHECKMARK' if prepared else 'INFO')
    if experimental:
        status.label(text='Generic mapping: inspect deformation after each build', icon='ERROR')
    tools = status.column(align=True)
    tools.enabled = bool(prepared)
    for flag, op_id, title, icon in (
        ('saberrig_body_built', 'saberrig.build_body_controls', 'Body / COG', 'CON_TRACKTO'),
        ('saberrig_arms_fk_built', 'saberrig.build_arms_fk', 'Arms FK', 'BONE_DATA'),
        ('saberrig_arms_ik_built', 'saberrig.build_arms_ik', 'Arms IK', 'CON_KINEMATIC'),
        ('saberrig_legs_ik_built', 'saberrig.build_legs_ik', 'Legs IK', 'CON_KINEMATIC'),
        ('saberrig_fingers_built', 'saberrig.build_finger_controls', 'Finger Controls', 'HAND'),
        ('saberrig_animation_spaces_built', 'saberrig.build_animation_spaces', 'Animation Spaces', 'CON_CHILDOF'),
    ):
        installed = bool(arm.get(flag, False))
        if flag == 'saberrig_fingers_built' and installed and profile_name == 'Uma Musume':
            continue  # Non-destructive HF2 actions are in their own panel below.
        row = tools.row(align=True)
        row.operator(op_id, text=('Refresh ' if installed else 'Build ') + title,
                     icon='CHECKMARK' if installed else icon)

    if profile_name != 'Uma Musume':
        _uma_limb_switches(status, arm)

    if profile_name != 'Uma Musume':
        row = status.row(align=True)
        row.enabled = bool(prepared)
        op = row.operator('saberrig.set_rig_view', text='Controls Only', icon='HIDE_OFF')
        op.mode = 'CONTROLS'
        op = row.operator('saberrig.set_rig_view', text='Source View', icon='HIDE_ON')
        op.mode = 'SOURCE'


def _uma_limb_switches(layout, arm):
    if arm.get('saberrig_arms_ik_built', False):
        sub = layout.box()
        sub.label(text='Arm IK / FK', icon='HAND')
        for side in ('L', 'R'):
            mode = str(arm.get('saberrig_arm_mode_' + side, 'FK'))
            row = sub.row(align=True)
            row.label(text='Arm ' + side)
            for m in ('FK', 'IK'):
                op = row.operator('saberrig.set_arm_mode', text=m, depress=mode==m)
                op.side, op.mode = side, m

    if arm.get('saberrig_legs_ik_built', False):
        sub = layout.box()
        sub.label(text='Leg IK / FK', icon='CON_KINEMATIC')
        for side in ('L', 'R'):
            mode = str(arm.get('saberrig_leg_mode_' + side, 'FK'))
            row = sub.row(align=True)
            row.label(text='Leg ' + side)
            for m in ('FK', 'IK'):
                op = row.operator('saberrig.set_leg_mode', text=m, depress=mode==m)
                op.side, op.mode = side, m



def _uma_contacts(layout, arm, state):
    if not arm.get('saberrig_animation_spaces_built', False) and not uma_contact_lock.active(arm):
        return
    box = layout.box()
    box.label(text='IK Contact Lock', icon='CONSTRAINT_BONE')
    box.prop(state, 'contact_target', text='Target')
    for kind, stem, label, name in (('HAND','arm','Hand','SR_CTRL_HandIK.'),
                                    ('FOOT','leg','Foot','SR_CTRL_FootMasterIK.')):
        for side in ('L', 'R'):
            pb = arm.pose.bones.get(name+side)
            if pb is None:
                continue
            rows = uma_contact_lock.candidates(pb)
            row = box.row(align=True)
            row.label(text=label+' '+side)
            controls = row.row(align=True)
            controls.enabled = (bool(rows) or arm.get(f'saberrig_{stem}_mode_{side}') == 'IK') and not rig_transaction.busy()
            if rows:
                c = rows[0]; anchor = getattr(c, 'target', None)
                parent = getattr(anchor, 'parent', None)
                controls.label(text='Object' if parent else 'World', icon='LOCKED')
                op = controls.operator('saberrig.uma_contact_lock', text='Release', icon='UNLOCKED')
                op.kind, op.side, op.operation = kind, side, 'RELEASE'
            else:
                op = controls.operator('saberrig.uma_contact_lock', text='World')
                op.kind, op.side, op.operation = kind, side, 'WORLD'
                external = controls.row(align=True); external.enabled = state.contact_target is not None
                op = external.operator('saberrig.uma_contact_lock', text='Object')
                op.kind, op.side, op.operation = kind, side, 'OBJECT'
    if uma_contact_lock.active(arm):
        box.label(text='Release contacts before Build or FK', icon='INFO')
    else:
        box.label(text='IK only; no automatic keyframes', icon='INFO')


def _uma_view_colors(layout, arm):
    prepared = _foundation_is_prepared(arm)
    view = layout.box()
    view.label(text='Animator View', icon='HIDE_OFF')
    view.enabled = bool(prepared)
    current = arm.get('saberrig_view_mode', 'SOURCE')
    applied = bool(arm.get('saberrig_uma_a1_view', False))
    col = view.column(align=True)
    for mode, label, icon in (('CONTROLS', 'Animator View', 'HIDE_OFF'),
                              ('SOURCE', 'Source View', 'BONE_DATA'),
                              ('TECHNICAL', 'Technical View', 'ARMATURE_DATA')):
        op = col.operator('saberrig.set_rig_view', text=label, icon=icon,
                          depress=applied and current == mode)
        op.mode = mode
    row = view.row(align=True)
    essential = current == 'CONTROLS' and uma_animator_view.current_preset(arm) == 'ESSENTIALS'
    active = uma_animator_view.active_limbs_only(arm)
    row.enabled = not essential
    op = row.operator('saberrig.set_rig_view', text='All IK/FK', depress=not active and current == 'CONTROLS' and not essential)
    op.mode = 'ALL_CONTROLS'
    op = row.operator('saberrig.set_rig_view', text='Active IK/FK', depress=(active or essential) and current == 'CONTROLS')
    op.mode = 'ACTIVE_CONTROLS'
    tasks = view.box()
    tasks.label(text='Control Visibility')
    preset = uma_animator_view.current_preset(arm)
    counts = uma_animator_view.preset_counts(arm) if prepared else {}
    quick = tasks.row()
    quick.enabled = essential or bool(counts.get('ESSENTIALS', 0))
    op = quick.operator('saberrig.set_rig_view',
                        text='Show All Controls' if essential else 'Hide Non-Essential Bones',
                        icon='HIDE_OFF' if essential else 'HIDE_ON', depress=essential)
    op.mode = 'PRESET_ALL' if essential else 'PRESET_ESSENTIALS'
    if essential:
        tasks.label(text='Essential controls use active IK/FK.', icon='INFO')
    for pair in (('ALL', 'BODY'), ('HANDS', 'FACE'), ('SECONDARY', 'FEET')):
        row = tasks.row(align=True)
        for key in pair:
            cell = row.row(align=True)
            cell.enabled = bool(counts.get(key, 0))
            op = cell.operator('saberrig.set_rig_view', text=uma_animator_view.PRESETS[key],
                               depress=current == 'CONTROLS' and preset == key and cell.enabled)
            op.mode = 'PRESET_' + key
    if current == 'CONTROLS' and preset != 'ALL' and not counts.get(preset):
        tasks.label(text='Task unavailable; showing available controls.', icon='INFO')
    tasks.label(text='Combine head controls')
    mask = int(arm.get(uma_animator_view.FOCUS_KEY,0)) if preset=='HEAD_FOCUS' else int(preset=='FACE')
    row = tasks.row(align=True)
    for key,label in (('FACE','Face'),('HAIR','Hair'),('EARS','Ears')):
        op=row.operator('saberrig.head_focus',text=label,depress=current=='CONTROLS' and bool(mask & uma_animator_view.FAMILIES[key]))
        op.action=key
    isolated = uma_animator_view.ISOLATE_KEY in arm
    op=tasks.operator('saberrig.head_focus',text='Restore previous visibility' if isolated else 'Isolate selected hair chain')
    op.action='RESTORE' if isolated else 'ISOLATE'
    tasks.label(text='Collection and IK/FK filters still apply.')
    view.operator('saberrig.refresh_control_visuals', text='Refresh Rig Widgets', icon='FILE_REFRESH')
    layout_box = view.box()
    layout_box.label(text='Controller Layout')
    adaptive = bool(arm.get('saberrig_uma_adaptive_widgets', True))
    row = layout_box.row(align=True)
    op = row.operator('saberrig.refresh_control_visuals', text='Adaptive', depress=adaptive)
    op.layout_action = 'FIT'
    op = row.operator('saberrig.refresh_control_visuals', text='Original', depress=not adaptive)
    op.layout_action = 'RESTORE'
    mesh_clearance = bool(arm.get('saberrig_uma_mesh_clearance', True))
    mesh_row = layout_box.row(align=True)
    mesh_row.enabled = adaptive
    op = mesh_row.operator('saberrig.refresh_control_visuals', text='Mesh Clearance', depress=mesh_clearance)
    op.layout_action = 'MESH_ON'
    op = mesh_row.operator('saberrig.refresh_control_visuals', text='Bone Layout', depress=not mesh_clearance)
    op.layout_action = 'MESH_OFF'
    layout_box.label(text='Rest mesh fit; manual edits preserved.', icon='INFO')
    layout_box.label(text='Control Interaction')
    ergonomic = bool(arm.get('saberrig_uma_widget_ergonomics', True))
    row = layout_box.row(align=True)
    op = row.operator('saberrig.refresh_control_visuals', text='Ergonomic', depress=ergonomic)
    op.layout_action = 'ERGONOMICS_ON'
    op = row.operator('saberrig.refresh_control_visuals', text='Standard', depress=not ergonomic)
    op.layout_action = 'ERGONOMICS_OFF'
    layout_box.label(text='Compact chains; semantic line weight.')
    active_bone = getattr(arm.data.bones, 'active', None)
    if (active_bone is not None and not uma_animator_view.is_hidden(arm, active_bone)
            and active_bone.get('saberrig_generated')
            and active_bone.get('saberrig_kind') == 'CTRL'):
        active_pb = arm.pose.bones.get(active_bone.name)
        if active_pb is not None and active_pb.custom_shape is not None:
            layout_box.label(text='Active: ' + active_bone.name.removeprefix('SR_CTRL_'), icon='BONE_DATA')
    colors = layout.box()
    colors.label(text='Rig Colors', icon='COLOR')
    colors.enabled = bool(prepared)
    row = colors.row(align=True)
    op = row.operator('saberrig.uma_rig_colors', text='Apply Colors', icon='COLOR')
    op.restore_original = False
    op = row.operator('saberrig.uma_rig_colors', text='Restore Original', icon='LOOP_BACK')
    op.restore_original = True
    enabled = arm.get('saberrig_uma_semantic_colors_enabled', None)
    colors.label(text=('Auto-color new controls: On' if enabled is None or enabled else 'Auto-color new controls: Off'))
    colors.label(text='Left: Red | Right: Blue | Body: Gold')
    colors.label(text='Root: Green | Secondary: By family')


def _uma_families(layout, arm):
    prepared = _foundation_is_prepared(arm)
    hair = layout.box()
    hair.label(text='Hair FK', icon='BONE_DATA')
    hair.enabled = bool(prepared)
    built = bool(arm.get('saberrig_uma_hair_fk_built'))
    op = hair.operator('saberrig.uma_hair_fk', text='Verify Hair FK' if built else 'Build Hair FK', icon='CHECKMARK' if built else 'BONE_DATA')
    op.action = 'BUILD'
    if built:
        hair.label(text=f"{int(arm.get('saberrig_uma_hair_fk_count', 0))} segment controls")
        row = hair.row(align=True)
        mode = arm.get('saberrig_uma_hair_fk_mode', 'MANUAL')
        for value, label in (('MANUAL', 'Manual FK'), ('SECONDARY', 'Secondary'), ('HYBRID', 'Hybrid')):
            op = row.operator('saberrig.uma_hair_fk', text=label, depress=mode==value)
            op.action = value
        if mode == 'MANUAL':
            hair.label(text='Hair simulation paused; other families unchanged', icon='INFO')
        elif mode == 'HYBRID':
            hair.label(text='Manual FK + additive secondary motion', icon='INFO')
            if not arm.get('saberrig_wiggle_built'):
                hair.label(text='FK only until Secondary is built', icon='INFO')
            elif not arm.get('saberrig_wiggle_enabled', True):
                hair.label(text='Secondary preview is off; FK remains active', icon='INFO')
            elif not arm.get('saberrig_wiggle_count_HAIR', 0):
                hair.label(text='No hair secondary chains; FK only', icon='INFO')
            else:
                enabled = bool(arm.get('saberrig_wiggle_family_HAIR', True))
                op = hair.operator('saberrig.toggle_wiggle_family', text='Family Motion: On' if enabled else 'Family Motion: Off', depress=enabled)
                op.family = 'HAIR'
        elif not arm.get('saberrig_wiggle_built'):
            hair.label(text='Source animation only; build Secondary for simulation', icon='INFO')
        col = arm.data.collections_all.get('SaberRig Hair FK')
        if col is not None and arm.get('saberrig_view_mode') != 'TECHNICAL':
            hair.prop(col, 'is_visible', text='Show Hair Controls')

    ear = layout.box()
    ear.label(text='Ear FK', icon='BONE_DATA')
    ear.enabled = bool(prepared)
    built = bool(arm.get('saberrig_uma_ear_fk_built'))
    op = ear.operator('saberrig.uma_ear_fk', text='Verify Ear FK' if built else 'Build Ear FK', icon='CHECKMARK' if built else 'BONE_DATA')
    op.action = 'BUILD'
    if built:
        ear.label(text=f"{int(arm.get('saberrig_uma_ear_fk_count', 0))} segment controls")
        row = ear.row(align=True)
        mode = arm.get('saberrig_uma_ear_fk_mode', 'MANUAL')
        for value, label in (('MANUAL', 'Manual FK'), ('SECONDARY', 'Secondary'), ('HYBRID', 'Hybrid')):
            op = row.operator('saberrig.uma_ear_fk', text=label, depress=mode==value)
            op.action = value
        if mode == 'MANUAL':
            ear.label(text='Ear simulation paused; other families unchanged', icon='INFO')
        elif mode == 'HYBRID':
            ear.label(text='Manual FK + additive secondary motion', icon='INFO')
            if not arm.get('saberrig_wiggle_built'):
                ear.label(text='FK only until Secondary is built', icon='INFO')
            elif not arm.get('saberrig_wiggle_enabled', True):
                ear.label(text='Secondary preview is off; FK remains active', icon='INFO')
            elif not arm.get('saberrig_wiggle_count_EAR', 0):
                ear.label(text='No ear secondary chains; FK only', icon='INFO')
            else:
                enabled = bool(arm.get('saberrig_wiggle_family_EAR', True))
                op = ear.operator('saberrig.toggle_wiggle_family', text='Family Motion: On' if enabled else 'Family Motion: Off', depress=enabled)
                op.family = 'EAR'
        elif not arm.get('saberrig_wiggle_built'):
            ear.label(text='Source animation only; build Secondary for simulation', icon='INFO')
        col = arm.data.collections_all.get('SaberRig Ear FK')
        if col is not None and arm.get('saberrig_view_mode') != 'TECHNICAL':
            ear.prop(col, 'is_visible', text='Show Ear Controls')

    tail = layout.box()
    tail.label(text='Tail FK', icon='BONE_DATA')
    tail.enabled = bool(prepared)
    built = bool(arm.get('saberrig_uma_tail_fk_built'))
    op = tail.operator('saberrig.uma_tail_fk', text='Verify Tail FK' if built else 'Build Tail FK', icon='CHECKMARK' if built else 'BONE_DATA')
    op.action = 'BUILD'
    if built:
        tail.label(text=f"{int(arm.get('saberrig_uma_tail_fk_count', 0))} segment controls")
        row = tail.row(align=True)
        mode = arm.get('saberrig_uma_tail_fk_mode', 'MANUAL')
        for value, label in (('MANUAL', 'Manual FK'), ('SECONDARY', 'Secondary'), ('HYBRID', 'Hybrid')):
            op = row.operator('saberrig.uma_tail_fk', text=label, depress=mode==value)
            op.action = value
        if mode == 'MANUAL':
            tail.label(text='Tail simulation paused; other families unchanged', icon='INFO')
        elif mode == 'HYBRID':
            tail.label(text='Manual FK + additive secondary motion', icon='INFO')
            if not arm.get('saberrig_wiggle_built'):
                tail.label(text='FK only until Secondary is built', icon='INFO')
            elif not arm.get('saberrig_wiggle_enabled', True):
                tail.label(text='Secondary preview is off; FK remains active', icon='INFO')
            elif not arm.get('saberrig_wiggle_count_TAIL', 0):
                tail.label(text='No tail secondary chains; FK only', icon='INFO')
            else:
                enabled = bool(arm.get('saberrig_wiggle_family_TAIL', True))
                op = tail.operator('saberrig.toggle_wiggle_family', text='Family Motion: On' if enabled else 'Family Motion: Off', depress=enabled)
                op.family = 'TAIL'
        elif not arm.get('saberrig_wiggle_built'):
            tail.label(text='Source animation only; build Secondary for simulation', icon='INFO')
        col = arm.data.collections_all.get('SaberRig Tail FK')
        if col is not None and arm.get('saberrig_view_mode') != 'TECHNICAL':
            tail.prop(col, 'is_visible', text='Show Tail Controls')


def _secondary(layout, arm, profile_name):
    box = layout.box()
    box.label(text='Secondary Motion', icon='PHYSICS')
    preset = _secondary_preset_for_profile(_current_profile_from_arm(arm))
    box.label(text='Preset: ' + str(preset.get('name', 'Semantic')))
    row = box.row(align=True)
    row.enabled = _foundation_is_prepared(arm)
    built = bool(arm.get('saberrig_wiggle_built', False))
    row.operator('saberrig.build_secondary_motion',
                 text='Rebuild Secondary' if built else 'Build Secondary', icon='PHYSICS')
    if built:
        on = bool(arm.get('saberrig_wiggle_enabled', True))
        row = box.row(align=True)
        for flag, label in ((True, 'On'), (False, 'Off')):
            op = row.operator('saberrig.toggle_wiggle', text=label, depress=on==flag)
            op.enabled = flag
        row.operator('saberrig.reset_wiggle', text='Reset', icon='RECOVER_LAST')
        if _current_profile_from_arm(arm) == 'UMA_MUSUME_MMD_HYBRID' and 'saberrig_wiggle_strength' in arm:
            box.prop(arm, '["saberrig_wiggle_strength"]', text='Motion Strength', slider=True)


def _current_profile_from_arm(arm):
    return str(arm.get('saberrig_profile_id', 'GENERIC_HUMANOID'))

def _confidence_icon(value):
    if value >= 0.85:
        return 'CHECKMARK'
    if value >= 0.60:
        return 'INFO'
    return 'ERROR'

def _find_mapping(state, role):
    for item in state.mappings:
        if item.role == role:
            return item
    return None


class SR_PT_MainPanel(Panel):
    bl_label = 'SaberRig'
    bl_order = 0
    bl_idname = 'SR_PT_main'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'

    def draw(self, context):
        layout = self.layout
        state = context.scene.saberrig_state
        arm = _resolve_armature(context, state)
        profile = _current_profile(context, arm)
        fgo = bool(arm and profile == 'FGO_ARCADE')
        # Keep one complete AE audit per MainPanel draw; no stale cross-draw cache.
        ae_state = (ae_biped.audit(arm).get('status')
                    if arm is not None and profile == 'ENDFIELD_BIPED' else None)

        box = layout.box()
        head = box.row(align=True)
        if _BRAND_ICON_ID:
            head.template_icon(icon_value=_BRAND_ICON_ID, scale=5.0)
        else:
            head.label(text='', icon='ARMATURE_DATA')
        title = head.column(align=True)
        title.label(text='SaberRig', icon='ARMATURE_DATA')
        title.label(text=f'Version {ADDON_VERSION}')
        title.label(text='Rigging Workspace')

        if not arm:
            box.label(text='Select an armature to begin', icon='INFO')
        else:
            info = box.column(align=True)
            info.label(text='Target: ' + arm.name[:48], icon='OUTLINER_OB_ARMATURE')
            info.label(text='Profile: ' + _profile_label(profile), icon='BONE_DATA')
            if fgo:
                status = _fgo_auto_setup_state(arm)
                info.label(text='FGO setup: %d/%d ready' %
                           (status.get('count', 0), status.get('total', 8)),
                           icon='CHECKMARK' if status.get('ready') else 'INFO')
            elif profile == 'ENDFIELD_BIPED':
                ae_status = ae_state
                info.label(text='AE Biped: ' + str(ae_status),
                           icon='CHECKMARK' if ae_status == 'COMPLETE' else 'INFO')
            else:
                ready = _foundation_is_prepared(arm)
                info.label(text='Foundation: ' + ('Prepared' if ready else 'Not prepared'),
                           icon='CHECKMARK' if ready else 'INFO')

        row = box.row()
        row.scale_y = 1.4
        row.enabled = bool(arm)
        if fgo or profile == 'ENDFIELD_BIPED':
            row.enabled = bool(arm) and not rig_transaction.busy()
            row.operator('saberrig.build_uma', text='Build SaberRig', icon='ARMATURE_DATA').profile = profile
            box.label(text='Verify or build with recovery checkpoint', icon='INFO')
        elif profile == 'UMA_MUSUME_MMD_HYBRID':
            row.enabled = not rig_transaction.busy()
            row.operator('saberrig.build_uma', text='Build SaberRig', icon='ARMATURE_DATA').profile = profile
            box.label(text='Verify or build with recovery checkpoint', icon='INFO')
            tx = rig_transaction.last(arm, bpy.data.filepath) if arm else None
            if tx and tx['status'] not in ('COMMITTED', 'READ_ONLY_VERIFIED'):
                box.label(text='Transaction: ' + tx['status'].replace('_',' ').title(), icon='ERROR' if tx['status'] != 'ROLLED_BACK_VERIFIED' else 'INFO')
                box.label(text='See Rig Setup & Maintenance', icon='INFO')
            if tx and tx['status'] == 'READ_ONLY_VERIFIED':
                box.label(text='Verified reuse | no checkpoint', icon='CHECKMARK')
            missing = uma_build.missing_space_dependencies(arm)
            if missing:
                alert = box.column(align=True)
                alert.alert = True
                alert.label(text='Existing Animation Spaces: core review', icon='ERROR')
                alert.label(text='Build checks recovery or migration', icon='INFO')
                for item in missing:
                    alert.label(text=item)
                alert.operator('saberrig.refresh_control_visuals', text='Refresh Rig Widgets (no rebuild)', icon='FILE_REFRESH')
            try:
                result = tx['build'] if tx and tx['status'] == 'READ_ONLY_VERIFIED' else json.loads(str(arm.get(uma_build.REPORT, '{}')))
                status = result.get('status')
                if status:
                    info = box.column(align=True)
                    info.label(text='Last build: ' + status, icon='CHECKMARK' if status == 'COMPLETE' else 'INFO')
                    if status == 'INCOMPLETE':
                        info.label(text=('Stopped: ' + result.get('failed_stage', '?'))[:55], icon='ERROR')
                    elif status == 'REVIEW':
                        info.label(text='Review Rig Setup & Maintenance', icon='INFO')
            except (ValueError, TypeError):
                pass
        else:
            row.enabled = bool(arm) and not rig_transaction.busy()
            row.operator('saberrig.build_uma', text='Build SaberRig', icon='ARMATURE_DATA').profile = profile or 'GENERIC_HUMANOID'
            box.label(text='Foundation setup; advanced controls below', icon='INFO')
        if arm and profile != 'UMA_MUSUME_MMD_HYBRID':
            if rig_widget_profiles.has_controls(arm):
                widgets = layout.row()
                widgets.enabled = not rig_transaction.busy()
                widgets.operator('saberrig.refresh_control_visuals', text='Refresh Rig Widgets', icon='FILE_REFRESH')
            tx = rig_transaction.last(arm, bpy.data.filepath)
            if tx:
                box.label(text='Transaction: ' + tx['status'].replace('_',' ').title(), icon='INFO')
                if tx['status'] == 'READ_ONLY_VERIFIED':
                    box.label(text='Verified reuse | no checkpoint', icon='CHECKMARK')
                if tx.get('timings_ms'):
                    box.label(text=f"Build time: {tx['timings_ms']['total_ms']/1000:.3f} s")
                if tx.get('error'):
                    box.label(text=tx['error'][:100], icon='ERROR')
                if tx['status'] in ('ROLLED_BACK_VERIFIED', 'ROLLBACK_UNVERIFIED'):
                    box.label(text='Recovery file: use Save As; inspect console', icon='INFO')
        row = layout.row(align=True)
        row.operator('saberrig.analyze_rig', text='Analyze', icon='VIEWZOOM')
        if profile != 'UMA_MUSUME_MMD_HYBRID':
            row.operator('saberrig.run_rig_qa', text='Validate', icon='CHECKMARK')
        if fgo:
            status = _fgo_auto_setup_state(arm)
            if status.get('error'):
                col = layout.column(align=True)
                col.alert = True
                col.label(text='FGO preparation needs attention', icon='ERROR')
            try:
                result = json.loads(str(arm.get(_FGO_AUTO_SETUP_REPORT_KEY, '{}')))
                if result.get('status') == 'INCOMPLETE':
                    row = layout.row()
                    row.alert = True
                    row.label(text='Stopped: ' + str(result.get('failed_stage', '?'))[:40], icon='ERROR')
            except Exception:
                pass
        # Profile panels are organized below the main preparation controls.


class SR_PT_GeneralMMDPanel(Panel):
    bl_label = 'General / MMD'
    bl_order = 10
    bl_idname = 'SR_PT_general_mmd'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'
    bl_parent_id = 'SR_PT_main'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        arm = _resolve_armature(context, context.scene.saberrig_state)
        profile = _current_profile(context, arm)
        if profile not in ('GENERIC_HUMANOID', 'MMD_STANDARD'):
            _profile_preview(layout, profile, 'General / MMD', _GENERAL_FEATURES)
            return
        _generic_builders(layout, arm, 'General / MMD')
        if _foundation_is_prepared(arm):
            _secondary(layout, arm, 'General / MMD')
        layout.label(text='Source weights and original hierarchy are preserved', icon='LOCKED')


class SR_PT_UmaMusumePanel(Panel):
    bl_label = 'Uma Musume'
    bl_order = 20
    bl_idname = 'SR_PT_uma_musume'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'
    bl_parent_id = 'SR_PT_main'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        arm = _resolve_armature(context, context.scene.saberrig_state)
        profile = _current_profile(context, arm)
        if profile != 'UMA_MUSUME_MMD_HYBRID':
            _profile_preview(layout, profile, 'Uma Musume', _UMA_FEATURES)
            return
        layout.label(text='Animator Workspace', icon='ARMATURE_DATA')
        if not _foundation_is_prepared(arm):
            layout.label(text='Run Build SaberRig first', icon='INFO')
            return
        _uma_view_colors(layout, arm)
        _uma_limb_switches(layout, arm)
        _uma_contacts(layout, arm, context.scene.saberrig_state)
        box=layout.box(); box.label(text='Animation Spaces',icon='CON_CHILDOF')
        for kind in ('HAND','FOOT'):
            for side in ('L','R'):
                available=str(arm.get(f'saberrig_space_available_{kind}_{side}','')).split('|')
                if not available or not available[0]: continue
                row=box.row(align=True); row.label(text=kind.title()+' '+side)
                for space in available:
                    if space not in ('WORLD','ROOT','COG','CHEST','SHOULDER'): continue
                    op=row.operator('saberrig.set_animation_space',text='Master' if space=='WORLD' else space.title())
                    op.kind,op.side,op.space=kind,side,space
        box.label(text='Current-frame verified; no automatic keys',icon='INFO')
        box=layout.box(); box.label(text='Pose Tools',icon='ARMATURE_DATA')
        row=box.row(align=True)
        for direction,label in (('L','L to R'),('R','R to L'),('SWAP','Swap'),('FULL','Full')):
            op=row.operator('saberrig.uma_pose_tools',text=label); op.operation='MIRROR';op.direction=direction
        try: slots=uma_pose_tools.library(arm)
        except Exception: slots={};box.label(text='Invalid pose library',icon='ERROR')
        for slot in range(1,6):
            row=box.row(align=True); row.label(text=f'Pose {slot}')
            op=row.operator('saberrig.uma_pose_tools',text='Save');op.operation='SAVE';op.slot=slot
            load=row.row(align=True);load.enabled=str(slot) in slots
            op=load.operator('saberrig.uma_pose_tools',text='Recall');op.operation='LOAD';op.slot=slot;op.blend=1.
            op=load.operator('saberrig.uma_pose_tools',text='50%');op.operation='LOAD';op.slot=slot;op.blend=.5
        box.operator('saberrig.partial_pose',text='Save named partial pose').operation='SAVE'
        for key in slots:
            scope, separator, name = key.partition('/')
            if separator and scope in uma_pose_tools.SCOPES:
                op=box.operator('saberrig.partial_pose',text=uma_pose_tools.SCOPES[scope]+' · '+name)
                op.operation,op.scope,op.pose_name='LOAD',scope,name
        box.label(text='Local compatible controls only; release contacts first',icon='INFO')
        if arm.get('saberrig_arms_ik_built'):
            box=layout.box();box.label(text='Shoulder Assist Strength',icon='CON_KINEMATIC')
            row=box.row(align=True)
            for strength,label in ((0.,'Off'),(.14,'Low'),(.28,'Normal'),(.55,'High')):
                op=row.operator('saberrig.uma_pose_tools',text=label);op.operation='STRENGTH';op.strength=strength
        box=layout.box();box.label(text='Joint Stabilization',icon='CON_KINEMATIC')
        for limb in ('ARM','LEG'):
            row=box.row(align=True);row.label(text=limb.title()+' Pole')
            for side in ('L','R'):
                op=row.operator('saberrig.uma_pose_tools',text='Realign '+side);op.operation='POLE';op.limb=limb;op.side=side
        box.label(text='Non-singular IK; verified pose',icon='INFO')



class _UMAAnimatorPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'
    bl_parent_id = 'SR_PT_uma_musume'

    @classmethod
    def poll(cls, context):
        arm = _resolve_armature(context, context.scene.saberrig_state)
        return arm is not None and _current_profile(context, arm) == 'UMA_MUSUME_MMD_HYBRID'

    def armature(self, context):
        return _resolve_armature(context, context.scene.saberrig_state)


class SR_PT_UMAFaceBoard(Panel):
    bl_idname = 'SR_PT_uma_face_board'
    bl_label = 'Face Board'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'
    bl_order = -2

    @classmethod
    def poll(cls, context):
        state = getattr(context.scene, 'saberrig_state', None)
        arm = _resolve_armature(context, state) if state else None
        return uma_face_board.available(arm, _current_profile(context, arm))

    def draw(self, context):
        arm = _resolve_armature(context, context.scene.saberrig_state)
        uma_face_board.draw(self.layout, context, arm, _current_profile(context, arm))


class SR_PT_UMAFace(Panel):
    bl_idname = 'SR_PT_uma_face'
    bl_label = 'All Shape Keys'
    bl_parent_id = 'SR_PT_uma_face_board'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        arm = _resolve_armature(context, context.scene.saberrig_state)
        uma_closeup.draw_face(self.layout, arm, context.view_layer.objects, context=context)


class SR_PT_UMACollections(_UMAAnimatorPanel, Panel):
    bl_idname = 'SR_PT_uma_collections'
    bl_label = 'Control Collections'
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        arm = self.armature(context)
        if not _foundation_is_prepared(arm):
            layout.label(text='Build SaberRig first', icon='INFO')
            return
        try:
            uma_collections.guard(arm)
        except RuntimeError as exc:
            layout.label(text=str(exc), icon='INFO')
            return
        row = layout.row(align=True)
        row.operator('saberrig.uma_animator_collections', text='Organize / Sync', icon='GROUP_BONE').action = 'ORGANIZE'
        row.operator('saberrig.uma_animator_collections', text='Restore', icon='LOOP_BACK').action = 'RESTORE'
        row = layout.row(align=True)
        row.operator('saberrig.uma_animator_collections', text='Show All', icon='HIDE_OFF').action = 'SHOW'
        row.operator('saberrig.uma_animator_collections', text='Hide All', icon='HIDE_ON').action = 'HIDE'
        for label, col in uma_collections.groups(arm):
            row = layout.row(align=True)
            row.prop(col, 'is_visible', text=label, toggle=True)
            row.label(text=str(len(col.bones)))
            if col.is_visible and not col.is_visible_effectively:
                row.label(text='', icon='INFO')
        layout.label(text='Other collection memberships may keep bones visible', icon='INFO')
        if arm.get('saberrig_view_mode') != 'CONTROLS':
            layout.label(text='Use Animator View to see shaped controls', icon='INFO')


class SR_PT_UMAMotion(_UMAAnimatorPanel, Panel):
    bl_idname = 'SR_PT_uma_motion'
    bl_label = 'Hair, Ears, Tail & Motion'
    bl_order = 1
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        arm = self.armature(context)
        if not _foundation_is_prepared(arm):
            self.layout.label(text='Build SaberRig first', icon='INFO')
            return
        _uma_families(self.layout, arm)
        _secondary(self.layout, arm, 'Uma Musume')


class SR_PT_UMAFingers(_UMAAnimatorPanel, Panel):
    bl_idname = 'SR_PT_uma_fingers'
    bl_label = 'Finger Controls'
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        arm = self.armature(context)
        if not _foundation_is_prepared(arm):
            layout.label(text='Build SaberRig first', icon='INFO')
            return
        if not arm.get('saberrig_fingers_built', False):
            layout.operator('saberrig.build_finger_controls', text='Build Finger Controls', icon='HAND')
            return
        if arm.get('saberrig_fingers_built', False):
            box = layout.box()
            box.label(text='Hybrid Fingers', icon='HAND')
            hybrid = arm.get('saberrig_fingers_mode') == 'HYBRID_FK_PROCEDURAL'
            box.operator('saberrig.audit_finger_fk', text='Audit Fingers', icon='VIEWZOOM')
            if not hybrid:
                box.operator('saberrig.upgrade_finger_fk', icon='ADD')
            else:
                box.label(text='Manual FK + procedural sliders', icon='CHECKMARK')
                row = box.row(align=True)
                for side in ('L', 'R', ''):
                    op = row.operator('saberrig.reset_finger_fk', text='Reset FK ' + (side or 'All'))
                    op.side = side
                box.operator('saberrig.reset_finger_controls', text='Reset Procedural Sliders')
            box.label(text='Procedural Finger Presets')
            for side in ('L','R','BOTH'):
                row=box.row(align=True);row.label(text=side.title())
                for preset in uma_pose_tools.PRESETS:
                    op=row.operator('saberrig.uma_pose_tools',text=preset.title());op.operation='FINGER';op.side=side;op.preset=preset



class SR_PT_UMASetup(_UMAAnimatorPanel, Panel):
    bl_idname = 'SR_PT_uma_setup'
    bl_label = 'Rig Setup & Maintenance'
    bl_order = 3
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        arm = self.armature(context)
        if uma_build.missing_space_dependencies(arm):
            layout.label(text='Core recovery required; use Build SaberRig', icon='ERROR')
            layout.label(text='Refresh Rig Widgets does not rebuild bones', icon='INFO')
        else:
            _generic_builders(layout, arm, 'Uma Musume')
        tx = rig_transaction.last(arm, bpy.data.filepath)
        if tx:
            tbox = layout.box()
            tbox.label(text='Build Transaction | ' + tx['status'].replace('_',' ').title(), icon='INFO')
            if tx['status'] == 'READ_ONLY_VERIFIED':
                tbox.label(text='Verified reuse; no checkpoint or rig writes', icon='CHECKMARK')
            if tx.get('timings_ms'):
                tbox.label(text=f"Build time: {tx['timings_ms']['total_ms']/1000:.3f} s")
            if tx.get('error'):
                tbox.label(text=tx['error'][:100], icon='ERROR')
            if tx['status'] == 'ROLLED_BACK_VERIFIED':
                tbox.label(text='Recovered file open; use Save As to continue', icon='INFO')
            if tx['status'] == 'ROLLBACK_UNVERIFIED':
                tbox.label(text='Do not save over original; inspect recovery file', icon='ERROR')
            if tx['status'] != 'COMMITTED' and tx.get('checkpoint'):
                tbox.label(text='Checkpoint path and full journal in console', icon='INFO')
        if uma_build.REPORT in arm or (tx and tx['status'] == 'READ_ONLY_VERIFIED'):
            try:
                report = tx['build'] if tx and tx['status'] == 'READ_ONLY_VERIFIED' else json.loads(str(arm[uma_build.REPORT]))
                box = layout.box()
                box.label(text='One-click build | ' + report.get('status', '?'), icon='INFO')
                for item in report.get('stages', []):
                    row = box.row(align=True)
                    row.label(text=item['name'], icon='ERROR' if item['status'] == 'FAILED' else 'CHECKMARK' if item['status'] not in ('SKIPPED', 'NOT_APPLICABLE') else 'INFO')
                    row.label(text=item['status'])
                    if 'elapsed_ms' in item:
                        row.label(text=f"{item['elapsed_ms']:.1f} ms")
                if 'structure_unchanged' in report:
                    box.label(text='Reference structure: ' + ('unchanged' if report['structure_unchanged'] else 'changed'), icon='INFO')
                animation = report.get('animation_preservation', {})
                if animation:
                    box.label(text='Animation: ' + animation.get('status', '?').replace('_', ' ').title(), icon='INFO')
                    sample = animation.get('after', animation.get('before', {}))
                    box.label(text=f"{sample.get('actions', 0)} Actions | {sample.get('curves', 0)} curves | {sample.get('keyframes', 0)} keys")
                repair = report.get('incremental_repair', {})
                if repair.get('planned'):
                    box.label(text=f"Incremental repair: {repair.get('status', '?')} | {len(repair['planned'])} planned", icon='INFO')
                repeat = report.get('repeat_build', {})
                if repeat:
                    box.label(text='Repeat build: ' + repeat.get('status', '?').replace('_', ' ').title(), icon='INFO')
                    delta = repeat.get('delta', {})
                    box.label(text=f"Delta: {delta.get('bones', 0):+d} bones | {delta.get('constraints', 0):+d} constraints | {delta.get('drivers', 0):+d} drivers")
                if report.get('error'):
                    box.label(text=str(report['error'])[:90], icon='ERROR')
                for warning in report.get('warnings', [])[:5]:
                    box.label(text=str(warning)[:90], icon='INFO')
            except (ValueError, TypeError, KeyError):
                pass
        box = layout.box()
        box.label(text='Rig Integrity', icon='INFO')
        try:
            snapshot = json.loads(str(arm.get(rig_integrity.REPORT, '{}')))
            if isinstance(snapshot, dict) and snapshot:
                box.label(text='Last validation: ' + str(snapshot.get('state', '?')).replace('_', ' ').title())
                box.label(text=f"{snapshot.get('bones', 0)} bones | {snapshot.get('edges', 0)} references")
                box.label(text=f"{snapshot.get('errors', 0)} broken references | {snapshot.get('warnings', 0)} warnings")
        except (ValueError, TypeError, KeyError):
            pass
        box.operator('saberrig.run_rig_qa', text='Validate Rig', icon='CHECKMARK')
        if 'saberrig_qa_status' in arm:
            box.label(text='QA: ' + str(arm['saberrig_qa_status']) + ' | ' + str(arm.get('saberrig_qa_error_count', 0)) + ' errors')
            box.operator('saberrig.export_rig_qa', text='Export QA Report', icon='EXPORT')
        if arm.get('saberrig_arms_ik_built', False):
            box = layout.box()
            box.label(text='UMA Elbow IK', icon='CON_KINEMATIC')
            col = box.column(align=True)
            col.operator('saberrig.uma_elbow_calibration', text='Audit Elbows').repair = False
            col.operator('saberrig.uma_elbow_calibration', text='Repair UMA Elbow IK').repair = True
            box.label(text='Preserves controls and FK/IK modes', icon='INFO')


class SR_PT_EndfieldPanel(Panel):
    bl_label = 'Arknights: Endfield'
    bl_order = 40
    bl_idname = 'SR_PT_endfield'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'SaberRig'
    bl_parent_id = 'SR_PT_main'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        arm = _resolve_armature(context, context.scene.saberrig_state)
        profile = _current_profile(context, arm)
        if profile not in ('ENDFIELD_SEGMENTED', 'ENDFIELD_BIPED'):
            _profile_preview(layout, profile, 'Arknights: Endfield', _ENDFIELD_FEATURES)
            return
        layout.label(text='Detected: ' + _profile_label(profile), icon='CHECKMARK')
        if profile == 'ENDFIELD_BIPED':
            result = ae_biped.audit(arm)
            status = result.get('status', 'UNKNOWN')
            box = layout.box()
            box.label(text='AE Biped Control Foundation', icon='ARMATURE_DATA')
            box.label(text='State: ' + status,
                      icon='CHECKMARK' if status == 'COMPLETE' else 'INFO')
            if status == 'NOT_INSTALLED':
                box.label(text='25 FK controls / 23 independent mechanisms')
                box.label(text='Build auto-fixes validated rigid attachments', icon='LINKED')
                box.label(text='Source anatomy, twists and weights unchanged')
                row = box.row(align=True)
                row.operator('saberrig.ae_biped_audit', text='Preflight', icon='VIEWZOOM')
                row.operator('saberrig.ae_biped_build', text='Build AE Controls', icon='BONE_DATA')
            elif status == 'COMPLETE':
                # Existing Endfield rigs can carry attachment records created by
                # earlier releases. Expose recovery/sync without adding a second
                # character-specific control panel.
                bound = bool(arm.get(ae_fx_attachments.PILOT_KEY))
                if bound and ae_auto_attachments.is_owned(arm):
                    box.label(text='Rigid attachments: managed by AE Build', icon='CHECKMARK')
                elif bound:
                    box.label(text='Rigid attachments: legacy - adopt ownership', icon='INFO')
                    box.operator('saberrig.ae_auto_attachments_sync',
                        text='Sync Existing Rigid Attachments', icon='LINKED')
                elif ae_auto_attachments._present(context, arm):
                    box.operator('saberrig.ae_auto_attachments_sync',
                        text='Sync AE Rigid Attachments (Existing Rig)', icon='LINKED')
                else:
                    box.label(text='Rigid attachments: no verified migration', icon='INFO')
                pilot = ae_ik._audit(arm)
                ik_box = box.box()
                ik_box.label(text='Left Arm FK/IK (Experimental)', icon='CONSTRAINT_BONE')
                if pilot['status'] == 'NOT_INSTALLED':
                    ik_box.label(text='Working FK is preserved; IK starts disabled')
                    ik_box.operator('saberrig.ae_ik_l_build', text='Add Left Arm IK', icon='CONSTRAINT_BONE')
                elif pilot['status'] == 'COMPLETE':
                    ik_box.label(text='Current left-arm mode: ' + pilot['mode'])
                    row = ik_box.row(align=True)
                    op = row.operator('saberrig.ae_ik_l_switch',
                        text='Snap FK', icon='BONE_DATA')
                    op.target_mode = 'FK'
                    op = row.operator('saberrig.ae_ik_l_switch',
                        text='Snap IK', icon='CONSTRAINT_BONE')
                    op.target_mode = 'IK'
                    ik_box.operator('saberrig.ae_ik_l_reset_pole',
                        text='Reset Elbow Pole (Current Pose)', icon='LOOP_BACK')
                    ik_box.operator('saberrig.ae_ik_l_remove',
                        text='Remove Left Arm IK (in FK)', icon='TRASH')
                else:
                    ik_box.alert = True
                    ik_box.label(text='IK incomplete - recover from saved copy', icon='ERROR')
                # Each limb IK extension owns its own controls and manifest.
                # Building another limb must not reinstall or retune left-arm IK.
                for limb_title, module, stem, pole_title in (
                    ('Right Arm', ae_ik_arm_r, 'ae_ik_r', 'Elbow'),
                    ('Left Leg', ae_ik_leg_l, 'ae_ik_ll', 'Knee'),
                    ('Right Leg', ae_ik_leg_r, 'ae_ik_lr', 'Knee')):
                    ext = module._audit(arm)
                    limb_box = box.box()
                    limb_box.label(text=limb_title + ' FK/IK (Experimental)', icon='CONSTRAINT_BONE')
                    if ext['status'] == 'NOT_INSTALLED':
                        limb_box.operator('saberrig.' + stem + '_build',
                                          text='Add ' + limb_title + ' IK', icon='CONSTRAINT_BONE')
                    elif ext['status'] == 'COMPLETE':
                        limb_box.label(text='Mode: ' + ext['mode'])
                        row = limb_box.row(align=True)
                        op = row.operator('saberrig.' + stem + '_switch',
                                          text='Snap FK', icon='BONE_DATA')
                        op.target_mode = 'FK'
                        op = row.operator('saberrig.' + stem + '_switch',
                                          text='Snap IK', icon='CONSTRAINT_BONE')
                        op.target_mode = 'IK'
                        if pole_title == 'Knee':
                            # Foot Follow is a per-leg user preference. Keep its
                            # controls next to that leg's FK/IK mode switches.
                            prefer = ae_leg_foot_follow.preference(arm, module.__dict__)
                            opts = limb_box.row(align=True)
                            op = opts.operator('saberrig.ae_leg_foot_follow',
                                text='Foot Follow ON', icon='CON_KINEMATIC', depress=prefer)
                            op.side = 'L' if stem.endswith('_ll') else 'R'
                            op.enabled = True
                            op = opts.operator('saberrig.ae_leg_foot_follow',
                                text='Static Pole', icon='EMPTY_ARROWS', depress=not prefer)
                            op.side = 'L' if stem.endswith('_ll') else 'R'
                            op.enabled = False
                            if prefer:
                                limb_box.label(text='Activates automatically on Snap IK', icon='INFO')
                                limb_box.label(text='Manual Knee Pole inactive in Follow IK', icon='INFO')
                        limb_box.operator('saberrig.' + stem + '_reset_pole',
                                           text='Reset ' + pole_title + ' Pole', icon='LOOP_BACK')
                        limb_box.operator('saberrig.' + stem + '_remove',
                                           text='Remove ' + limb_title + ' IK (in FK)', icon='TRASH')
                    else:
                        limb_box.alert = True
                        limb_box.label(text='Incomplete IK; restore saved copy', icon='ERROR')
                row = box.row(align=True)
                row.operator('saberrig.ae_biped_audit', text='Audit', icon='CHECKMARK')
                row.operator('saberrig.ae_biped_restore_baseline', text='Restore Calibrated Pose', icon='LOOP_BACK')
                row = box.row(align=True)
                manifest = None
                try:
                    import json as _ae_json
                    manifest = _ae_json.loads(str(arm.get(ae_biped.MANIFEST_KEY, '{}')))
                except (TypeError, ValueError):
                    pass
                if manifest and 'collection_organization' in manifest:
                    vis_box = box.box()
                    vis_box.label(text='AE Bone Collections', icon='GROUP_BONE')
                    a = ae_biped.engine._find_bone_collection(arm.data, 'SaberRig AE Source Auxiliary')
                    d = ae_biped.engine._find_bone_collection(arm.data, 'SaberRig AE Source Deform')
                    if a is not None and d is not None:
                        vis_box.label(text='Auxiliary: ' + ('Visible' if a.is_visible else 'Hidden'))
                        vis_box.label(text='Original main: ' + ('Visible' if d.is_visible else 'Hidden'))
                    vis_box.operator('saberrig.ae_biped_show_controls', text='Show Controls Only', icon='HIDE_OFF')
                    vis_box.operator('saberrig.ae_biped_toggle_auxiliary', text='Show / Hide Auxiliary Bones', icon='BONE_DATA')
                    vis_box.operator('saberrig.ae_biped_toggle_source', text='Show / Hide Original Skeleton', icon='ARMATURE_DATA')
                else:
                    box.operator('saberrig.ae_biped_organize_collections',
                        text='Organize AE Bone Collections', icon='GROUP_BONE')
                row = box.row(align=True)
                row.operator('saberrig.ae_biped_remove', text='Remove AE Controls', icon='TRASH')
            else:
                box.alert = True
                box.label(text='Unexpected AE state: inspect before editing', icon='ERROR')
                box.operator('saberrig.ae_biped_audit', text='Inspect AE State', icon='VIEWZOOM')
            layout.label(text='Experimental AE controls: keep a backup .blend', icon='INFO')
            layout.label(text='Generic builders are locked while AE layer exists', icon='LOCKED')
        else:
            _generic_builders(layout, arm, 'Endfield Segmented', experimental=True)
            if _foundation_is_prepared(arm):
                _secondary(layout, arm, 'Endfield')
            layout.label(text='Segmented rig: generic builder only', icon='INFO')


class SR_PT_RigControlsPanel(Panel):
    bl_label = "Animation Controls"
    bl_order = 0
    bl_idname = "SR_PT_animation_controls"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SaberRig"
    bl_parent_id = "SR_PT_fgo_arcade"

    def draw(self, context):
        layout = self.layout
        state = context.scene.saberrig_state
        arm = _resolve_armature(context, state)
        if not arm or not _fgo_is_candidate(arm):
            _profile_preview(layout, _current_profile(context, arm), 'FGO Arcade',
                             _FGO_ANIMATION_FEATURES)
            return
        manifest = _fgo_limb_rig_manifest(arm)
        if not manifest:
            layout.label(text='Run Prepare SaberRig first', icon='INFO')
            preview = layout.column(align=True)
            preview.enabled = False
            for title, icon in _FGO_ANIMATION_FEATURES:
                preview.label(text=title, icon=icon)
            return
        chains = manifest.get('chains', {})
        for key, label, icon in (
            ('ARM_L','Left Arm','HAND'), ('ARM_R','Right Arm','HAND'),
            ('LEG_L','Left Leg','CON_KINEMATIC'), ('LEG_R','Right Leg','CON_KINEMATIC')):
            spec = chains.get(key)
            if not spec:
                continue
            mode = spec.get('mode', 'FK')
            row = layout.row(align=True)
            row.label(text=label, icon=icon)
            for target in ('FK','IK'):
                op = row.operator('saberrig.fgo36_switch', text=target, depress=mode==target)
                op.chain = key
                op.mode = target
        row = layout.row(align=True)
        for chain, name in (('ARM_L','Hand L'),('ARM_R','Hand R')):
            op = row.operator('saberrig.fgo364_find_ik_control', text=name, icon='VIEWZOOM')
            op.chain = chain
        row = layout.row(align=True)
        for chain, name in (('LEG_L','Foot L'),('LEG_R','Foot R')):
            op = row.operator('saberrig.fgo364_find_ik_control', text=name, icon='VIEWZOOM')
            op.chain = chain
        layout.prop(arm,'show_in_front',text='Controls In Front')


class SR_PT_FGOArcadePanel(Panel):
    bl_label = "FGO Arcade"
    bl_order = 30
    bl_idname = "SR_PT_fgo_arcade"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SaberRig"
    bl_parent_id = "SR_PT_main"

    def draw(self, context):
        layout = self.layout
        arm = _resolve_armature(context, context.scene.saberrig_state)
        if not arm or not _fgo_is_candidate(arm):
            _profile_preview(layout, _current_profile(context, arm), 'FGO Arcade',
                             _FGO_FEATURES)
            return
        status = _fgo_auto_setup_state(arm)
        box = layout.box()
        box.label(text='Use Build SaberRig in the main header', icon='INFO')
        flags = status.get('flags', {})
        for title, keys in (
            ('Skeleton & IK/FK',('bridge','ikfk','leg_ik')),
            ('Arms & Thighs',('arms','thighs')),
            ('Knee Follow',('poles',)),
            ('Squat & Torso Lean',('squat','lean'))):
            passed = all(flags.get(key, False) for key in keys)
            row = box.row(align=True)
            row.label(text=title, icon='CHECKMARK' if passed else 'RADIOBUT_OFF')
            row.label(text='Ready' if passed else 'Pending')
        if not status.get('ready'):
            box.label(text='Build checks the verified setup; incomplete rigs need review', icon='INFO')
        box.label(text='Extension guard not part of the verified FGO preset', icon='LOCKED')


class SR_PT_FGOPosePanel(Panel):
    bl_label = "Pelvis, Knees & Pose"
    bl_order = 10
    bl_idname = "SR_PT_fgo_pose"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SaberRig"
    bl_parent_id = "SR_PT_fgo_arcade"

    def draw(self, context):
        layout = self.layout
        arm = _resolve_armature(context, context.scene.saberrig_state)
        if not arm or not _fgo_is_candidate(arm):
            _profile_preview(layout, _current_profile(context, arm), 'FGO Arcade',
                             _FGO_POSE_FEATURES)
            return
        status = _fgo_auto_setup_state(arm)
        flags = status.get('flags', {})
        row = layout.row()
        row.enabled = bool(flags.get('squat'))
        row.scale_y = 1.25
        row.operator('saberrig.fgo3614_select', text='Select Pelvis  (lowerbody_jo)', icon='BONE_DATA')
        layout.label(text='Move pelvis down to squat; forward to lean', icon='INFO')
        guide = _fgo_knee_follow_manifest(arm)
        if guide:
            box = layout.box()
            box.label(text='Knee Plane', icon='CON_KINEMATIC')
            row = box.row(align=True)
            for target, label in (('FOLLOW','Foot Follow'),('STATIC','Original Pole')):
                op = row.operator('saberrig.fgo36132_mode', text=label,
                                  depress=(target=='FOLLOW' and bool(flags.get('poles'))))
                op.mode = target
            box.label(text='Foot Follow is the verified FGO preset', icon='INFO')
        row = layout.row(align=True)
        row.enabled = bool(flags.get('lean'))
        row.operator('saberrig.fgo36143_diagnose', text='Verify Torso Lean', icon='CHECKMARK')


class SR_PT_FGOQualityPanel(Panel):
    bl_label = "QA & Reports"
    bl_order = 20
    bl_idname = "SR_PT_fgo_quality"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SaberRig"
    bl_parent_id = "SR_PT_fgo_arcade"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        arm = _resolve_armature(context, context.scene.saberrig_state)
        if not arm or not _fgo_is_candidate(arm):
            _profile_preview(layout, _current_profile(context, arm), 'FGO Arcade',
                             _FGO_QA_FEATURES)
            return
        status = _fgo_auto_setup_state(arm)
        flags = status.get('flags', {})
        row = layout.row(align=True)
        row.operator('saberrig.analyze_fgo_arcade', text='Analyze FGO', icon='VIEWZOOM')
        row.operator('saberrig.fgo35_export_calibration', text='Bridge Report', icon='EXPORT')
        row = layout.row()
        row.enabled = bool(flags.get('poles'))
        row.operator('saberrig.fgo36132_sweep', text='3-Path Knee QA (restore)', icon='CON_KINEMATIC')
        row = layout.row()
        row.enabled = bool(flags.get('squat'))
        row.operator('saberrig.fgo3614_qa', text='5-Step Squat QA (restore)', icon='CON_KINEMATIC')
        row = layout.row()
        row.enabled = bool(flags.get('lean'))
        row.operator('saberrig.fgo36143_diagnose', text='Live Lean QA (restore)', icon='CHECKMARK')
        row = layout.row(align=True)
        row.operator('saberrig.fgo36132_export', text='Knee JSON', icon='EXPORT')
        row.operator('saberrig.fgo36143_export', text='Lean JSON', icon='EXPORT')
        layout.label(text='Tests restore their original pose', icon='INFO')
