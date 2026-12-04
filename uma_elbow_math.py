# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose-independent UMA elbow calibration; no Blender dependency.

All inputs must be expressed in the same armature rest coordinate system.
Axes are columns of Bone.matrix_local, not parent-relative Bone.matrix.
"""
import math


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _unit(v):
    v = tuple(float(x) for x in v)
    if len(v) != 3 or not all(math.isfinite(x) for x in v):
        raise ValueError('Non-finite or invalid rest vector')
    length = math.sqrt(_dot(v, v))
    if length <= 1e-8:
        raise ValueError('Zero-length rest vector')
    return tuple(x/length for x in v)


def calibrate(upper_direction, fore_direction, axes, min_quality=0.70):
    """Return the X/Z axis whose signed rotation increases existing flexion.

    Reject degenerate or poorly aligned geometry rather than guess a sign.
    Local Y is longitudinal and cannot be selected as a flexion axis.
    """
    u, f = _unit(upper_direction), _unit(fore_direction)
    cosine = max(-1.0, min(1.0, _dot(u, f)))
    normal = _cross(u, f)
    sine = math.sqrt(_dot(normal, normal))
    angle = math.atan2(sine, cosine)
    if sine < math.sin(math.radians(0.25)) or cosine <= 0.0:
        raise ValueError('Rest bend is too straight or folded for pre-bend calibration')
    y = _unit(axes['Y'])
    if _dot(y, f) < 0.999:
        raise ValueError('Forearm local Y does not match armature-space bone direction')
    candidates = {}
    for key in ('X', 'Z'):
        axis = _unit(axes[key])
        if abs(_dot(axis, y)) > 1e-4:
            raise ValueError('Non-orthogonal forearm rest basis')
        metric = _dot(u, _cross(axis, f))
        candidates[key] = (abs(metric)/sine, metric)
    axis = max(candidates, key=lambda k: candidates[k][0])
    quality, metric = candidates[axis]
    if quality < min_quality:
        raise ValueError('No reliable local flexion axis')
    return {'axis': axis, 'sign': 1.0 if metric < 0 else -1.0,
            'quality': min(1.0, quality), 'metric': metric, 'angle': angle}
