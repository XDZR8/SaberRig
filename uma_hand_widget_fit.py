# SPDX-License-Identifier: GPL-2.0-or-later
"""Display-only rest-space landmarks for UMA hands and phalanges."""
import math
from mathutils import Matrix, Vector

COMPONENT = 'FINGER_CONTROLS'
DIGITS = ('thumb', 'index', 'middle', 'ring', 'pinky')


def _tag(b):
    tokens = str(b.get('saberrig_semantic_role', '')).split('.')
    if (len(tokens) != 4 or tokens[0] not in ('finger_fk', 'finger') or
            tokens[2] not in ('L', 'R') or tokens[3] not in ('1', '2', '3')):
        return None
    digit = 'pinky' if tokens[1] == 'little' else tokens[1]
    return (tokens[2], digit, int(tokens[3])) if digit in DIGITS else None


def collect(arm):
    """Deduplicate FK and MCH mappings; a conflicting source stays unresolved."""
    rows = {}
    for b in arm.data.bones:
        if not b.get('saberrig_generated') or b.get('saberrig_component') != COMPONENT:
            continue
        key = _tag(b)
        src = _source(arm, b)
        if key and src is not None:
            if key not in rows:
                rows[key] = src
            elif rows[key] != src:
                rows[key] = None
    return rows


def _source(arm, b):
    src = arm.data.bones.get(str(b.get('saberrig_source_bone', '')))
    return src if src is not None and not src.get('saberrig_generated') else None


def _safe(v):
    return all(math.isfinite(x) for x in v)


def _basis(y, x_reference):
    y = y.normalized()
    x = x_reference - y * x_reference.dot(y)
    if x.length < 1e-6:
        return None
    x.normalize()
    z = x.cross(y).normalized()
    return Matrix((x, y, z)).transposed()


def _place(bone, origin, axes, scale):
    if axes is None or min(scale) <= 1e-9 or not _safe(origin) or not _safe(scale):
        return None
    rest = bone.matrix_local
    offset = rest.inverted() @ origin
    rotation = (rest.to_3x3().normalized().inverted() @ axes).to_euler('XYZ')
    if not _safe(offset) or not _safe(rotation):
        return None
    return dict(scale=list(scale), translation=list(offset), rotation=list(rotation), bone_size=False)


def _phalange(bone, native, key, rows):
    side, digit, segment = key
    head = native.head_local.copy()
    previous = rows.get((side, digit, segment-1))
    next_key = (side, digit, segment+1)
    nxt = rows.get(next_key)
    if nxt is not None:
        if nxt.parent != native:
            return None
        delta = nxt.head_local - head
        if previous is not None:
            reference = (head-previous.head_local).length
            if reference > 1e-7 and not .18*reference <= delta.length <= 1.65*reference:
                return None
    elif next_key in rows:  # an ambiguous mapping is not a terminal joint
        return None
    elif previous is not None and native.parent == previous:
        direction = head - previous.head_local
        if direction.length <= 1e-7:
            return None
        # A terminal PMX tail may be a display offset. Trust a short tail
        # only when it agrees with the chain; otherwise extrapolate modestly.
        tail = native.tail_local - head
        if (.20 * direction.length <= tail.length <= .80 * direction.length
                and tail.normalized().dot(direction.normalized()) >= .65):
            delta = tail
        else:
            delta = direction * .58
    else:
        return None
    size = delta.length
    if not _safe(delta) or size <= 1e-7 or (head-bone.head_local).length > .70*size:
        return None
    axes = _basis(delta, native.matrix_local.to_3x3().col[0].copy())
    # The rail's Y range is .04 to .88. Place it within the measured
    # phalanx with visible gaps before and after each knuckle.
    axial = size * .72 / (.88 - .04)
    origin = head + delta.normalized() * (size * .14 - .04 * axial)
    radial = size * (.54 if digit == 'thumb' else .43)
    return _place(bone, origin, axes, (radial, axial, radial))


def _palm(bone, native, side, role, rows):
    roots = [rows.get((side, digit, 1)) for digit in DIGITS[1:]]
    if roots[0] is None or roots[-1] is None or sum(b is not None for b in roots) < 3:
        return None
    wrist = native.head_local.copy()
    points = [b.head_local for b in roots if b is not None]
    center = sum(points, Vector((0., 0., 0.))) / len(points)
    forward = center - wrist
    size = forward.length
    if size <= 1e-7 or not _safe(forward) or (wrist-bone.head_local).length > 2.7*size:
        return None
    axes = _basis(forward, roots[0].head_local-roots[-1].head_local)
    if axes is None:
        return None
    width = abs((roots[0].head_local-roots[-1].head_local).dot(axes.col[0]))
    if not .25*size <= width <= 1.55*size or any((p-wrist).dot(axes.col[1]) < .4*size for p in points):
        return None
    if role == 'hand_ik':
        # Palm outline: wrist to just before the knuckles, never along fingers.
        axial = size*.84 / 1.05
        origin = wrist + axes.col[1]*(.08*size + .12*axial)
        return _place(bone, origin, axes, (width*.96/1.04, axial, width*.38))
    if role == 'hand_fk':
        # A shorter rail across the proximal palm distinguishes FK from IK.
        return _place(bone, wrist + axes.col[1]*.08*size, axes,
                      (width*.82, size*.54, width*.50))
    # Finger master is a separate handle beside the little-finger side of
    # the palm. Its existing fist/curl properties are left on the same bone.
    tab = wrist + axes.col[1]*.34*size - axes.col[0]*.78*width
    return _place(bone, tab, axes, (width*.32, size*.33, width*.32))


def plan(arm, pb, widget, rows):
    b = pb.bone
    if not b.get('saberrig_generated') or b.get('saberrig_kind') != 'CTRL':
        return None
    native = _source(arm, b)
    if native is None:
        return None
    try:
        if widget == 'finger_fk':
            key = _tag(b)
            if (not key or b.get('saberrig_component') != COMPONENT or rows.get(key) != native):
                return None
            return _phalange(b, native, key, rows)
        side = pb.name.rsplit('.', 1)[-1]
        if side not in ('L', 'R'):
            return None
        expected = {
            'hand_ik': ('ARMS_IK', f'SR_CTRL_HandIK.{side}', 'hand_ik'),
            'fk': ('ARMS_FK', f'SR_CTRL_HandFK.{side}', 'hand_fk'),
            'fingers': (COMPONENT, f'SR_CTRL_Fingers.{side}', 'fingers'),
        }.get(widget)
        if expected and b.get('saberrig_component') == expected[0] and pb.name == expected[1]:
            return _palm(b, native, side, expected[2], rows)
    except (AttributeError, IndexError, TypeError, ValueError, ZeroDivisionError, RuntimeError):
        return None
    return None
