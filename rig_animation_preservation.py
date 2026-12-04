# SPDX-License-Identifier: GPL-2.0-or-later
"""R5 conservative read-only animation inventory and reuse-only upgrade policy.

No timeline stepping, driver evaluation, keyframe writes or animation retargeting.
The current pose and sampled Action/NLA curve values complement the structural
fingerprint; they are not a full scene animation equivalence proof.
"""
import hashlib
import json
from . import rig_integrity


def _items(coll):
    return coll.values() if isinstance(coll, dict) else (coll if coll is not None else ())


def has_animation(arm):
    return any(ad is not None and (getattr(ad, 'action', None) is not None or
               bool(getattr(ad, 'use_tweak_mode', False)) or len(getattr(ad, 'nla_tracks', ())))
               for ad in (getattr(arm, 'animation_data', None), getattr(arm.data, 'animation_data', None)))


def _identity(obj):
    if obj is None:
        return None
    # Library name, not filepath (Save As Copy may remap relative paths).
    return [str(getattr(obj, 'name_full', getattr(obj, 'name', ''))),
            str(getattr(getattr(obj, 'library', None), 'name', ''))]


def _value(v):
    if v is None or isinstance(v, (str, bool, int, float)):
        return v
    if hasattr(v, 'name_full'):
        return _identity(v)
    if isinstance(v, set):
        return sorted(v)
    if hasattr(v, 'keys'):
        return {str(k): _value(v[k]) for k in sorted(v.keys())}
    try:
        return [_value(x) for x in v]
    except TypeError as exc:
        raise RuntimeError('R5 cannot serialize an animation property: ' + type(v).__name__) from exc


def _fields(obj, names):
    return {n: _value(getattr(obj, n)) for n in names.split() if hasattr(obj, n)}


def _rna_scalars(obj, *, exclude=()):
    """All readable primitive RNA fields, including subtype-specific modifier settings."""
    result = {}
    for p in getattr(getattr(obj, 'bl_rna', None), 'properties', ()):
        name = p.identifier
        if name in exclude or p.type not in ('BOOLEAN', 'INT', 'FLOAT', 'STRING', 'ENUM'):
            continue
        v = getattr(obj, name)
        result[name] = sorted(v) if isinstance(v, set) else _value(v)
    return result


def _modifier(m):
    out = _fields(m, 'type name mute active influence use_influence use_restricted_range frame_start frame_end blend_in blend_out mode poly_order coefficients amplitude phase_multiplier phase_offset value_offset scale strength phase depth offset use_additive min max use_min use_max')
    out.update(_rna_scalars(m))
    if hasattr(m, 'control_points'):
        out['control_points'] = [_fields(p, 'frame min max') for p in m.control_points]
    return out


def _point(p):
    return _fields(p, 'co handle_left handle_right interpolation easing amplitude back period handle_left_type handle_right_type type select_control_point select_left_handle select_right_handle')


def _curve(fc, *, sample=True):
    out = _fields(fc, 'data_path array_index extrapolation mute lock hide select color_mode color auto_smoothing')
    group = getattr(fc, 'group', None)
    out['group'] = None if group is None else _fields(group, 'name mute lock select color_set')
    points = list(getattr(fc, 'keyframe_points', ()))
    sampled = list(getattr(fc, 'sampled_points', ()))
    out['keys'] = [_point(p) for p in points]
    out['samples'] = [_fields(p, 'co select') for p in sampled]
    out['modifiers'] = [_modifier(m) for m in getattr(fc, 'modifiers', ())]
    # Sample actual F-Curves (not drivers) at a bounded number of fractional
    # frames without changing scene.frame_current or evaluating the scene.
    if sample and callable(getattr(fc, 'evaluate', None)) and (points or sampled):
        frames = sorted(float(p.co[0]) for p in (points or sampled))
        first, last = frames[0], frames[-1]
        locations = sorted({first, last, frames[len(frames)//2],
                            first+(last-first)*.25, first+(last-first)*.5, first+(last-first)*.75})
        out['curve_values'] = [[f, float(fc.evaluate(f))] for f in locations]
    return out


def _driver(fc):
    out = _curve(fc, sample=False)
    d = fc.driver
    out['driver'] = _fields(d, 'type expression use_self')
    out['variables'] = []
    for v in d.variables:
        row = _fields(v, 'name type')
        row['targets'] = []
        for t in v.targets:
            target = _fields(t, 'id_type data_path bone_target transform_type transform_space rotation_mode context_property use_fallback_value fallback_value')
            target['id'] = _identity(getattr(t, 'id', None))
            row['targets'].append(target)
        out['variables'].append(row)
    return out


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(',', ':')).encode()).hexdigest()


