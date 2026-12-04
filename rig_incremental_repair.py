# SPDX-License-Identifier: GPL-2.0-or-later
"""R4: narrowly scoped, additive repair of canonical UMA links.

Planning is read-only. No guessing rest frames, deleting existing constraints,
replacing drivers or repairing animated rigs. Caller supplies R3 checkpoint.
"""
from collections import Counter


def _items(coll):
    return list(coll.values()) if isinstance(coll, dict) else list(coll)


def require_unanimated(arm):
    for owner in (arm, arm.data):
        ad = getattr(owner, 'animation_data', None)
        if ad is not None and (getattr(ad, 'action', None) is not None or
                getattr(ad, 'use_tweak_mode', False) or len(getattr(ad, 'nla_tracks', ()))):
            raise RuntimeError('R4 repair blocked: active Action or NLA; use an unanimated copy')


def canonical_copy(c, arm, target):
    return (c is not None and c.type == 'COPY_TRANSFORMS' and c.target == arm and
            c.subtarget == target and not c.mute and c.owner_space == 'POSE' and
            c.target_space == 'POSE' and c.mix_mode == 'REPLACE')


def _drivers(arm):
    return _items(getattr(getattr(arm, 'animation_data', None), 'drivers', ()))


def body_plan(arm, expected, parents, links):
    """Only a missing link with an intact counterpart and empty owner stack."""
    missing = [row for row in links if arm.pose.bones.get(row[0]) is not None
               and arm.pose.bones.get(row[0]).constraints.get(row[1]) is None]
    if not missing:
        return []
    require_unanimated(arm)
    if not arm.get('saberrig_body_built'):
        raise RuntimeError('R4 repair blocked: body completion marker absent')
    # Verify the full control chain and parentless output bones.
    for name, (kind, source) in expected.items():
        b = arm.data.bones.get(name)
        if (b is None or not b.get('saberrig_generated') or b.get('saberrig_component') != 'BODY_CONTROLS'
                or b.get('saberrig_kind') != kind or b.use_deform or
                b.get('saberrig_source_bone') != source or arm.pose.bones.get(name) is None or
                getattr(getattr(b, 'parent', None), 'name', None) != parents.get(name)):
            raise RuntimeError('R4 repair blocked: ambiguous body structure '+name)
    roles = Counter(row[1].rsplit('_', 1)[-1] for row in missing)
    if any(n != 1 for n in roles.values()):
        raise RuntimeError('R4 repair blocked: both links of a body route are absent')
    for owner, name, typ, target, pole in links:
        pb = arm.pose.bones.get(owner)
        if pb is None or typ != 'COPY_TRANSFORMS' or pole is not None:
            raise RuntimeError('R4 repair blocked: invalid body endpoint')
        c = pb.constraints.get(name)
        if any(str(fc.data_path).startswith(pb.path_from_id()) for fc in _drivers(arm)):
            raise RuntimeError('R4 repair blocked: existing driver on '+owner)
        if c is None:
            # Insertion order cannot be inferred in a nonempty stack.
            if len(pb.constraints):
                raise RuntimeError('R4 repair blocked: nonempty constraint stack '+owner)
        elif not canonical_copy(c, arm, target) or abs(float(c.influence) - 1.0) > 1e-6:
            raise RuntimeError('R4 repair blocked: noncanonical body constraint '+name)
    return [('BODY_LINK', owner, name, target) for owner, name, _, target, _ in missing]


def space_driver_plan(arm, switch, constraint, control, index, available, canonical_targets, master):
    """A missing canonical scalar influence driver, never replace an existing one."""
    require_unanimated(arm)
    sb = arm.data.bones.get(switch)
    pb = arm.pose.bones.get(switch)
    if (sb is None or pb is None or getattr(getattr(sb, 'parent', None), 'name', None) != master
            or sb.use_deform or sb.get('saberrig_kind') != 'MCH' or sb.get('saberrig_source_bone') != control
            or set(available) != set(canonical_targets)):
        raise RuntimeError('R4 repair blocked: noncanonical animation-space hierarchy '+switch)
    # Check every anchor and the entire switch stack; the active space must not
    # be selected by a custom or differently ordered constraint.
    prefix = constraint.name.rsplit('_', 1)[0] + '_'
    expected_names = [prefix+s for s in ('ROOT','COG','CHEST','SHOULDER') if s in available]
    if [c.name for c in _items(pb.constraints)] != expected_names:
        raise RuntimeError('R4 repair blocked: noncanonical space constraint stack '+switch)
    for c in _items(pb.constraints):
        space = c.name[len(prefix):]
        anchor = arm.data.bones.get(c.subtarget)
        if (anchor is None or not anchor.get('saberrig_generated') or
                anchor.get('saberrig_component') != 'ANIMATION_SPACES' or
                anchor.get('saberrig_kind') != 'MCH' or anchor.use_deform or
                getattr(getattr(anchor, 'parent', None), 'name', None) != canonical_targets[space] or
                not canonical_copy(c, arm, anchor.name)):
            raise RuntimeError('R4 repair blocked: noncanonical space link '+c.name)
    path = constraint.path_from_id('influence')
    if any(fc.data_path == path for fc in _drivers(arm)):
        raise RuntimeError('R4 repair blocked: driver destination occupied '+path)
    return ('SPACE_DRIVER', switch, constraint.name, control, index, path)


def apply(arm, plan, add_copy, add_driver):
    """Only called after the R3 checkpoint and a repeated read-only preflight."""
    require_unanimated(arm)
    if len(set(plan)) != len(plan):
        raise RuntimeError('R4 duplicate repair plan')
    for row in plan:
        kind, owner, name, target = row[:4]
        pb = arm.pose.bones.get(owner)
        if pb is None:
            raise RuntimeError('R4 repair owner disappeared '+owner)
        if kind == 'BODY_LINK':
            if len(pb.constraints) or arm.pose.bones.get(target) is None:
                raise RuntimeError('R4 repair state changed '+name)
            c = add_copy(pb, arm, target, name)
            if c.name != name or not canonical_copy(c, arm, target) or abs(float(c.influence)-1.0)>1e-6:
                raise RuntimeError('R4 constraint verification failed '+name)
        elif kind == 'SPACE_DRIVER':
            c = pb.constraints.get(name)
            if (c is None or c.path_from_id('influence') != row[5] or
                    any(fc.data_path == row[5] for fc in _drivers(arm))):
                raise RuntimeError('R4 repair driver destination changed '+name)
            add_driver(arm, c, target, row[4])
        else:
            raise RuntimeError('R4 unknown repair operation')


def verify_delta(before, after, plan):
    """Confirm exactly the planned additions; no existing graph records changed."""
    b, a = before['graph'], after['graph']
    for key in ('nodes', 'components'):
        if b[key] != a[key]:
            raise RuntimeError('R4 repair changed existing '+key)
    for key, expected, identity in (
        ('constraints', {(r[1], r[2]) for r in plan if r[0]=='BODY_LINK'}, lambda c:(c['owner'],c['name'])),
        ('drivers', {r[5] for r in plan if r[0]=='SPACE_DRIVER'}, lambda c:c['path']),
    ):
        existing = [row for row in a[key] if identity(row) not in expected]
        added = [row for row in a[key] if identity(row) in expected]
        if existing != b[key] or len(added) != len(expected) or {identity(row) for row in added} != expected:
            raise RuntimeError('R4 repair changed unexpected '+key)
