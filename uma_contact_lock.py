# SPDX-License-Identifier: GPL-2.0-or-later
"""Native, current-frame IK contact anchors for UMA. No handlers or key writes.
The anchor is independent of the rig (or parented to a simple external object).
Lock/release verify evaluated controller and source matrices. No solver edits.
"""
import math
from . import uma_precision_match as precision

NAME = 'SR_CONTACT_LOCK'
MARK = 'saberrig_contact_anchor'
OWNER = 'saberrig_contact_owner'
CONTROL = 'saberrig_contact_control'


def candidates(pb):
    return [c for c in getattr(pb, 'constraints', ())
            if str(c.name).startswith(NAME) or
            (getattr(c, 'target', None) is not None and c.target.get(MARK, False))]


def active(arm):
    return [pb.name for pb in getattr(getattr(arm, 'pose', None), 'bones', ()) if candidates(pb)]


def require_released(arm):
    if active(arm):
        raise RuntimeError('Release SaberRig contact locks before rebuilding or removing the rig')


def target_guard(arm, target, visible):
    """Only simple object transforms; reject potential rig feedback paths.
    No evaluation of arbitrary target constraints, geometry nodes or drivers.
    """
    seen = []
    obj = target
    while obj is not None:
        if obj == arm or any(obj == p for p in seen) or obj.get(MARK, False):
            raise RuntimeError('Contact target depends on the rig or another contact anchor')
        seen.append(obj)
        if len(seen) > 64 or obj.type not in ('EMPTY', 'MESH') or not visible(obj):
            raise RuntimeError('Contact target must be an Empty or Mesh in the active View Layer')
        if (len(getattr(obj, 'constraints', ())) or len(getattr(obj, 'modifiers', ())) or
                getattr(obj, 'rigid_body', None) is not None or
                getattr(obj, 'instance_type', 'NONE') != 'NONE' or
                getattr(obj, 'parent_type', 'OBJECT') != 'OBJECT' or
                len(getattr(getattr(obj, 'animation_data', None), 'drivers', ())) or
                len(getattr(getattr(getattr(obj, 'data', None), 'animation_data', None), 'drivers', ()))):
            raise RuntimeError('Contact target hierarchy has unsupported dependencies; use a simple Empty')
        obj = obj.parent
    if target is None:
        raise RuntimeError('Choose an external contact target')


def _matrix_close(a, b, length):
    """Compare all affine entries (including shear), in armature coordinates."""
    if not math.isfinite(length) or length <= 1e-8:
        raise RuntimeError('Invalid contact reference length')
    for i, (ra, rb) in enumerate(zip(a, b)):
        for j, (x, y) in enumerate(zip(ra, rb)):
            if not (math.isfinite(x) and math.isfinite(y)):
                return False
            tolerance = max(1e-7, length * 1e-4) if j == 3 and i < 3 else 2e-5
            if not math.isclose(x, y, rel_tol=0. if j == 3 else 1e-5, abs_tol=tolerance):
                return False
    return True


def _snapshot(pb, sources):
    return pb.matrix.copy(), {p.name: p.matrix.copy() for p in sources}


def _verify(pb, sources, reference, length):
    if not _matrix_close(pb.matrix, reference[0], length):
        raise RuntimeError('Contact controller transform changed')
    for p in sources:
        if not _matrix_close(p.matrix, reference[1][p.name], length):
            raise RuntimeError('Contact source pose changed: ' + p.name)


def _owned(arm, pb, c):
    target = getattr(c, 'target', None)
    return (c.name == NAME and c.type == 'COPY_TRANSFORMS' and target is not None and
            target.type == 'EMPTY' and target.get(MARK, False) and target.get(OWNER) == arm.name and
            target.get(CONTROL) == pb.name and not c.subtarget and c.owner_space == 'WORLD' and
            c.target_space == 'WORLD' and c.mix_mode == 'REPLACE' and
            not c.mute and abs(float(c.influence) - 1.) <= 1e-6)


