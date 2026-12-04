# SPDX-License-Identifier: GPL-2.0-or-later
"""UMA hair FK: independent, additive local controls; no solver writes to CTRLs."""
import hashlib
import re
from . import uma_animator_view as view

COMPONENT = 'UMA_HAIR_FK'
PREFIX = 'SR_CTRL_Hair_'
CONSTRAINT = 'SR_UMA_HAIR_FK'
COLLECTION = 'SaberRig Hair FK'
MODE = 'saberrig_uma_hair_fk_mode'
BUILT = 'saberrig_uma_hair_fk_built'
COUNT = 'saberrig_uma_hair_fk_count'
MODES = ('MANUAL', 'SECONDARY', 'HYBRID')


def manual(arm):
    return view.applies(arm) and bool(arm.get(BUILT)) and arm.get(MODE) == 'MANUAL'


def name_for(source):
    # Stable, readable and under Blender's 63-byte bone-name limit.
    label = re.sub(r'[^A-Za-z0-9_]+', '_', source.removeprefix('Sp_He_Hair')).strip('_')[:32] or 'Segment'
    digest = hashlib.sha256(source.encode('utf-8')).hexdigest()[:12]
    return PREFIX + label + '_' + digest


def is_owned(b):
    return bool(b.get('saberrig_generated')) and b.get('saberrig_component') == COMPONENT


def is_hair(b):
    return (not view.generated(b) and re.match(r'^Sp_He_Hair', b.name, re.I) is not None
            and not re.search(r'ctrl|control|handle|target|pole|(?:^|_)ik(?:_|$)', b.name, re.I))


def unweighted_counterweight_widgets(arm):
    """Match PMX terminal counterweights only after inspecting skin weights."""
    candidates = {}
    for b in arm.data.bones:
        if not is_owned(b) or b.get('saberrig_kind') != 'CTRL':
            continue
        name = b.get('saberrig_source_bone', '')
        native = arm.data.bones.get(name)
        if (native is not None and is_hair(native) and not native.children
                and native.parent and name == native.parent.name+'錘'
                and is_hair(native.parent) and b.name == name_for(name)):
            candidates[name] = b.name
    if not candidates or len(arm.users_scene) != 1:
        return set()
    observed, weighted = set(), set()
    total = 0
    for ob in arm.users_scene[0].objects:
        if ob.type != 'MESH' or not any(m.type == 'ARMATURE' and m.object == arm for m in ob.modifiers):
            continue
        indices = {g.index:g.name for g in ob.vertex_groups if g.name in candidates}
        if not indices:
            continue
        if ob.mode != 'OBJECT':
            return set()
        total += len(ob.data.vertices)
        if total > 350_000:
            return set()
        observed.update(indices.values())
        for v in ob.data.vertices:
            for g in v.groups:
                if g.group in indices and g.weight > 0.0:
                    weighted.add(indices[g.group])
    return {candidates[n] for n in observed-weighted}


def _valid_wiggle(arm, source, c):
    if c.type != 'COPY_ROTATION' or not c.name.startswith('SR_WIGGLE_') or c.target != arm:
        return False
    b = arm.data.bones.get(c.subtarget)
    return (b is not None and b.get('saberrig_component') == 'SECONDARY_WIGGLE'
            and b.get('saberrig_wiggle_family') == 'HAIR'
            and b.get('saberrig_wiggle_source') == source)


def plan(arm, protected=()):
    """Strict native UMA names; no guessed descendants or foreign constraints."""
    protected = set(protected)
    rows, skipped = [], []
    for b in arm.data.bones:
        if not is_hair(b):
            continue
        pb = arm.pose.bones.get(b.name)
        if b.name in protected or b.length <= 1e-6 or pb is None or b.parent is None:
            skipped.append(b.name)
            continue
        if any(not _valid_wiggle(arm, b.name, c) for c in pb.constraints):
            skipped.append(b.name)
            continue
        n = name_for(b.name)
        if arm.data.bones.get(n) is not None:
            raise RuntimeError('Hair FK bone name already occupied: ' + n)
        rows.append((b.name, n, b.parent.name))
    if len({r[1] for r in rows}) != len(rows):
        raise RuntimeError('Hair FK name collision')
    return sorted(rows), skipped


def installed(arm):
    """Validate all owned links before mode changes; never repair by guessing."""
    rows = []
    sources = set()
    for b in arm.data.bones:
        if not is_owned(b):
            continue
        source = b.get('saberrig_source_bone', '')
        pb = arm.pose.bones.get(source)
        ctrl = arm.pose.bones.get(b.name)
        c = pb.constraints.get(CONSTRAINT) if pb is not None else None
        if (not source or source in sources or pb is None or ctrl is None or c is None
                or c.type != 'COPY_ROTATION' or c.target != arm or c.subtarget != b.name
                or c.owner_space != 'LOCAL' or c.target_space != 'LOCAL' or c.mix_mode != 'AFTER'
                or c.mute or b.use_deform or pb.bone.parent != b.parent):
            raise RuntimeError('Invalid Hair FK link: ' + b.name)
        sources.add(source)
        rows.append((pb, ctrl, c))
    if not rows or len(rows) != int(arm.get(COUNT, 0)):
        raise RuntimeError('Hair FK controls missing or inconsistent')
    return rows


def set_mode(arm, mode, reset_wiggle, apply_wiggle):
    if not view.applies(arm) or not view.editable(arm) or arm.mode not in ('OBJECT', 'POSE'):
        raise RuntimeError('Hair FK requires a local single-user UMA rig outside Edit Mode')
    if not arm.get(BUILT) or mode not in MODES:
        raise RuntimeError('Build Hair FK first and choose a valid mode')
    rows = installed(arm)
    if arm.get(MODE) == mode:
        return len(rows)
    old_mode = arm.get(MODE)
    old_influences = [(c, c.influence) for _, _, c in rows]
    try:
        arm[MODE] = mode
        for _, _, c in rows:
            c.influence = float(mode in ('MANUAL', 'HYBRID'))
        reset_wiggle(arm, families={'HAIR'})
        apply_wiggle(arm)
    except Exception:
        if old_mode is None:
            del arm[MODE]
        else:
            arm[MODE] = old_mode
        for c, influence in old_influences:
            c.influence = influence
        apply_wiggle(arm)
        raise
    return len(rows)
