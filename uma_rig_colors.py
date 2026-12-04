# SPDX-License-Identifier: GPL-2.0-or-later
"""UMA-only, reversible pose-bone colors. No changes to transforms or widgets."""
import json
import re
from . import uma_animator_view as view

STATE = 'saberrig_uma_semantic_colors_enabled'
BACKUP = 'saberrig_uma_original_pose_color'
# Independent semantic palette; RGB triplets are Blender UI color values.
PALETTE = {
    'LEFT': (228, 84, 84), 'RIGHT': (72, 141, 228),
    'BODY': (233, 197, 76), 'GLOBAL': (87, 189, 120),
    'HAIR': (180, 138, 232), 'EAR': (230, 143, 203),
    'TAIL': (232, 155, 73), 'FACE': (77, 198, 205),
    'AUX': (182, 190, 201),
}
CHANNELS = ('normal', 'select', 'active')


def _eligible(pb):
    b = pb.bone
    return (pb.custom_shape is not None and bool(b.get('saberrig_generated'))
            and str(b.get('saberrig_kind', '')).upper() == 'CTRL')


def category(pb):
    b = pb.bone
    role = str(b.get('saberrig_semantic_role', '')).lower()
    name = pb.name.lower().removeprefix('sr_ctrl_')
    source = str(b.get('saberrig_source_bone', '')).lower()
    component = str(b.get('saberrig_component', '')).lower()
    tokens = set(re.split(r'[^a-z0-9]+', ' '.join((role, name, component))))
    for key, word, pattern in (('HAIR', 'hair', 'sp_he_hair'),
                               ('EAR', 'ear', 'sp_he_ear'),
                               ('TAIL', 'tail', 'sp_hi_tail')):
        if word in tokens or word + 's' in tokens or name.startswith(word) or source.startswith(pattern):
            return key
    if tokens.intersection({'face', 'facial', 'eye', 'eyes', 'eyelid', 'brow', 'jaw', 'mouth'}) or name.startswith(('eye', 'face', 'brow')):
        return 'FACE'
    if name in ('master', 'root', 'cog') or role in ('body.master', 'body.root', 'body.cog'):
        return 'GLOBAL'
    # Metadata may end with a segment index (e.g. finger.index.L.1).
    for value in (role, name):
        sides = set(re.split(r'[^a-z0-9]+', value)).intersection({'l', 'r', 'left', 'right'})
        if sides and sides <= {'l', 'left'}:
            return 'LEFT'
        if sides and sides <= {'r', 'right'}:
            return 'RIGHT'
    if role.startswith('body.') or name in ('hips', 'spine', 'chest', 'neck', 'head'):
        return 'BODY'
    return 'AUX'


def _read(color):
    return {'palette': color.palette, **{k: list(getattr(color.custom, k)) for k in CHANNELS}}


def _write(color, state):
    # Preserve dormant custom RGBs as well as the selected palette.
    color.palette = 'CUSTOM'
    for k in CHANNELS:
        setattr(color.custom, k, state[k])
    color.palette = state['palette']


def _snapshot(pb):
    state = json.loads(pb[BACKUP])
    if (not isinstance(state, dict) or not isinstance(state.get('palette'), str)
            or any(not isinstance(state.get(k), list) or len(state[k]) != 3
                   or any(not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in state[k])
                   for k in CHANNELS)):
        raise ValueError('Invalid original color snapshot: ' + pb.name)
    return state


def _scheme(pb):
    base = tuple(v / 255 for v in PALETTE[category(pb)])
    return {'palette': 'CUSTOM', 'normal': base,
            'select': tuple(v + (1-v)*0.32 for v in base),
            'active': tuple(v + (1-v)*0.72 for v in base)}


def _guard(arm):
    if not view.applies(arm) or not view.editable(arm) or getattr(arm, 'mode', '') == 'EDIT':
        raise RuntimeError('Rig Colors requires a local single-user UMA armature outside Edit Mode')


def _transaction(arm, rows, enabled):
    old_flag = arm.get(STATE)
    had_flag = STATE in arm
    previous = [(pb, _read(pb.color), pb.get(BACKUP), BACKUP in pb) for pb, _, _ in rows]
    try:
        for pb, target, original in rows:
            if enabled and BACKUP not in pb:
                pb[BACKUP] = json.dumps(original)
            _write(pb.color, target)
            if not enabled:
                del pb[BACKUP]
        arm[STATE] = enabled
    except Exception:
        for pb, color, backup, had_backup in reversed(previous):
            _write(pb.color, color)
            if had_backup:
                pb[BACKUP] = backup
            elif BACKUP in pb:
                del pb[BACKUP]
        if had_flag:
            arm[STATE] = old_flag
        elif STATE in arm:
            del arm[STATE]
        raise
    return len(rows)


def apply(arm, *, new_only=False):
    _guard(arm)
    rows = []
    for pb in arm.pose.bones:
        if not _eligible(pb):
            continue
        if BACKUP in pb:
            original = _snapshot(pb)
            if new_only:
                continue
        else:
            original = _read(pb.color)
        rows.append((pb, _scheme(pb), original))
    if not rows and new_only:
        return 0
    if not rows:
        raise RuntimeError('No generated controls with custom shapes found')
    return _transaction(arm, rows, True)


def restore(arm):
    _guard(arm)
    # Restore even if a previously colored control no longer has a shape.
    rows = [(pb, _snapshot(pb), None) for pb in arm.pose.bones if BACKUP in pb]
    return _transaction(arm, rows, False)


def reapply(arm):
    # Only new widgets are colored automatically; manual edits remain intact.
    if (view.applies(arm) and view.editable(arm) and getattr(arm, 'mode', '') != 'EDIT'
            and arm.get(STATE, True)):
        return apply(arm, new_only=True)
    return 0
