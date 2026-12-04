# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative UMA crown, facial and head-secondary widget placement."""
import math
import re
from mathutils import Vector
from .uma_hand_widget_fit import _basis, _place, _source, _safe
from . import uma_rig_colors as colors

SECONDARY = {'hair_fk': 'UMA_HAIR_FK', 'ear_fk': 'UMA_EAR_FK'}


def collect(arm, hidden_helpers=()):
    """Build rest landmarks once; no evaluated mesh or animation writes."""
    def original(name):
        bone = arm.data.bones.get(name)
        return _source(arm, bone) if bone is not None and bone.get('saberrig_generated') else None
    head = original('SR_CTRL_Head')
    hips = original('SR_CTRL_Hips')
    if head is None or hips is None:
        return None
    up = head.head_local - hips.head_local
    torso = up.length
    if not math.isfinite(torso) or torso < 1e-6:
        return None
    left, right = original('SR_CTRL_UpperArmFK.L'), original('SR_CTRL_UpperArmFK.R')
    shoulder = left.head_local - right.head_local if left is not None and right is not None else None
    measured_lateral = shoulder is not None and .15*torso <= shoulder.length <= 1.4*torso
    lateral = shoulder if measured_lateral else head.matrix_local.to_3x3().col[0].copy()
    axes = _basis(up, lateral)
    if axes is None:
        # Some PMX source axes point across the torso; use the other rest axis,
        # not a screen axis that would change when the viewport rotates.
        axes = _basis(up, head.matrix_local.to_3x3().col[2].copy())
    if axes is None:
        return None
    family = {key: {} for key in SECONDARY.values()}
    for b in arm.data.bones:
        key = b.get('saberrig_component')
        if b.name in hidden_helpers or not b.get('saberrig_generated') or b.get('saberrig_kind') != 'CTRL' or key not in family:
            continue
        native = _source(arm, b)
        if native is not None:
            rows = family[key]
            rows[native.name] = native if native.name not in rows else None
    children = {}
    for key, sources in family.items():
        by_parent = {}
        for native in sources.values():
            if native is not None and native.parent:
                by_parent.setdefault(native.parent.name, []).append(native)
        children[key] = by_parent
    return dict(head=head, torso=torso, axes=axes, lateral_known=measured_lateral,
                family=family, children=children)


def _upper_bound(context, evidence):
    head = context['head']
    torso = context['torso']
    up = context['axes'].col[1]
    if getattr(evidence, 'status', '') != 'READY':
        return None
    # Only anatomy weighted to the actual head source; ear tips, hair and
    # accessory weights are not reference points for the crown height.
    pts = []
    for p in evidence.points.get(head.name, ()):
        d = Vector(p)-head.head_local
        y = d.dot(up)
        if _safe(d) and -.14*torso <= y <= .52*torso and (d - up*y).length <= .31*torso:
            pts.append(y)
    if len(pts) < 12:
        return None
    pts.sort()
    return pts[int((len(pts)-1)*.92)]


def _crown(bone, context, mesh_top):
    torso, axes = context['torso'], context['axes']
    head = context['head']
    if (bone.head_local-head.head_local).length > .22*torso:
        return None
    # Lowest edge of the crown mesh is at local y=.38.
    radius = min(.23*torso, max(.145*torso, .80*head.length))
    clearance = max(.235*torso, min(mesh_top or 0., .48*torso)+.025*torso)
    origin = head.head_local + axes.col[1]*(clearance-.38*radius)
    return _place(bone, origin, axes, (radius, radius, radius))


