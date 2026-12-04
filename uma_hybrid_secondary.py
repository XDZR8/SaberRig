# SPDX-License-Identifier: GPL-2.0-or-later
"""UMA additive secondary-motion integration. Only owned, validated FK pairs.

The spring target is source animation + animator FK, excluding its own previous
spring result. Mechanism bones carry only a local rotational delta in HYBRID.
"""
from . import uma_animator_view as view, uma_hair_fk, uma_ear_fk, uma_tail_fk

FAMILIES = {'HAIR': uma_hair_fk, 'EAR': uma_ear_fk, 'TAIL': uma_tail_fk}


def active(arm, family):
    h = FAMILIES.get(family)
    return bool(h and view.applies(arm) and arm.get(h.BUILT) and arm.get(h.MODE) == 'HYBRID')


def pair(arm, source, wiggle, family):
    """Return (source, ctrl, FK constraint) only for an unambiguous owned pair."""
    h = FAMILIES.get(family)
    if not h or not view.applies(arm) or source is None or not h._valid_wiggle(arm, source.name, wiggle):
        return None
    fk = source.constraints.get(h.CONSTRAINT)
    if fk is None:
        return None
    ctrl = arm.pose.bones.get(getattr(fk, 'subtarget', ''))
    if (ctrl is None or not h.is_owned(ctrl.bone) or ctrl.bone.get('saberrig_source_bone') != source.name
            or fk.type != 'COPY_ROTATION' or fk.target != arm or fk.mute
            or fk.owner_space != 'LOCAL' or fk.target_space != 'LOCAL' or fk.mix_mode != 'AFTER'
            or ctrl.bone.use_deform or ctrl.bone.parent != source.bone.parent
            or len(ctrl.constraints) or len(source.constraints) != 2 or wiggle.mute
            or wiggle.owner_space != 'LOCAL' or wiggle.target_space != 'LOCAL'):
        return None
    return source, ctrl, fk


def preflight(arm, family):
    h = FAMILIES[family]
    for source, ctrl, fk in h.installed(arm):
        others = [c for c in source.constraints if c.name != fk.name]
        if others and (len(others) != 1 or pair(arm, source, others[0], family) is None):
            raise RuntimeError(f'Hybrid requires an unmodified FK/Wiggle pair: {source.name}')


def configure(arm, source, wiggle, family):
    """Synchronize constraint semantics; return False for unsafe hybrid links.

    Unpaired secondary bones keep their legacy solver. If an FK link exists but
    is invalid, disable that spring rather than replace the manual rotation.
    """
    h = FAMILIES.get(family)
    if not h or not view.applies(arm):
        return True
    if not h._valid_wiggle(arm, source.name, wiggle):
        return False
    if not active(arm, family):
        wiggle.mix_mode = 'REPLACE'
        return True
    fk = source.constraints.get(h.CONSTRAINT)
    if fk is None:
        wiggle.mix_mode = 'REPLACE'
        return True
    if pair(arm, source, wiggle, family) is None:
        return False
    names = [c.name for c in source.constraints]
    wi, fi = names.index(wiggle.name), names.index(fk.name)
    if wi < fi:
        source.constraints.move(wi, fi)
    wiggle.mix_mode = 'AFTER'
    return True


def has_fk_source(arm, mch, family):
    if not active(arm, family):
        return False
    source = arm.pose.bones.get(mch.bone.get('saberrig_wiggle_source', ''))
    return source is not None and (
        source.constraints.get(FAMILIES[family].CONSTRAINT) is not None
        or any(getattr(c, 'subtarget', '') == mch.name and getattr(c, 'mix_mode', '') == 'AFTER'
               for c in source.constraints))


def suppress_invalid(arm, mch, family):
    """Disable only the owned dynamic link; keep the animator constraint intact."""
    source = arm.pose.bones.get(mch.bone.get('saberrig_wiggle_source', ''))
    h = FAMILIES.get(family)
    if source is not None and h is not None:
        for c in source.constraints:
            if getattr(c, 'subtarget', '') == mch.name and h._valid_wiggle(arm, source.name, c):
                c.influence = 0.0


def runtime_pair(arm, mch, family):
    """Find the owned source/CTRL pair without reading the source evaluated rotation."""
    if not active(arm, family):
        return None
    source = arm.pose.bones.get(mch.bone.get('saberrig_wiggle_source', ''))
    if source is None:
        return None
    for wiggle in source.constraints:
        if getattr(wiggle, 'subtarget', '') != mch.name or getattr(wiggle, 'mix_mode', '') != 'AFTER':
            continue
        if not wiggle.influence:
            continue
        result = pair(arm, source, wiggle, family)
        if result is not None:
            names = [c.name for c in source.constraints]
            if names.index(result[2].name) < names.index(wiggle.name):
                return result
    return None


def base_basis(source, ctrl, fk):
    """Matrix basis before spring, with local additive FK (translation/scale retained)."""
    from mathutils import Matrix, Quaternion
    loc, rot, scale = source.matrix_basis.decompose()
    manual = ctrl.matrix_basis.to_quaternion()
    weight = max(0.0, min(1.0, float(fk.influence)))
    if weight != 1.0:
        manual = Quaternion().slerp(manual, weight)
    return Matrix.LocRotScale(loc, rot @ manual, scale)


def pose_from_basis(source, basis, parent_poses):
    b = source.bone
    parent = source.parent
    if parent is None:
        return b.convert_local_to_pose(basis, b.matrix_local)
    # Use newly solved parent in the current iteration, otherwise the evaluated
    # parent (e.g. head/pelvis or a non-hybrid segment). Never use source.matrix.
    parent_pose = parent_poses.get(parent.name)
    if parent_pose is None:
        parent_pose = parent.matrix
    return b.convert_local_to_pose(basis, b.matrix_local,
                                   parent_matrix=parent_pose, parent_matrix_local=parent.bone.matrix_local)


def local_delta(base, world_delta):
    q = base.to_quaternion()
    return q.inverted() @ world_delta @ q


def with_delta(basis, delta):
    from mathutils import Matrix
    loc, rot, scale = basis.decompose()
    return Matrix.LocRotScale(loc, rot @ delta, scale)
