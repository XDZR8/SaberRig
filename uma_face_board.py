# SPDX-License-Identifier: GPL-2.0-or-later
"""Native SaberRig sidebar UI on existing facial shape keys."""
import re
import unicodedata

import bpy

from . import uma_animator_view as view, uma_closeup, rig_transaction, rig_profile_build

# Exact aliases in priority order. Never use a substring to bind a control;
# PMX imports often include similarly named material effects and variants.
GROUPS = (
    ('Mouth', (
        ('A', ('あ', 'Viseme_A', 'Mouth_A', 'A')),
        ('I', ('い', 'Viseme_I', 'Mouth_I', 'I')),
        ('U', ('う', 'Viseme_U', 'Mouth_U', 'U')),
        ('E', ('え', 'Viseme_E', 'Mouth_E', 'E')),
        ('O', ('お', 'Viseme_O', 'Mouth_O', 'O')),
        ('Smile', ('にっこり', 'Smile', 'Mouth_Smile', 'にやり')),
    )),
    ('Eyelids', (
        ('Blink', ('まばたき', '瞬き', 'Blink', 'Eye_Blink')),
        ('Blink L', ('ウィンク左', 'ウィンク', 'Blink.L', 'Blink_L', 'Eye_Blink_L', 'Wink_L')),
        ('Blink R', ('ウィンク右', 'Blink.R', 'Blink_R', 'Eye_Blink_R', 'Wink_R')),
    )),
    ('Brows', (
        ('Brow up L', ('上左', 'Brow_Up.L', 'Brow_Up_L', 'Eyebrow_Up_L')),
        ('Brow up R', ('上右', 'Brow_Up.R', 'Brow_Up_R', 'Eyebrow_Up_R')),
        ('Brow down L', ('下左', 'Brow_Down.L', 'Brow_Down_L', 'Eyebrow_Down_L')),
        ('Brow down R', ('下右', 'Brow_Down.R', 'Brow_Down_R', 'Eyebrow_Down_R')),
    )),
)
ALIASES = {label: names for _, entries in GROUPS for label, names in entries}
LABELS = {'Brow up L': 'Raise L', 'Brow up R': 'Raise R',
          'Brow down L': 'Lower L', 'Brow down R': 'Lower R'}


# Standard blendshape conventions used by some FBX rigs. These are names,
# not claims about which morphs a particular game or model exports.
COMMON = {
    'A': ('Viseme_aa','Mouth_Aa','口あ'), 'I': ('Viseme_ih','Mouth_Ih','口い'),
    'U': ('Viseme_ou','Mouth_Ou','口う'), 'E': ('Viseme_e','口え'), 'O': ('Viseme_oh','Mouth_Oh','口お'),
    'Smile': ('MouthSmile','Smile_Both','口笑い'),
    'Blink': ('EyesClosed','Eye_Close','EyeBlinkBoth','目閉じ'),
    'Blink L': ('EyeBlinkLeft','LeftBlink','WinkLeft','ウインク左','左ウィンク'),
    'Blink R': ('EyeBlinkRight','RightBlink','WinkRight','ウインク右','右ウィンク'),
    'Brow up L': ('BrowOuterUpLeft','BrowRaiseLeft'),
    'Brow up R': ('BrowOuterUpRight','BrowRaiseRight'),
    'Brow down L': ('BrowDownLeft','BrowLowerLeft'),
    'Brow down R': ('BrowDownRight','BrowLowerRight'),
}
EXTRA = {
    'Jaw open': ('JawOpen', 'Jaw_Open', '顎開き'),
    'Smile L': ('MouthSmileLeft','Smile_L','SmileLeft'),
    'Smile R': ('MouthSmileRight','Smile_R','SmileRight'),
}
PROFILE_GROUPS = tuple(
    (group, tuple((label, tuple(n for n in names if len(n) > 1)+COMMON.get(label,()))
                  for label,names in entries)
     + (tuple(EXTRA.items()) if group == 'Mouth' else ()))
    for group,entries in GROUPS
)
PMX_GROUPS = tuple(
    (group, tuple((label, names + COMMON.get(label, ())) for label,names in entries)
     + (tuple(EXTRA.items()) if group == 'Mouth' else (
         (('Raise both', ('上', 'BrowUp')), ('Lower both', ('下', 'BrowDown'))) if group == 'Brows' else ())))
    for group,entries in GROUPS
)