def _lower_hair_anchor(source, context, evidence, is_root):
    """Lift low roots without stacking or moving genuine long-hair ends."""
    torso, up = context['torso'], context['axes'].col[1]
    origin = source.head_local.copy()
    relative_height = (origin-context['head'].head_local).dot(up)/torso
    if relative_height >= -.72:
        return origin
    # Prefer robust same-bone mesh evidence, not the skirt, tail, or other
    # nearby strands. Limit how far the handle can move across the silhouette.
    supported = []
    if getattr(evidence, 'status', '') == 'READY':
        for point in evidence.points.get(source.name, ()):
            d = Vector(point)-origin
            h = d.dot(up)
            lateral = d - h*up
            if _safe(d) and -.14*torso <= h <= .48*torso and lateral.length <= .15*torso:
                supported.append((h, lateral))
    if len(supported) >= 8:
        supported.sort(key=lambda pair: pair[0])
        h, side = supported[len(supported)//2]
        if h >= .07*torso:
            return origin + up*min(h,.42*torso) + side*.45
    if not is_root:
        return origin
    # Independent strand roots can be authored down by the waist. Raise each
    # handle in place, keeping its left/right and front/back position and a
    # portion of its original height separation from neighbouring controls.
    lift = min(.40, max(0., (-.72-relative_height)*.80))*torso
    return origin + up*lift


def _secondary(bone, source, role, context, evidence):
    torso = context['torso']
    component = SECONDARY[role]
    known = context['family'][component]
    if known.get(source.name) != source:
        return None
    nxt = context['children'][component].get(source.name, ())
    previous = source.parent
    if len(nxt) == 1:
        direction = nxt[0].head_local-source.head_local
    elif previous is not None and known.get(previous.name) == previous:
        direction = (source.head_local-previous.head_local)*.72
        tail = source.tail_local-source.head_local
        if (.18*direction.length <= tail.length <= 1.35*direction.length
                and direction.length>1e-7 and tail.normalized().dot(direction.normalized())>.65):
            direction = tail
    else:
        direction = source.tail_local-source.head_local
    source_len = direction.length
    if not _safe(direction) or not math.isfinite(source_len) or source_len < .006*torso:
        return None
    if (bone.head_local-source.head_local).length > .10*torso:
        return None
    axes = _basis(direction, source.matrix_local.to_3x3().col[0].copy())
    if axes is None:
        axes = _basis(direction, context['axes'].col[0].copy())
    # Long native display tails no longer create long controls across the face.
    # Place a short handle near each joint, instead of tracing the entire strand.
    factor = .68 if role == 'hair_fk' else .74
    limit = (.115 if role == 'hair_fk' else .15)*torso
    visual = max(.010*torso, min(limit, factor*source_len))
    radial = min(.11*torso, .58*visual)
    origin = source.head_local
    if role == 'hair_fk' and axes is not None:
        is_root = previous is None or known.get(previous.name) != previous
        anchor = _lower_hair_anchor(source, context, evidence, is_root)
        if (anchor-source.head_local).length > .012*torso:
            # Put the centre, not the start, of the hair rail at the new
            # anchor; keep motion driven by this very same pose bone.
            origin = anchor - axes.col[1]*(.49*visual)
    return _place(bone, origin, axes, (radial, visual, radial))


def _face(pb, source, context):
    torso, axes = context['torso'], context['axes']
    offset=source.head_local-context['head'].head_local
    if offset.length > .40*torso or (pb.bone.head_local-source.head_local).length > .12*torso:
        return None
    tags=set(re.split(r'[^a-z0-9]+', (pb.name+' '+str(pb.bone.get('saberrig_semantic_role',''))).lower()))
    s = .031*torso if tags & {'jaw','mouth','lip'} else .022*torso
    # A tiny offset toward the temple for each independently mapped eye/brow.
    # With no verified bilateral axis, use the actual pivot instead.
    center=source.head_local.copy()
    side=offset.dot(axes.col[0])
    if context['lateral_known'] and abs(side) > .018*torso and tags & {'eye','eyes','brow','eyelid'}:
        center += axes.col[0]*math.copysign(.028*torso,side)
    return _place(pb.bone, center, axes, (s,s,s))


def evidence_top(context, evidence):
    return _upper_bound(context, evidence) if context is not None else None


def plan(arm, pb, widget, context, mesh_top, evidence=None):
    if context is None:
        return None
    b = pb.bone
    if not b.get('saberrig_generated') or b.get('saberrig_kind') != 'CTRL':
        return None
    source = _source(arm, b)
    if source is None:
        return None
    try:
        if widget == 'head' and pb.name == 'SR_CTRL_Head' and source == context['head']:
            return _crown(b,context,mesh_top)
        if widget in SECONDARY and b.get('saberrig_component') == SECONDARY[widget]:
            return _secondary(b,source,widget,context,evidence)
        if widget == 'generic' and colors.category(pb) == 'FACE':
            return _face(pb,source,context)
    except (AttributeError, IndexError, TypeError, ValueError, ZeroDivisionError, RuntimeError):
        return None
    return None