def _constraint(pb, anchor):
    c = pb.constraints.new('COPY_TRANSFORMS')
    try:
        c.name = NAME
        if c.name != NAME:
            raise RuntimeError('Contact constraint name collision')
        c.target = anchor
        c.owner_space = c.target_space = 'WORLD'
        c.mix_mode = 'REPLACE'
        c.influence = 1.
        return c
    except Exception:
        pb.constraints.remove(c)
        raise


def _cleanup(anchor, delete):
    # Never unlink an anchor that has acquired another consumer or child.
    try:
        if (not anchor.children and len(anchor.users_collection) == 1 and anchor.users <= 1
                and not anchor.animation_data and not len(anchor.constraints)):
            delete(anchor)
            return True
    except Exception:
        pass
    return False


def lock(arm, pb, sources, length, *, create, delete, update):
    if len(pb.constraints):
        raise RuntimeError('Contact needs an unmodified IK control; release existing contact first')
    update()
    reference = _snapshot(pb, sources)
    _verify(pb, sources, reference, length)
    # Reject singular/nonfinite armature matrices before creating an object.
    world = arm.matrix_world @ reference[0]
    world.inverted()
    if not all(math.isfinite(x) for row in world for x in row):
        raise RuntimeError('Invalid world contact matrix')
    anchor = None; c = None
    try:
        anchor = create(world)
        anchor[MARK] = True; anchor[OWNER] = arm.name; anchor[CONTROL] = pb.name
        update()
        if not _matrix_close(arm.matrix_world.inverted() @ anchor.matrix_world, reference[0], length):
            raise RuntimeError('Anchor cannot represent the contact transform')
        c = _constraint(pb, anchor)
        update()
        if not _owned(arm, pb, c) or not c.is_valid:
            raise RuntimeError('Contact constraint is not valid')
        _verify(pb, sources, reference, length)
        return 'LOCKED'
    except Exception as exc:
        try:
            if c is not None:
                pb.constraints.remove(c)
            if len(pb.constraints):
                raise RuntimeError('Unexpected constraints remain after failed lock')
            if anchor is not None and not _cleanup(anchor, delete):
                raise RuntimeError('Temporary anchor could not be removed safely')
            update()
            _verify(pb, sources, reference, length)
        except Exception as rollback:
            raise RuntimeError(f'{exc}; contact rollback UNVERIFIED: {rollback}') from exc
        raise RuntimeError(f'{exc}; previous pose restored') from exc


def release(arm, pb, sources, length, *, delete, update):
    rows = candidates(pb)
    if len(rows) != 1 or len(pb.constraints) != 1 or not _owned(arm, pb, rows[0]):
        raise RuntimeError('Contact ownership or constraint modified; inspect before release')
    c = rows[0]; anchor = c.target
    update()
    if not _owned(arm, pb, c) or not c.is_valid:
        raise RuntimeError('Contact target or influence is invalid; inspect before release')
    reference = _snapshot(pb, sources)
    _verify(pb, sources, reference, length)
    journal = precision.Journal(arm, [pb], [], [])
    removed = False
    try:
        c.mute = True
        update()
        pb.matrix = reference[0].copy()
        update()
        _verify(pb, sources, reference, length)
        pb.constraints.remove(c); removed = True
        update()
        _verify(pb, sources, reference, length)
    except Exception as exc:
        try:
            if removed:
                c = _constraint(pb, anchor)
            c.mute = False
            journal.restore(update)
            _verify(pb, sources, reference, length)
        except Exception as rollback:
            raise RuntimeError(f'{exc}; contact rollback UNVERIFIED: {rollback}') from exc
        raise RuntimeError(f'{exc}; previous contact restored') from exc
    return 'RELEASED' if _cleanup(anchor, delete) else 'RELEASED; anchor retained (other users or cleanup failed)'
