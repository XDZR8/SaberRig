# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only inventory of rig references; not a Blender evaluation graph.

Ownership is evidence, not inferred from a name alone. Source metadata is
recorded separately from transform dependencies. No pose evaluation, edits,
operators, driver execution, or file access takes place here.
"""
import hashlib
import json
import re
from collections import Counter, defaultdict
from . import rig_repeat_build

SCHEMA = 1
REPORT = 'saberrig_integrity_summary_json'
CORE = (
    ('BODY_CONTROLS', 'saberrig_body_built'),
    ('ARMS_FK', 'saberrig_arms_fk_built'),
    ('ARMS_IK', 'saberrig_arms_ik_built'),
    ('LEGS_FK', 'saberrig_legs_fk_built'),
    ('LEGS_IK', 'saberrig_legs_ik_built'),
    ('FINGER_CONTROLS', 'saberrig_fingers_built'),
    ('ANIMATION_SPACES', 'saberrig_animation_spaces_built'),
    ('SECONDARY_WIGGLE', 'saberrig_wiggle_built'),
    ('UMA_HAIR_FK', 'saberrig_uma_hair_fk_built'),
    ('UMA_EAR_FK', 'saberrig_uma_ear_fk_built'),
    ('UMA_TAIL_FK', 'saberrig_uma_tail_fk_built'),
)
TARGET_REQUIRED = frozenset(('COPY_LOCATION', 'COPY_ROTATION', 'COPY_SCALE',
    'COPY_TRANSFORMS', 'LIMIT_DISTANCE', 'TRACK_TO', 'DAMPED_TRACK',
    'LOCKED_TRACK', 'STRETCH_TO', 'CHILD_OF', 'TRANSFORM', 'IK'))
_PATH = re.compile(r'^pose\.bones\[("(?:\\.|[^"\\])*")\]')
_CONSTRAINT_PATH = re.compile(r'^\.constraints\[("(?:\\.|[^"\\])*")\]')


def _name(value):
    return str(getattr(value, 'name', '') or '')


def _items(value):
    if value is None:
        return ()
    return value.values() if isinstance(value, dict) else value


def _same(a, b):
    return a is b or (a is not None and b is not None and a == b)


def _path_bone(path):
    match = _PATH.match(str(path))
    if match:
        try:
            return json.loads(match.group(1)), str(path)[match.end():]
        except (ValueError, TypeError):
            pass
    return '', ''


def _constraint_name(rest):
    match = _CONSTRAINT_PATH.match(rest)
    if match:
        try:
            return json.loads(match.group(1))
        except (ValueError, TypeError):
            pass
    return ''


def _cycles(names, edges):
    """Iterative SCC, deterministic and safe for long chains. No recursion."""
    adj = {n: set() for n in names}
    rev = {n: set() for n in names}
    for a, b in edges:
        if a in adj and b in adj:
            adj[a].add(b)
            rev[b].add(a)
    visited, finish = set(), []
    for root in sorted(adj):
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(sorted(adj[root])))]
        while stack:
            n, children = stack[-1]
            child = next(children, None)
            if child is None:
                finish.append(n)
                stack.pop()
            elif child not in visited:
                visited.add(child)
                stack.append((child, iter(sorted(adj[child]))))
    visited.clear()
    result = []
    for root in reversed(finish):
        if root in visited:
            continue
        visited.add(root)
        stack, group = [root], []
        while stack:
            n = stack.pop()
            group.append(n)
            for parent in rev[n]:
                if parent not in visited:
                    visited.add(parent)
                    stack.append(parent)
        if len(group) > 1 or root in adj[root]:
            result.append(sorted(group))
    return sorted(result)


def inspect(arm):
    if getattr(arm, 'type', None) != 'ARMATURE' or getattr(arm, 'data', None) is None:
        raise ValueError('Rig integrity requires an armature')
    bones = {b.name: b for b in arm.data.bones}
    pose = {p.name: p for p in getattr(getattr(arm, 'pose', None), 'bones', ())}
    nodes, edges, issues, constraints, drivers = [], [], [], [], []
    counts = Counter()
    def issue(severity, code, bone, detail, component=''):
        issues.append(dict(severity=severity, code=code, bone=bone, message=detail, component=component))
    def edge(owner, target, kind, label='', local=True):
        edges.append(dict(owner=owner, target=target, kind=kind, label=label, local=local))
    def owned(name):
        return bool(name in bones and bones[name].get('saberrig_generated'))
    def component(name):
        return str(bones[name].get('saberrig_component') or '') if owned(name) else ''
    def reference(owner, target, kind, label, managed, code):
        if target:
            edge(owner, target, kind, label)
            if target not in bones:
                issue('ERROR' if managed else 'WARN', code, owner, f'{label}: missing bone {target}', component(owner))
    for name, b in sorted(bones.items()):
        generated = owned(name)
        comp = component(name)
        if generated:
            counts[comp or 'UNCLASSIFIED'] += 1
        source = str(b.get('saberrig_source_bone') or '') if generated else ''
        parent = _name(getattr(b, 'parent', None))
        nodes.append(dict(name=name, generated=generated, component=comp,
                          kind=str(b.get('saberrig_kind') or '') if generated else '',
                          source=source, parent=parent, deform=bool(getattr(b, 'use_deform', False))))
        reference(name, parent, 'PARENT', 'Parent', True, 'RIG_PARENT_MISSING')
        if source:
            edge(name, source, 'SOURCE_METADATA', 'Source metadata')
            if source not in bones:
                issue('WARN', 'RIG_SOURCE_MISSING', name, f'Recorded source does not exist: {source}', comp)
        if generated and name not in pose:
            issue('ERROR', 'RIG_POSE_BONE_MISSING', name, 'Generated bone has no pose channel', comp)
        if not generated and name.startswith(('SR_CTRL_', 'SR_MCH_')):
            issue('WARN', 'RIG_UNOWNED_NAME', name, 'SaberRig-style name has no ownership marker')
    for name, pb in sorted(pose.items()):
        for order, c in enumerate(_items(getattr(pb, 'constraints', None))):
            label, typ = _name(c), str(getattr(c, 'type', '') or '')
            managed = label.startswith('SR_')
            row = dict(owner=name, order=order, name=label, type=typ, managed_name=managed, targets=[])
            constraints.append(row)
            target = getattr(c, 'target', None)
            if managed and typ in TARGET_REQUIRED and target is None:
                issue('ERROR', 'RIG_CONSTRAINT_TARGET_MISSING', name, f'{label}: missing target object', component(name))
            def target_ref(target, subtarget, role):
                subtarget = str(subtarget or '')
                local = _same(target, arm)
                row['targets'].append(dict(role=role, object='SELF' if local else _name(target), bone=subtarget))
                if local:
                    reference(name, subtarget, role, label, managed, 'RIG_CONSTRAINT_BONE_MISSING')
                elif target is not None:
                    edge(name, _name(target) + (':' + subtarget if subtarget else ''), role, label, False)
                elif subtarget and managed:
                    issue('ERROR', 'RIG_CONSTRAINT_TARGET_MISSING', name, f'{label}: missing {role.lower()} object for {subtarget}', component(name))
            if hasattr(c, 'target'):
                target_ref(target, getattr(c, 'subtarget', ''), 'CONSTRAINT')
            if getattr(c, 'pole_target', None) is not None or getattr(c, 'pole_subtarget', ''):
                target_ref(getattr(c, 'pole_target', None), getattr(c, 'pole_subtarget', ''), 'IK_POLE')
            # ARMATURE constraints can contain several targets instead of target.
            for t in _items(getattr(c, 'targets', None)):
                target_ref(getattr(t, 'target', None), getattr(t, 'subtarget', ''), 'MULTI_TARGET')
    ad = getattr(arm, 'animation_data', None)
    seen_drivers = set()
    for fc in _items(getattr(ad, 'drivers', None)):
        path = str(getattr(fc, 'data_path', '') or '')
        raw_index = getattr(fc, 'array_index', None)
        index = int(raw_index) if raw_index is not None else None
        owner, rest = _path_bone(path)
        con = _constraint_name(rest)
        managed = owned(owner) or con.startswith('SR_') or path.startswith('["saberrig_') or owner.startswith(('SR_CTRL_', 'SR_MCH_'))
        if owner and owner not in bones:
            issue('ERROR' if managed else 'WARN', 'RIG_DRIVER_OWNER_MISSING', owner, f'Driver destination does not exist: {path}', component(owner))
        if con and owner in pose and not any(_name(c) == con for c in _items(getattr(pose[owner], 'constraints', None))):
            issue('ERROR' if managed else 'WARN', 'RIG_DRIVER_CONSTRAINT_MISSING', owner, f'Driver constraint destination does not exist: {con}', component(owner))
        key = (path, index)
        if index is not None and key in seen_drivers:
            issue('ERROR' if managed else 'WARN', 'RIG_DRIVER_DUPLICATE', owner, f'Duplicate driver destination: {path}[{index}]', component(owner))
        seen_drivers.add(key)
        drv = getattr(fc, 'driver', None)
        row = dict(path=path, index=index, type=str(getattr(drv, 'type', '')), expression_hash=hashlib.sha256(str(getattr(drv, 'expression', '')).encode('utf-8')).hexdigest(), variables=[])
        drivers.append(row)
        for var in _items(getattr(drv, 'variables', None)):
            vtype = str(getattr(var, 'type', '') or '')
            variable = dict(name=_name(var), type=vtype, targets=[])
            row['variables'].append(variable)
            # Only the slots actually consumed by the variable type count.
            targets = list(_items(getattr(var, 'targets', None)))
            if vtype in ('SINGLE_PROP', 'TRANSFORMS', 'CONTEXT_PROP'):
                targets = targets[:1]
            elif vtype in ('LOC_DIFF', 'ROTATION_DIFF'):
                targets = targets[:2]
            for t in targets:
                target = getattr(t, 'id', None)
                data_path = str(getattr(t, 'data_path', '') or '')
                target_bone, _ = _path_bone(data_path)
                bone_target = str(getattr(t, 'bone_target', '') or '')
                # bone_target is relevant only for transform/difference vars.
                if vtype not in ('TRANSFORMS', 'LOC_DIFF', 'ROTATION_DIFF'):
                    bone_target = ''
                if vtype == 'CONTEXT_PROP':
                    variable['targets'].append(dict(object='CONTEXT', path=data_path, bone=''))
                    continue
                local = _same(target, arm)
                variable['targets'].append(dict(object='SELF' if local else _name(target), path=data_path, bone=bone_target))
                if target is None and managed and vtype in ('SINGLE_PROP', 'TRANSFORMS', 'LOC_DIFF', 'ROTATION_DIFF'):
                    issue('ERROR', 'RIG_DRIVER_ID_MISSING', owner, f'{path}: variable {_name(var)} has no ID', component(owner))
                if local:
                    for n in sorted({target_bone, bone_target} - {''}):
                        reference(owner or '@OBJECT', n, 'DRIVER', path, managed, 'RIG_DRIVER_BONE_MISSING')
                elif target is not None:
                    edge(owner or '@OBJECT', _name(target), 'DRIVER', path, False)
    for group in _cycles(bones, ((e['owner'], e['target']) for e in edges if e['kind'] == 'PARENT')):
        issue('ERROR', 'RIG_PARENT_CYCLE', group[0], 'Parent cycle: ' + ', '.join(group))
    # Mixed reference loops can be legitimate (IK, inactive constraint routes,
    # drivers of properties on the same bone). Report as evidence, never errors.
    loops = _cycles(bones, ((e['owner'], e['target']) for e in edges if e['local'] and e['kind'] != 'SOURCE_METADATA'))
    components = {}
    for comp, flag in CORE:
        marked, count = bool(arm.get(flag)), counts.get(comp, 0)
        status = ('PRESENT' if marked and count else 'MARKED_EMPTY' if marked else 'UNMARKED' if count else 'NOT_BUILT')
        components[comp] = dict(marker=marked, owned_bones=count, status=status)
    for comp, count in sorted(counts.items()):
        if comp not in components:
            components[comp] = dict(marker=None, owned_bones=count, status='OBSERVED')
    deps = Counter()
    for e in edges:
        if not e['local'] or e['kind'] == 'SOURCE_METADATA':
            continue
        a, b = component(e['owner']) or 'NATIVE_OR_OBJECT', component(e['target']) or 'NATIVE_OR_OBJECT'
        if a != b:
            deps[(a, b, e['kind'])] += 1
    def canonical(rows):
        return sorted(rows, key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))
    graph = dict(nodes=nodes, edges=canonical(edges), constraints=canonical(constraints), drivers=canonical(drivers), components=components)
    fingerprint = hashlib.sha256(json.dumps(graph, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
    if arm.get('saberrig_profile_id') == 'UMA_MUSUME_MMD_HYBRID':
        issues.extend(rig_repeat_build.issues(arm, graph))
    issue_counts = Counter(i['severity'] for i in issues)
    summary = dict(schema=SCHEMA, profile=str(arm.get('saberrig_profile_id') or ''),
        fingerprint=fingerprint, bones=len(bones), generated=sum(counts.values()), constraints=len(constraints), drivers=len(drivers), edges=len(edges),
        external_references=sum(not e['local'] for e in edges), reference_loop_groups=len(loops),
        components=components, component_dependencies=[dict(owner=a,target=b,kind=k,count=n) for (a,b,k),n in sorted(deps.items())],
        errors=issue_counts['ERROR'], warnings=issue_counts['WARN'],
        action=bool(getattr(ad,'action',None)), nla_tracks=len(getattr(ad,'nla_tracks',())),
        state='BLOCKED' if issue_counts['ERROR'] else 'REVIEW' if issue_counts['WARN'] else 'NO_BROKEN_REFERENCES')
    return dict(summary=summary, issues=canonical(issues), graph=graph, reference_loops=loops)


def require_safe(report):
    """Fail closed only for concrete dangling links/invalid structural facts."""
    failures = [i for i in report['issues'] if i['severity'] == 'ERROR']
    if failures:
        raise RuntimeError('Rig integrity blocked: ' + '; '.join(f"{i['code']}: {i['bone']} {i['message']}" for i in failures))