class Inventory:
    def __init__(self):
        self.actions = {}
        self.curves = 0
        self.keys = 0
        self.samples = 0

    def curve(self, fc):
        row = _curve(fc)
        self.curves += 1
        self.keys += len(row['keys'])
        self.samples += len(row.get('curve_values', ()))
        # Keep a canonical digest per curve instead of retaining every key
        # from every Action in memory. All previously inspected fields remain
        # part of the digest; only one complete curve row is live at a time.
        return {'sha256': _digest(row)}

    def action(self, a):
        if a is None:
            return None
        key = tuple(_identity(a))
        if key in self.actions:
            return self.actions[key]
        out = _fields(a, 'name use_fake_user use_frame_range frame_start frame_end use_cyclic')
        out['pose_markers'] = [_fields(m, 'name frame') for m in getattr(a, 'pose_markers', ())]
        out['slots'] = [_fields(s, 'handle identifier target_id_type name_display') for s in getattr(a, 'slots', ())]
        out['layers'] = []
        for layer in getattr(a, 'layers', ()):
            lr = _fields(layer, 'name influence mix_mode')
            lr['strips'] = []
            for strip in layer.strips:
                sr = _fields(strip, 'type frame_start frame_end frame_offset')
                if not hasattr(strip, 'channelbags'):
                    raise RuntimeError('R5 cannot inspect this Action strip type')
                sr['bags'] = []
                for bag in strip.channelbags:
                    sr['bags'].append({'slot_handle': int(bag.slot_handle),
                                       'curves': [self.curve(fc) for fc in bag.fcurves]})
                lr['strips'].append(sr)
            out['layers'].append(lr)
        if not out['layers']:
            out['legacy_curves'] = [self.curve(fc) for fc in getattr(a, 'fcurves', ())]
        result = [list(key), _digest(out)]
        self.actions[key] = result
        return result

    def strip(self, s, depth=0):
        if depth > 64:
            raise RuntimeError('R5 NLA nesting exceeds safety limit')
        row = _fields(s, 'name type action_slot_handle frame_start frame_end action_frame_start action_frame_end blend_type extrapolation influence blend_in blend_out scale repeat strip_time use_animated_influence use_animated_time use_animated_time_cyclic use_auto_blend use_reverse use_sync_length mute active select')
        row['action'] = self.action(getattr(s, 'action', None))
        row['modifiers'] = [_modifier(m) for m in getattr(s, 'modifiers', ())]
        row['curves'] = [self.curve(fc) for fc in getattr(s, 'fcurves', ())]
        row['children'] = [self.strip(c, depth+1) for c in getattr(s, 'strips', ())]
        return row

    def animdata(self, owner):
        ad = getattr(owner, 'animation_data', None)
        if ad is None:
            return None
        row = _fields(ad, 'action_slot_handle action_blend_type action_extrapolation action_influence use_nla use_tweak_mode')
        row['action'] = self.action(getattr(ad, 'action', None))
        row['tracks'] = []
        for t in getattr(ad, 'nla_tracks', ()):
            tr = _fields(t, 'name mute is_solo lock select')
            tr['strips'] = [self.strip(s) for s in t.strips]
            row['tracks'].append(tr)
        row['drivers'] = [_driver(fc) for fc in getattr(ad, 'drivers', ())]
        return row