ENDFIELD_GROUPS = tuple(
    (group, entries + ((('Close L', ()), ('Close R', ())) if group == 'Brows' else ()))
    for group,entries in PROFILE_GROUPS)
# Match the Endfield eyebrow LOD0 mesh stem and suffix. Do not treat arbitrary
# "close" keys as eyebrows.
AE_BROW = re.compile(r'(s_actor_[a-z0-9_]+_eyebrow_\d+)_lod0', re.I)
SEPARATORS = str.maketrans('', '', ' _.\t-')


def groups_for(arm, profile=None):
    if view.applies(arm) or profile == rig_profile_build.UMA:
        return GROUPS
    profile = profile or str(arm.get('saberrig_profile_id',''))
    if profile == 'MMD_STANDARD':
        return PMX_GROUPS
    if profile in ('ENDFIELD_BIPED','ENDFIELD_SEGMENTED'):
        return ENDFIELD_GROUPS
    return PROFILE_GROUPS


def normalized(s):
    return unicodedata.normalize('NFKC', s).strip().casefold()


def resolve(arm, objects, profile=None):
    """Bind one unambiguous face Key datablock, excluding duplicate aliases."""
    groups = groups_for(arm, profile)
    aliases_by_label = {label: names for _, entries in groups for label, names in entries}
    key_name = normalized if groups is GROUPS else lambda s: normalized(s).translate(SEPARATORS)
    ranked = []
    for obj, keys in uma_closeup.face_keys(arm, objects):
        names = {}
        for kb in keys.key_blocks:
            if kb != keys.reference_key:
                names.setdefault(key_name(kb.name), []).append(kb.name)
        rows = {}
        for label, aliases in aliases_by_label.items():
            for alias in aliases:
                matches = names.get(key_name(alias), ())
                if len(matches) == 1 and matches[0] not in rows.values():
                    rows[label] = matches[0]
                    break
                if len(matches) > 1:
                    break
        if groups is ENDFIELD_GROUPS and (m := AE_BROW.fullmatch(obj.name)):
            for side in ('L', 'R'):
                stem = f'{m.group(1)}_{side}_close'
                matches = names.get(key_name(stem), ())
                if len(matches) == 1 and matches[0] not in rows.values():
                    rows[f'Close {side}'] = matches[0]
        if rows:
            ranked.append((len(rows), keys, rows))
    ranked.sort(key=lambda x: -x[0])
    if not ranked:
        return None, {}, 'No matching facial shape keys'
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        return None, {}, 'Multiple face meshes match; use All Shape Keys'
    _, keys, rows = ranked[0]
    return keys, rows, ''


# Native FGO exports can put the face, lashes/eyelids, and brows on
# separate datablocks. Route each slider to its own mesh/key; do not
# overwrite the similarly named cheek morph or link separate values.
FGO_CHANNELS = (
    ('Mouth', 'face', (('A','a'), ('I','i'), ('U','u'), ('E','e'), ('O','o'), ('Smile','smile'))),
    ('Eyelids', 'eyelid', (('Blink','close'), ('Lids: laugh','laugh'))),
    ('Brows', 'eyebrow', (('Brows: angry','anger'),('Brows: sad','sad'),('Brows: laugh','laugh'))),
)


