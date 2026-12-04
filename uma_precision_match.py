# SPDX-License-Identifier: GPL-2.0-or-later
"""Verified interactive UMA limb switching; no keyframe writes or solver rebuilds.
A local journal covers the fields written by the canonical snap and mode switch.
Evaluated source matrices are compared in armature space at the current frame.
"""
import math

POSITION_FRACTION = .005
ROTATION_DEGREES = 2.0
SCALE_FRACTION = .01
POLE_OFFSETS = (0, -5, 5, -15, 15, -30, 30)
_CHANNELS = ('location', 'rotation_euler', 'rotation_quaternion', 'rotation_axis_angle', 'scale')


def _finite(values):
    if not all(math.isfinite(float(x)) for x in values):
        raise RuntimeError('Non-finite pose transform')


def measure(reference, current, length):
    if not math.isfinite(length) or length <= 1e-8:
        raise RuntimeError('Invalid limb reference length')
    if set(reference) != set(current) or not reference:
        raise RuntimeError('Pose sample mismatch')
    out = {'position': 0., 'rotation': 0., 'scale': 0.}
    for name, old in reference.items():
        new = current[name]
        for m in (old, new):
            _finite(v for row in m for v in row)
        a, qa, sa = old.decompose(); b, qb, sb = new.decompose()
        dot = abs(float(qa.normalized().dot(qb.normalized())))
        p = float((a-b).length)/length
        r = math.degrees(2*math.acos(min(1., dot)))
        s = max(abs(float(x)-float(y))/max(abs(float(x)), 1e-8) for x,y in zip(sa,sb))
        _finite((dot,p,r,s))
        out['position'] = max(out['position'], p)
        out['rotation'] = max(out['rotation'], r)
        out['scale'] = max(out['scale'], s)
    out['score'] = max(out['position']/POSITION_FRACTION, out['rotation']/ROTATION_DEGREES, out['scale']/SCALE_FRACTION)
    return out


def describe(error):
    return f"position {error['position']*100:.3f}% of limb, rotation {error['rotation']:.2f}°, scale {error['scale']*100:.2f}%"


def _action_paths(action):
    if action is None:
        return
    layers = list(getattr(action, 'layers', ()))
    if not layers:
        for fc in getattr(action, 'fcurves', ()):
            yield str(fc.data_path)
    for layer in layers:
        for strip in layer.strips:
            if not hasattr(strip, 'channelbags'):
                raise RuntimeError('Cannot inspect Action strip for matching conflicts')
            for bag in strip.channelbags:
                for fc in bag.fcurves:
                    yield str(fc.data_path)


def _nla_paths(strip, depth=0):
    if depth > 64:
        raise RuntimeError('NLA nesting too deep for matching')
    yield from _action_paths(getattr(strip, 'action', None))
    for child in getattr(strip, 'strips', ()):
        yield from _nla_paths(child, depth+1)


def require_unanimated_writes(arm, prefixes, exact):
    """All attached slots are inspected conservatively, including muted NLA.
    Only reject channels that this switch would write; unrelated Actions may exist.
    """
    ad = getattr(arm, 'animation_data', None)
    data_ad = getattr(arm.data, 'animation_data', None)
    if any(getattr(x, 'use_tweak_mode', False) for x in (ad, data_ad)):
        raise RuntimeError('Exit NLA Tweak Mode before matching')
    if ad is None:
        return
    def check(paths):
        for path in paths:
            if path in exact or any(path == p or path.startswith(p+'.') or path.startswith(p+'[') for p in prefixes):
                raise RuntimeError('Animated/driven matching channel: ' + path + '; use an unkeyed control setup')
    check(str(fc.data_path) for fc in getattr(ad, 'drivers', ()))
    check(_action_paths(getattr(ad, 'action', None)))
    for track in getattr(ad, 'nla_tracks', ()):
        for strip in track.strips:
            check(_nla_paths(strip))


def _sample(sources):
    return {p.name: p.matrix.copy() for p in sources}


def _channels(pb):
    return {name: tuple(float(x) for x in getattr(pb,name)) for name in _CHANNELS}


def _close(a,b):
    return len(a)==len(b) and all(math.isclose(x,y,rel_tol=1e-6,abs_tol=1e-7) for x,y in zip(a,b))


