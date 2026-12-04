# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative metadata recovery for existing UMA rigs. Never rebuild bones."""


def ownership(arm, component):
    return {b.name for b in arm.data.bones
            if b.get('saberrig_generated') and b.get('saberrig_component') == component}


def mismatch(arm, component, expected, owned):
    missing = sorted(set(expected) - owned)
    absent = [name for name in missing if arm.data.bones.get(name) is None]
    untagged = [name for name in missing if name not in absent]
    extra = sorted(owned - set(expected))
    parts = []
    if absent:
        parts.append('missing actual bones: ' + ', '.join(absent))
    if untagged:
        parts.append('missing ownership tags: ' + ', '.join(untagged))
    if extra:
        parts.append('unexpected owned bones: ' + ', '.join(extra))
    return f'{component}: ' + '; '.join(parts)


def body_tag_plan(arm, expected, parent_names):
    """Recover only non-conflicting CTRL tags backed by the installed body chain.

    All canonical controls and owned output mechanisms must already exist.
    Caller must verify the exact CTRL/MCH/source links and Animation Spaces
    before applying the returned metadata. No names or transforms are changed.
    """
    component = 'BODY_CONTROLS'
    owned = ownership(arm, component)
    missing = set(expected) - owned
    if not missing:
        return {}
    if (owned - set(expected) or any(arm.data.bones.get(n) is None for n in missing)
            or any(expected[n][0] != 'CTRL' for n in missing)):
        raise RuntimeError(mismatch(arm, component, expected, owned))
    # The owned MCH outputs provide independent evidence of an installed rig.
    # A renamed, replaced or deforming control must never be adopted by name.
    if not any(kind == 'MCH' and n in owned for n, (kind, _) in expected.items()):
        raise RuntimeError('BODY_CONTROLS: no owned output mechanisms; recovery blocked')
    for name, parent in parent_names.items():
        b = arm.data.bones.get(name)
        if b is None or getattr(getattr(b, 'parent', None), 'name', None) != parent or b.use_deform:
            raise RuntimeError('BODY_CONTROLS: invalid control hierarchy: ' + name)
    repairs = {}
    for name in sorted(missing):
        b = arm.data.bones.get(name)
        kind, source = expected[name]
        role = 'body.' + name.removeprefix('SR_CTRL_').lower()
        wanted = {'saberrig_generated': True, 'saberrig_component': component,
                  'saberrig_kind': kind, 'saberrig_semantic_role': role,
                  'saberrig_source_bone': source}
        if arm.pose.bones.get(name) is None or b.use_deform:
            raise RuntimeError('BODY_CONTROLS: invalid control: ' + name)
        for key, value in wanted.items():
            previous = b.get(key)
            if key == 'saberrig_generated':
                if previous not in (None, False, True):
                    raise RuntimeError('BODY_CONTROLS: conflicting metadata: ' + name + '/' + key)
            elif previous not in (None, '', value):
                raise RuntimeError('BODY_CONTROLS: conflicting metadata: ' + name + '/' + key)
        repairs[name] = wanted
    return repairs


def verify(arm, component, expected, links, *, repairs=None, missing_links=()):
    """Verify exact owned bone set and critical constraint routes, without writes."""
    repairs = repairs or {}
    owned = ownership(arm, component)
    if repairs and (component != 'BODY_CONTROLS' or set(repairs) & owned):
        raise RuntimeError('Invalid ownership repair plan')
    if owned | set(repairs) != set(expected):
        raise RuntimeError(mismatch(arm, component, expected, owned | set(repairs)))
    for name, (kind, source) in expected.items():
        b = arm.data.bones.get(name)
        proposed = repairs.get(name, {})
        if b is None or proposed.get('saberrig_kind', b.get('saberrig_kind')) != kind or b.use_deform or arm.pose.bones.get(name) is None:
            raise RuntimeError(f'{component}: invalid ownership or pose bone {name}')
        if source is not None and (proposed.get('saberrig_source_bone', b.get('saberrig_source_bone')) != source or arm.data.bones.get(source) is None):
            raise RuntimeError(f'{component}: invalid source reference {name}')
    for owner, name, typ, target, pole in links:
        pb = arm.pose.bones.get(owner)
        c = pb.constraints.get(name) if pb is not None else None
        if c is None and (owner, name) in missing_links and component == 'BODY_CONTROLS':
            continue
        if (c is None or c.type != typ or c.target != arm or c.subtarget != target
                or arm.data.bones.get(target) is None or getattr(c, 'mute', False)):
            raise RuntimeError(f'{component}: invalid constraint {owner}/{name}')
        if pole is not None and (c.pole_target != arm or c.pole_subtarget != pole or c.chain_count != 2):
            raise RuntimeError(f'{component}: invalid IK pole/chain {name}')