def _matrix(m):
    return None if m is None else [[round(float(v), 6) for v in row] for row in m]


def _props(owner, exclude=()):
    return {str(k): _value(owner[k]) for k in sorted(owner.keys()) if k not in exclude} if hasattr(owner, 'keys') else {}


def _constraint(c):
    row = _fields(c, 'name type subtarget pole_subtarget influence mute owner_space target_space mix_mode chain_count pole_angle use_stretch')
    row.update(_rna_scalars(c, exclude=('is_valid', 'error_location', 'error_rotation')))
    row['target'] = _identity(getattr(c, 'target', None))
    row['pole_target'] = _identity(getattr(c, 'pole_target', None))
    row['targets'] = [dict(_fields(t, 'subtarget weight'), target=_identity(getattr(t, 'target', None)))
                      for t in getattr(c, 'targets', ())]
    return row


def snapshot(arm, *, structural_fingerprint=None):
    """Use a fresh caller-provided inventory fingerprint only in a read-only pass."""
    inventory = Inventory()
    animations = [inventory.animdata(arm), inventory.animdata(arm.data)]
    pose = []
    for p in sorted(arm.pose.bones, key=lambda x:x.name):
        pose.append([p.name, _matrix(getattr(p, 'matrix_basis', None)),
                     _matrix(getattr(p, 'matrix', None)), _fields(p, 'rotation_mode hide custom_shape_scale_xyz custom_shape_translation custom_shape_rotation_euler custom_shape_wire_width use_custom_shape_bone_size'),
                     _identity(getattr(p, 'custom_shape', None)), _identity(getattr(p, 'custom_shape_transform', None)), _props(p), [_constraint(c) for c in _items(p.constraints)]])
    rest = [[b.name, _matrix(getattr(b, 'matrix_local', None)), _props(b)] for b in sorted(arm.data.bones,key=lambda x:x.name)]
    # The only intended R5 mutation is the existing Build report. Do not ignore
    # arbitrary custom properties: animated IK/FK and space properties live here.
    object_pose = [_matrix(getattr(arm, 'matrix_world', None)), _matrix(getattr(arm, 'matrix_basis', None)),
                   _props(arm, ('saberrig_uma_a8_build_report',)), _props(arm.data),
                   [_constraint(c) for c in _items(getattr(arm, 'constraints', ()))]]
    return {'fingerprint_schema': 2, 'structure': (rig_integrity.inspect(arm)['summary']['fingerprint']
                          if structural_fingerprint is None else structural_fingerprint),
            'animation': _digest(animations), 'pose': _digest([pose, rest, object_pose]),
            'actions': len(inventory.actions), 'curves': inventory.curves,
            'keyframes': inventory.keys, 'curve_samples': inventory.samples}


def require_equal(before, after):
    changes = [k for k in ('structure', 'animation', 'pose') if before[k] != after[k]]
    if before.get('fingerprint_schema') != after.get('fingerprint_schema'):
        changes.append('schema')
    if changes:
        raise RuntimeError('R5 animation preservation mismatch: ' + ', '.join(changes))


def require_reuse(arm, core, *, foundation, recovery, repair, legacy, missing_optional):
    for owner in (arm, arm.data):
        if getattr(getattr(owner, 'animation_data', None), 'use_tweak_mode', False):
            raise RuntimeError('R5 protected Build: exit NLA Tweak Mode first')
    missing = [title for title, flag, _ in core if not arm.get(flag)]
    if arm.get('saberrig_fingers_mode') != 'HYBRID_FK_PROCEDURAL':
        missing.append('Hybrid Finger FK upgrade')
    if not foundation or recovery or repair or legacy or missing or missing_optional:
        raise RuntimeError('R5 protected Build requires reuse only; structural upgrades need an unanimated copy: '
                           + ', '.join(([] if foundation else ['Foundation']) + missing + list(missing_optional)
                                      + (['Recovery/repair'] if recovery or repair or legacy else [])))