class Journal:
    def __init__(self, arm, controls, constraints, keys):
        self.arm = arm
        self.controls = [(pb, _channels(pb)) for pb in controls]
        self.constraints = [(c, field, float(getattr(c,field))) for c,field in constraints]
        self.keys = [(key, key in arm, arm.get(key)) for key in keys]

    def restore(self, update):
        errors=[]
        for pb, fields in self.controls:
            for field,value in fields.items():
                try: setattr(pb, field, value)
                except Exception as exc: errors.append(f'{pb.name}.{field}: {exc}')
        for c,field,value in self.constraints:
            try: setattr(c,field,value)
            except Exception as exc: errors.append(f'{c.name}.{field}: {exc}')
        for key,present,value in self.keys:
            try:
                if present: self.arm[key] = value
                elif key in self.arm: del self.arm[key]
            except Exception as exc: errors.append(f'{key}: {exc}')
        update()
        for pb, fields in self.controls:
            if any(not _close(tuple(getattr(pb,k)), v) for k,v in fields.items()): errors.append(pb.name + ': transform restore mismatch')
        for c,field,value in self.constraints:
            if not math.isclose(float(getattr(c,field)), value, rel_tol=1e-6, abs_tol=1e-7): errors.append(c.name + ': restore mismatch')
        for key,present,value in self.keys:
            if (key in self.arm)!=present or (present and self.arm.get(key)!=value): errors.append(key + ': restore mismatch')
        if errors:
            raise RuntimeError('; '.join(errors))


def run(arm, *, sources, length, controls, pairs, solver, keys, mode_key, use_ik,
        snap, update, refine=None, retry_fk=None):
    """Snap, change ownership, then verify evaluated pose. Restore on failure.
    pairs are validated FK/IK constraint pairs, one per switched source role.
    refine(offset) updates only the pole relative to its original snapped position.
    """
    update()
    current_mode = arm.get(mode_key)
    if current_mode not in ('IK','FK') or not pairs:
        raise RuntimeError('Missing or ambiguous limb ownership mode')
    for fk,ik in pairs:
        if (bool(fk.mute) or bool(ik.mute) or not all(math.isfinite(float(c.influence)) for c in (fk,ik)) or
            abs(float(fk.influence)-(current_mode=='FK'))>1e-5 or
            abs(float(ik.influence)-(current_mode=='IK'))>1e-5):
            raise RuntimeError('Existing IK/FK influences do not match limb mode')
    reference = _sample(sources)
    measure(reference, reference, length)
    target_mode = 'IK' if use_ik else 'FK'
    if current_mode == target_mode:
        return {'status':'UNCHANGED', 'error':measure(reference, reference, length), 'attempts':0}
    fields = [(c,'influence') for pair in pairs for c in pair]
    if use_ik:
        fields.append((solver,'pole_angle'))
    require_unanimated_writes(arm, [p.path_from_id() for p in controls],
        {c.path_from_id(field) for c,field in fields} | {'["'+key+'"]' for key in keys})
    journal=Journal(arm, controls, fields, keys)
    try:
        diagnostics=snap() or {}
        for fk,ik in pairs:
            fk.influence=float(not use_ik); ik.influence=float(use_ik)
        arm[mode_key]=target_mode
        update()
        def evaluate():
            for fk,ik in pairs:
                if (fk.mute or ik.mute or not all(math.isfinite(float(c.influence)) for c in (fk,ik)) or
                    abs(float(fk.influence)-float(not use_ik))>1e-5 or abs(float(ik.influence)-float(use_ik))>1e-5):
                    raise RuntimeError('IK/FK ownership was overridden during evaluation')
            return measure(reference, _sample(sources), length)
        error=evaluate(); attempts=1
        if error['score']>1 and use_ik and refine is not None and not diagnostics.get('singular', False):
            best_offset=0; best_error=error
            for offset in POLE_OFFSETS[1:]:
                refine(offset); update(); candidate=evaluate(); attempts+=1
                if candidate['score'] < best_error['score']:
                    best_offset, best_error=offset,candidate
                if best_error['score']<=1: break
            refine(best_offset); update(); error=evaluate()
        elif error['score']>1 and not use_ik and retry_fk is not None:
            retry_fk(reference); update(); error=evaluate(); attempts+=1
        if error['score']>1:
            raise RuntimeError('Pose outside matching tolerance: '+describe(error))
        return {'status':'MATCHED', 'error':error, 'attempts':attempts}
    except Exception as exc:
        try:
            journal.restore(update)
            restored=measure(reference,_sample(sources),length)
            if restored['score']>1:
                raise RuntimeError('Restored pose differs: '+describe(restored))
        except Exception as restore_exc:
            raise RuntimeError(f'{exc}; rollback UNVERIFIED: {restore_exc}. Do not save; reopen backup') from exc
        raise RuntimeError(f'{exc}; previous controls and mode restored') from exc