def apply(arm, flags, repairs=None):
    """Write verified metadata only; roll back both object and bone ID properties."""
    repairs = repairs or {}
    before = []
    def write(owner, key, value):
        before.append((owner, key, key in owner, owner.get(key)))
        owner[key] = value
    try:
        for flag in flags:
            if arm.get(flag):
                raise RuntimeError('Recovery state changed; re-run Build')
        for name, props in repairs.items():
            b = arm.data.bones.get(name)
            if b is None:
                raise RuntimeError('Recovery bone disappeared: ' + name)
            for key, value in props.items():
                if b.get(key) != value:
                    write(b, key, value)
        for flag in flags:
            write(arm, flag, True)
    except Exception:
        for owner, key, had, value in reversed(before):
            if had:
                owner[key] = value
            elif key in owner:
                del owner[key]
        raise


def legacy_body_candidate(arm, body_names):
    """Recognize only a completely absent body on an existing space-enabled rig."""
    return (bool(arm.get('saberrig_animation_spaces_built'))
            and not arm.get('saberrig_body_built')
            and not ownership(arm, 'BODY_CONTROLS')
            and all(arm.data.bones.get(n) is None for n in body_names))


def require_legacy_body(arm, body_names, source_names):
    """Read-only safety gate for adding a body to a native-anchor legacy rig."""
    if not legacy_body_candidate(arm, body_names):
        raise RuntimeError('Legacy Body migration: body is not wholly absent')
    ad = arm.animation_data
    if ad and (getattr(ad, 'action', None) is not None
               or getattr(ad, 'use_tweak_mode', False)
               or len(getattr(ad, 'nla_tracks', ()))):
        raise RuntimeError('Legacy Body migration: active Action or NLA; migrate on an unanimated copy')
    if any(str(key).startswith('saberrig_body_') and key != 'saberrig_body_built' for key in arm.keys()):
        raise RuntimeError('Legacy Body migration: stale body metadata; inspect before building')
    for pb in arm.pose.bones:
        constraints = list(pb.constraints.values()) if isinstance(pb.constraints, dict) else list(pb.constraints)
        if any(c.name.startswith('SR_BODY_') for c in constraints if hasattr(c, 'name')):
            raise RuntimeError('Legacy Body migration: stale body constraint '+pb.name)
    for name in set(source_names) - {None, ''}:
        b = arm.data.bones.get(name)
        pb = arm.pose.bones.get(name)
        if b is None or b.get('saberrig_generated') or pb is None or len(pb.constraints):
            raise RuntimeError('Legacy Body migration: invalid or constrained native body source '+str(name))
    # Drivers on body sources would change semantics when the new CTRL/MCH
    # chain takes ownership. Do not silently override them.
    if ad:
        for fc in ad.drivers:
            path = str(fc.data_path)
            if any(path.startswith('pose.bones["'+n+'"]') for n in set(source_names) - {None, ''}) or 'SR_BODY_' in path or 'SR_MCH_Body_' in path or any(n in path for n in body_names):
                raise RuntimeError('Legacy Body migration: existing body driver '+path)
