# SPDX-License-Identifier: GPL-2.0-or-later
"""UMA animator collections: explicit, reversible presentation-only migration."""
from . import uma_animator_view as view, uma_rig_colors as colors

ROOT = 'SaberRig Controls'
OWNER = 'saberrig_uma_a7_group'
MOVED = 'saberrig_uma_a7_moved'
GROUPS = {
    'GLOBAL': 'Root / COG', 'BODY': 'Body / Head',
    'ARM_L': 'Arms L', 'ARM_R': 'Arms R', 'LEG_L': 'Legs L', 'LEG_R': 'Legs R',
    'FACE': 'Face', 'AUX': 'Other Controls',
}
EXISTING = (
    ('SaberRig Finger Master', 'Finger Masters'), ('SaberRig Finger FK.L', 'Fingers L'),
    ('SaberRig Finger FK.R', 'Fingers R'), ('SaberRig Hair FK', 'Hair'),
    ('SaberRig Ear FK', 'Ears'), ('SaberRig Tail FK', 'Tail'),
)


def name_for(key):
    return 'SaberRig UMA ' + GROUPS[key].replace(' / ', ' - ')


def category(pb):
    if not colors._eligible(pb):
        return None
    component = str(pb.bone.get('saberrig_component', ''))
    if component in ('FINGER_CONTROLS', 'UMA_HAIR_FK', 'UMA_EAR_FK', 'UMA_TAIL_FK'):
        return None  # Existing builders own their respective collections.
    semantic = colors.category(pb)
    if component in ('ARMS_FK', 'ARMS_IK', 'LEGS_FK', 'LEGS_IK'):
        if semantic in ('LEFT', 'RIGHT'):
            return ('ARM_' if component.startswith('ARMS') else 'LEG_') + semantic[0]
        return 'AUX'
    return semantic if semantic in ('GLOBAL', 'BODY', 'FACE') else 'AUX'


def guard(arm):
    if not view.applies(arm) or not view.editable(arm) or arm.mode not in ('OBJECT', 'POSE'):
        raise RuntimeError('Animator Collections requires a local single-user UMA rig outside Edit Mode')
    if arm.get(view.MODE_KEY) == 'TECHNICAL' or view.COLLECTION_KEY in arm.data:
        raise RuntimeError('Leave Technical View before organizing collections')
    if any(c.is_solo for c in arm.data.collections_all):
        raise RuntimeError('Clear Bone Collection Solo before organizing collections')
    root = arm.data.collections_all.get(ROOT)
    if root is None:
        raise RuntimeError('Prepare SaberRig first')
    return root


def owned(arm):
    return [c for c in arm.data.collections_all if c.get(OWNER) in GROUPS]


def groups(arm):
    """Read-only UI rows; retain previous family collections, including hidden ones."""
    found = {c.get(OWNER): c for c in owned(arm)}
    rows = [(GROUPS[k], found[k]) for k in GROUPS if k in found]
    for name, label in EXISTING:
        c = arm.data.collections_all.get(name)
        if c is not None:
            rows.append((label, c))
    root = arm.data.collections_all.get(ROOT)
    if root is not None:
        rows.append(('Controls (parent / ungrouped)', root))
    return rows


def plan(arm, root):
    rows, skipped = [], 0
    for pb in arm.pose.bones:
        key = category(pb)
        if key is None:
            continue
        b = pb.bone
        # Never change user memberships, including custom collections that can
        # override a collection's hide toggle. Existing A7 groups remain intact.
        if len(b.collections) == 1 and b.collections[0] == root:
            rows.append((b, key))
        elif not any(c.get(OWNER) == key for c in b.collections):
            skipped += 1
    return rows, skipped


def _has_collection(bone, collection):
    # RNA collections accept names (not BoneCollection objects) in __contains__.
    return bone.collections.get(collection.name) == collection


def organize(arm):
    root = guard(arm)
    rows, skipped = plan(arm, root)
    targets = {}
    for c in owned(arm):
        key = c.get(OWNER)
        if key in targets or c.parent != root:
            raise RuntimeError('A7 group ownership or hierarchy conflict: ' + c.name)
        targets[key] = c
    for key in {k for _, k in rows}:
        if key not in targets and arm.data.collections_all.get(name_for(key)) is not None:
            raise RuntimeError('Existing non-A7 collection uses reserved name: ' + name_for(key))
    created, journal = [], []
    try:
        for key in GROUPS:
            if key not in targets and any(k == key for _, k in rows):
                c = arm.data.collections.new(name_for(key), parent=root)
                created.append(c)
                c[OWNER] = key
                c.is_visible = True
                targets[key] = c
        for b, key in rows:
            c = targets[key]
            old = b.get(MOVED)
            journal.append((b, c, old))
            c.assign(b)
            if not _has_collection(b, c):
                raise RuntimeError('Could not assign ' + b.name)
            root.unassign(b)
            if _has_collection(b, root):
                raise RuntimeError('Could not unassign ' + b.name)
            b[MOVED] = key
    except Exception:
        for b, c, old in reversed(journal):
            root.assign(b)
            c.unassign(b)
            if old is None:
                if MOVED in b:
                    del b[MOVED]
            else:
                b[MOVED] = old
        for c in reversed(created):
            arm.data.collections.remove(c)
        raise
    return len(rows), skipped


def restore(arm):
    root = guard(arm)
    rows = []
    for b in arm.data.bones:
        key = b.get(MOVED)
        if key not in GROUPS or not b.get('saberrig_generated'):
            continue
        matches = [c for c in b.collections if c.get(OWNER) == key]
        if len(matches) > 1:
            raise RuntimeError('Ambiguous A7 membership: ' + b.name)
        # A manually moved bone stays where its user put it.
        if matches:
            rows.append((b, matches[0], _has_collection(b, root), key))
    journal = []
    try:
        for b, c, had_root, key in rows:
            journal.append((b, c, had_root, key))
            root.assign(b)
            if not _has_collection(b, root):
                raise RuntimeError('Could not restore ' + b.name)
            c.unassign(b)
            if _has_collection(b, c):
                raise RuntimeError('Could not remove A7 membership: ' + b.name)
            del b[MOVED]
    except Exception:
        for b, c, had_root, key in reversed(journal):
            c.assign(b)
            if not had_root:
                root.unassign(b)
            b[MOVED] = key
        raise
    for b in arm.data.bones:
        if b.get(MOVED) in GROUPS and not any(c.get(OWNER) == b.get(MOVED) for c in b.collections):
            del b[MOVED]
    cleanup_empty(arm)
    return len(rows)


def cleanup_empty(arm):
    """Never delete a group containing user bones or nested collections."""
    if not view.applies(arm):
        return
    for c in owned(arm):
        if not c.bones and not c.children:
            arm.data.collections.remove(c)


def set_all(arm, visible):
    guard(arm)
    rows = groups(arm)
    # Showing children is insufficient if their parent is hidden. Show the
    # original Controls parent too; never change foreign parents or solo flags.
    previous = [(c, c.is_visible) for _, c in rows]
    try:
        for _, c in rows:
            c.is_visible = bool(visible)
    except Exception:
        for c, old in previous:
            c.is_visible = old
        raise
    return len(rows)