def channels(arm, objects, profile=None):
    """Return display sections of (channel ID, label, original ShapeKey)."""
    profile = profile or arm.get('saberrig_profile_id')
    if profile == 'FGO_ARCADE':
        parts = {}
        for obj, keys in uma_closeup.face_keys(arm, objects):
            m = re.fullmatch(r'(face|eyelid|eyebrow)_base_0(?:\.\d{3,})?', obj.name, re.I)
            if m:
                parts.setdefault(m.group(1).lower(), []).append(keys)
        groups = []
        for title, part, entries in FGO_CHANNELS:
            candidates = parts.get(part, ())
            if len(candidates) != 1:
                continue
            keys = candidates[0]
            rows = []
            for label, alias in entries:
                name = f'expr.{part}.{alias}'
                block = keys.key_blocks.get(name)
                if block is not None and block != keys.reference_key:
                    rows.append((name, label, block))
            if rows:
                groups.append((title, rows))
        if groups:
            return groups, ''
    keys, names, message = resolve(arm, objects, profile)
    if message:
        return (), message
    groups = []
    for title, entries in groups_for(arm, profile):
        rows = [(label, LABELS.get(label,label), keys.key_blocks.get(names[label]))
                for label,_ in entries if label in names]
        if rows:
            groups.append((title, rows))
    return groups, ''


def driven_paths(keys):
    return {f.data_path for f in keys.animation_data.drivers} if keys.animation_data else set()


def editable(context, keys, block):
    return (block is not None and keys.is_editable and not keys.library
            and not keys.override_library and not rig_transaction.busy()
            and not getattr(context.screen, 'is_animation_playing', False)
            and not getattr(context.scene, 'is_nla_tweakmode', False)
            and block.path_from_id('value') not in driven_paths(keys))


def insert_key(context, keys, block):
    if not editable(context, keys, block):
        return False
    return block.keyframe_insert(data_path='value', frame=context.scene.frame_current_final)


def available(arm, profile=None):
    return arm is not None and arm.type == 'ARMATURE' and (
        view.applies(arm) or (profile or arm.get('saberrig_profile_id')) in rig_profile_build.SUPPORTED)


def draw(layout, context, arm, profile=None):
    sections, message = channels(arm, context.view_layer.objects, profile)
    if message:
        layout.label(text=message, icon='INFO')
        return
    for title, entries in sections:
        box = layout.box()
        box.label(text=title)
        stack = box.column(align=True)
        for channel, label, block in entries:
            if block is None:
                continue
            keys = block.id_data
            row = stack.row(align=True)
            row.scale_y = 1.50
            can_edit = editable(context, keys, block)
            slider = row.row(align=True)
            slider.enabled = can_edit
            # Blender draws and edits the original property; no second set
            # of values, drivers, handlers, or shape keys to synchronize.
            slider.prop(block, 'value', text=label, slider=True)
            if block.path_from_id('value') in driven_paths(keys):
                row.label(text='', icon='DRIVER')
            else:
                button = row.row(align=True)
                button.enabled = can_edit
                button.scale_x = 1.30
                op = button.operator('saberrig.face_board_key', text='', icon='KEYFRAME')
                op.channel = channel


class SR_OT_FaceBoardKey(bpy.types.Operator):
    bl_idname = 'saberrig.face_board_key'
    bl_label = 'Insert Expression Keyframe'
    bl_description = 'Insert a keyframe on this expression only'
    bl_options = {'UNDO'}

    channel: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        arm = uma_closeup.target(context)
        from .ui import _current_profile
        profile = _current_profile(context, arm)
        if not available(arm, profile):
            return {'CANCELLED'}
        sections, _ = channels(arm, context.view_layer.objects, profile)
        block = next((b for _, rows in sections for channel, _, b in rows
                      if channel == self.channel), None)
        try:
            if block is not None and insert_key(context, block.id_data, block):
                return {'FINISHED'}
        except (RuntimeError, ValueError, TypeError) as err:
            self.report({'WARNING'}, str(err))
            return {'CANCELLED'}
        self.report({'WARNING'}, 'No editable facial channel for this control')
        return {'CANCELLED'}
