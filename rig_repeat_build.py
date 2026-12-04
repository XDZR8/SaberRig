# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative UMA repeat-build guards; no automatic deletion of duplicates."""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
import re

_SCOPE = ContextVar('saberrig_repeat_build_scope', default=None)
_SUFFIX = re.compile(r'^(.+)\.\d{3,}$')
_PREFIXES = {
    'BODY_CONTROLS': 'SR_BODY_', 'ARMS_FK': 'SR_ARMS_FK_',
    'ARMS_IK': 'SR_ARMS_IK_', 'LEGS_FK': 'SR_LEGS_FK_',
    'LEGS_IK': 'SR_LEGS_IK_', 'FINGER_CONTROLS': 'SR_FINGERS_',
    'ANIMATION_SPACES': 'SR_SPACE_', 'SECONDARY_WIGGLE': 'SR_WIGGLE_',
    'UMA_HAIR_FK': 'SR_UMA_HAIR_FK', 'UMA_EAR_FK': 'SR_UMA_EAR_FK',
    'UMA_TAIL_FK': 'SR_UMA_TAIL_FK',
}


def issues(arm, graph):
    """Detect only explicit duplicates or orphaned managed links. No name guesses
    for native bones, no cross-armature matching, no blanket numeric suffix ban.
    """
    found = []
    def add(code, name, detail, comp=''):
        found.append(dict(severity='ERROR', code=code, bone=name, message=detail, component=comp))
    nodes = {n['name']: n for n in graph['nodes']}
    identities = defaultdict(list)
    for name, n in sorted(nodes.items()):
        if not n['generated'] or n['component'] not in _PREFIXES:
            continue
        bone = arm.data.bones.get(name)
        role = str(bone.get('saberrig_semantic_role') or '') if bone is not None else ''
        if role and n['source'] and n['kind'] in ('CTRL','MCH'):
            identities[(n['component'], n['kind'], role, n['source'])].append(name)
        m = _SUFFIX.match(name)
        if m and m[1] in nodes and nodes[m[1]]['generated']:
            add('R2_BONE_SUFFIX_COLLISION', name, f'Generated name collides with {m[1]}', n['component'])
    for identity, names in sorted(identities.items()):
        if len(names) > 1:
            add('R2_BONE_ROLE_DUPLICATE', names[0], 'Repeated generated identity: ' + ', '.join(names), identity[0])
    by_owner = defaultdict(list)
    for c in graph['constraints']:
        if c['managed_name']:
            by_owner[c['owner']].append(c['name'])
            for comp, prefix in _PREFIXES.items():
                if c['name'].startswith(prefix) and graph['components'].get(comp, {}).get('status') == 'NOT_BUILT':
                    add('R2_ORPHAN_COMPONENT_LINK', c['owner'], f'{c["name"]}: {comp} is not built; cleanup would be unsafe', comp)
    for owner, names in sorted(by_owner.items()):
        seen = set()
        for name in sorted(names):
            if name in seen:
                add('R2_CONSTRAINT_DUPLICATE', owner, 'Repeated constraint: ' + name)
            seen.add(name)
        for name in sorted(seen):
            m = _SUFFIX.match(name)
            if m and m[1] in seen:
                add('R2_CONSTRAINT_SUFFIX_COLLISION', owner, f'{name} collides with {m[1]}')
    return found


@contextmanager
def protect_existing(arm):
    """One-click build is additive, not a component teardown operation.
    Scope the guard to the synchronous build, restoring it even on failure.
    """
    if _SCOPE.get() is not None:
        raise RuntimeError('A SaberRig Build is already running')
    token = _SCOPE.set((frozenset(b.name for b in arm.data.bones),
                        frozenset((p.name, c.name) for p in arm.pose.bones for c in p.constraints)))
    try:
        yield
    finally:
        _SCOPE.reset(token)


def require_new_name(name):
    if _SCOPE.get() is not None:
        raise RuntimeError('Build refused to replace occupied bone name: ' + name)


def require_removable(names):
    scope = _SCOPE.get()
    if scope is not None:
        overlap = sorted(scope[0].intersection(names))
        if overlap:
            raise RuntimeError('Build refused to remove existing bones: ' + ', '.join(overlap))


def require_removable_constraint(owner, name):
    scope = _SCOPE.get()
    if scope is not None and (owner, name) in scope[1]:
        raise RuntimeError(f'Build refused to remove existing constraint: {owner}/{name}')


def compare(before, after, stages):
    """No structural writes are expected for a pure reuse/presentation pass.
    Fingerprint changes on a real construction/migration are allowed, not hidden.
    """
    changed = before['fingerprint'] != after['fingerprint']
    reuse = all(s['status'] in {'REUSED','SYNCED','CHECKED','SKIPPED','NOT_APPLICABLE'} for s in stages)
    return dict(reuse_only=reuse, reference_structure_unchanged=not changed,
                status='INCOMPLETE' if any(s['status'] == 'FAILED' for s in stages) else
                'UNEXPECTED_DRIFT' if reuse and changed else 'REUSED' if reuse else 'UPDATED',
                delta={k: after[k]-before[k] for k in ('bones','generated','constraints','drivers','edges')})
