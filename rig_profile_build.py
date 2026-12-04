# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-aware transaction policy. No solver or character-specific mapping.
Specialized builders retain their own preflight and validation. Existing rigs
are reused only when their existing readiness check passes; no guessed repair.
"""
import re
from collections import defaultdict
from . import rig_integrity, rig_animation_preservation, rig_repeat_build, rig_transaction

UMA = 'UMA_MUSUME_MMD_HYBRID'
AE = 'ENDFIELD_BIPED'
FGO = 'FGO_ARCADE'
FOUNDATION = frozenset(('GENERIC_HUMANOID', 'MMD_STANDARD', 'ENDFIELD_SEGMENTED'))
SUPPORTED = FOUNDATION | {UMA, AE, FGO}


def require_profile(requested, detected, registered=''):
    if requested not in SUPPORTED or detected != requested:
        raise RuntimeError(f'Profile mismatch: requested {requested}, detected {detected}')
    if registered and registered != detected:
        raise RuntimeError(f'Registered profile {registered} conflicts with {detected}; inspect before Build')


def plan(profile, status, animated, footprint=False):
    if profile not in SUPPORTED - {UMA}:
        raise RuntimeError('No non-UMA Build adapter for ' + str(profile))
    if status == 'READY':
        return 'REUSE'
    if status != 'ABSENT' or footprint:
        raise RuntimeError(f'{profile}: existing setup incomplete or ambiguous; inspect in maintenance on a backup')
    if animated:
        raise RuntimeError(f'{profile}: animated rig requires installation; use an unanimated copy')
    return 'INSTALL'


def build(arm, profile, *, status, footprint, preflight, install, before_write, read_only=False):
    """Run one adapter under an already saved transaction. Status/preflight
    are read-only; install is the original specialized constructor."""
    if read_only and before_write is not None:
        raise RuntimeError('Read-only Build must not authorize writes')
    if before_write is None and not read_only:
        raise RuntimeError('Profile Build requires a transaction checkpoint')
    before = rig_integrity.inspect(arm)
    rig_integrity.require_safe(before)
    # Only explicit owned suffix collisions across profiles. AE has multiple
    # valid bones with the same component, so do not apply UMA semantic rules.
    nodes = {n['name']: n for n in before['graph']['nodes']}
    for name, row in nodes.items():
        m = re.fullmatch(r'(.+)\.\d{3,}', name)
        if m and row['generated'] and nodes.get(m[1], {}).get('generated'):
            raise RuntimeError('Generated bone collision: ' + name)
    constraints = defaultdict(set)
    for row in before['graph']['constraints']:
        if not row['managed_name']:
            continue
        names = constraints[row['owner']]
        if row['name'] in names:
            raise RuntimeError('Duplicate managed constraint: ' + row['name'])
        names.add(row['name'])
    for names in constraints.values():
        for name in names:
            m = re.fullmatch(r'(.+)\.\d{3,}', name)
            if m and m[1] in names:
                raise RuntimeError('Managed constraint collision: ' + name)
    animated = rig_animation_preservation.has_animation(arm)
    if read_only and any(getattr(getattr(owner, 'animation_data', None), 'use_tweak_mode', False)
                         for owner in (arm, arm.data)):
        raise RuntimeError('Exit NLA Tweak Mode before Build')
    decision = plan(profile, status(), animated, footprint())
    initial = before['summary']
    if read_only:
        if decision != 'REUSE':
            return None  # Checkpoint route must do the installation.
        first = rig_animation_preservation.snapshot(arm, structural_fingerprint=initial['fingerprint'])
        if status() != 'READY':
            raise RuntimeError('Profile readiness changed during read-only verification')
        after = rig_integrity.inspect(arm)
        rig_integrity.require_safe(after)
        final = after['summary']
        second = rig_animation_preservation.snapshot(arm, structural_fingerprint=final['fingerprint'])
        rig_animation_preservation.require_equal(first, second)
        stages = [{'name': 'Profile setup', 'status': 'REUSED', 'detail': 'Read-only verification'}]
        return dict(status='COMPLETE', profile=profile, stages=stages,
                    integrity_before=initial, integrity_after=final,
                    structure_unchanged=True,
                    repeat_build=rig_repeat_build.compare(initial, final, stages),
                    scope='FOUNDATION_ONLY' if profile in FOUNDATION else 'SPECIALIZED_SETUP',
                    animation_preservation={'status': 'VERIFIED_REUSE' if animated else 'NOT_APPLICABLE',
                                            'after': second})
    if decision == 'REUSE':
        # No writes to the armature (including visual settings). The outer
        # worker writes its journal in memory, not into another profile's ID.
        sample = rig_transaction.snapshot(arm)
        animation = rig_animation_preservation.snapshot(arm)
        before_write()
        after = rig_integrity.inspect(arm)
        rig_integrity.require_safe(after)
        if status() != 'READY' or rig_transaction.snapshot(arm) != sample:
            raise RuntimeError('Protected reuse changed the existing rig')
        rig_animation_preservation.require_equal(animation, rig_animation_preservation.snapshot(arm))
        detail = 'Existing specialized setup retained'
    else:
        preflight()
        before_write()
        # Do not impose the UMA teardown guard on specialized constructors:
        # their local rollback may remove bones created by that constructor.
        install()
        if status() != 'READY':
            raise RuntimeError('Specialized post-build validation failed')
        after = rig_integrity.inspect(arm)
        rig_integrity.require_safe(after)
        detail = 'Existing profile constructor completed'
    stages = [{'name': 'Profile setup', 'status': 'REUSED' if decision == 'REUSE' else 'BUILT', 'detail': detail}]
    result = dict(status='COMPLETE', profile=profile, stages=stages,
                  integrity_before=initial, integrity_after=after['summary'],
                  repeat_build=rig_repeat_build.compare(initial, after['summary'], stages),
                  scope='FOUNDATION_ONLY' if profile in FOUNDATION else 'SPECIALIZED_SETUP',
                  animation_preservation={'status': 'VERIFIED_REUSE' if animated else 'NOT_APPLICABLE'})
    if result['repeat_build']['status'] == 'UNEXPECTED_DRIFT':
        raise RuntimeError('Reference structure changed during protected reuse')
    return result
