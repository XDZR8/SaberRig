# SPDX-License-Identifier: GPL-2.0-or-later
"""Compact, role-specific UMA wire widgets in bone-local coordinates."""
import math
import hashlib
import struct
from functools import lru_cache
from .uma_widget_clearance import matches_geometry

VERSION = 'UMA-Animator-3'
PREFIX = 'SR_WGT_UMA_Animator3_'
PREVIOUS_VERSION = 'UMA-Anatomical-2'
PREVIOUS_PREFIX = 'SR_WGT_UMA_Anatomical_'
LEGACY_VERSION = 'UMA-Clean-1'
LEGACY_PREFIX = 'SR_WGT_UMA_Clean_'


def geometry(style=VERSION):
    shapes = {}
    def shape(key, *paths):
        vertices, edges = [], []
        for points, closed in paths:
            start = len(vertices)
            vertices.extend(points)
            edges.extend((start+i, start+i+1) for i in range(len(points)-1))
            if closed:
                edges.append((start+len(points)-1, start))
        shapes[key] = (vertices, edges)
    def loop(points):
        return (points, True)
    def line(*points):
        return (points, False)
    def ellipse(a, b, plane='XZ', offset=0., n=32):
        pts = []
        for i in range(n):
            t = math.tau*i/n
            x, y = a*math.cos(t), b*math.sin(t)
            pts.append({'XZ': (x, offset, y), 'XY': (x, y, offset), 'YZ': (offset, x, y)}[plane])
        return loop(pts)
    def outline_xy(points, z=0.):
        return loop([(x,y,z) for x,y in points])
    def cage(x,y0,y1,z):
        return (outline_xy([(-x,y0),(x,y0),(x,y1),(-x,y1)], -z),
                outline_xy([(-x,y0),(x,y0),(x,y1),(-x,y1)], z),
                *(line((a,b,-z),(a,b,z)) for a,b in [(-x,y0),(x,y0),(x,y1),(-x,y1)]))
    # Two narrow silhouettes remain readable from the front and side.
    def segment(key, width, end=.94):
        pts = [(0,.04),(-width,.23),(-width*.65,end*.78),(0,end),(width*.65,end*.78),(width,.23)]
        shape(key, outline_xy(pts), loop([(0,y,x) for x,y in pts]))
    segment('fk', .14)
    segment('finger_fk', .12, .88)
    segment('hair_fk', .10, .88)
    segment('ear_fk', .13, .92)
    segment('tail_fk', .12, .92)
    # Palm runs from wrist (+Y origin) to knuckles; no side-specific thumb.
    def tapered_cage(points, depth):
        return (outline_xy(points, -depth), outline_xy(points, depth),
                *(line((x,y,-depth),(x,y,depth)) for x,y in points))
    shape('hand_ik', *tapered_cage([(-.32,-.12),(.32,-.12),(.52,.92),(-.52,.92)], .16))
    # The ankle child is a rotation control, not a second full footprint.
    shape('foot_ik', *tapered_cage([(-.38,-.20),(.38,-.20),(.31,.50),(-.31,.50)], .18))
    shape('foot_master', outline_xy([(-.27,-.06),(.27,-.06),(.43,.11),(.48,.65),(.32,.91),(0,1.08),(-.32,.91),(-.48,.65),(-.43,.11)]))
    shape('heel_roll', outline_xy([(-.65,-.16),(.65,-.16),(.48,.37),(-.48,.37)]))
    shape('ball_roll', outline_xy([(0,-.45),(.48,0),(0,.45),(-.48,0)]), line((0,-.45,0),(0,0,.2),(0,.45,0)))
    shape('toe_roll', outline_xy([(-.42,-.10),(.42,-.10),(.28,.28),(0,.62),(-.28,.28)]))
    shape('pole', loop([(0,.58,0),(.58,0,0),(0,-.58,0),(-.58,0,0)]), loop([(0,.58,0),(0,0,.58),(0,-.58,0),(0,0,-.58)]))
    shape('master', ellipse(1,1),
          *(line((.14*math.cos(a)+.77*math.sin(a),0,-.14*math.sin(a)+.77*math.cos(a)),
                 (math.sin(a),0,math.cos(a)),
                 (-.14*math.cos(a)+.77*math.sin(a),0,.14*math.sin(a)+.77*math.cos(a)))
            for a in (0, math.pi/2, math.pi, 3*math.pi/2)))
    shape('root', ellipse(.82,.82), line((-.12,0,.82),(.12,0,.82)), line((-.12,0,-.82),(.12,0,-.82)))
    shape('cog', loop([(0,0,-.8),(.8,0,0),(0,0,.8),(-.8,0,0)]), line((-.2,0,0),(0,.28,0),(.2,0,0)))
    shape('hips', *cage(.65,-.25,.25,.19))
    shape('spine', ellipse(.52,.52))
    shape('chest', ellipse(.70,.56))
    # Crown ring rather than a cage crossing the eyes and face.
    shape('head', ellipse(.92,.92,'XZ',offset=.38),
          *(line((.92*math.cos(a),.38,.92*math.sin(a)),
                 (.76*math.cos(a),.62,.76*math.sin(a)))
            for a in (0, math.pi/2, math.pi, 3*math.pi/2)))
    shape('fingers', outline_xy([(-.44,.05),(.44,.05),(.39,.46),(-.39,.46)]),
          *(line((x,.46,0),(x,y,0)) for x,y in [(-.32,.90),(-.16,1.10),(0,1.18),(.17,1.08),(.34,.86)]),
          line((-.39,.24,0),(-.57,.53,0)), line((.39,.24,0),(.57,.53,0)))
    shape('generic', loop([(0,.65,0),(.65,0,0),(0,-.65,0),(-.65,0,0)]), loop([(0,.65,0),(0,0,.65),(0,-.65,0),(0,0,-.65)]))
    if style == PREVIOUS_VERSION:
        return shapes
    if style != VERSION:
        raise ValueError('Unknown UMA widget style: ' + str(style))

    # Visual language: FK is a rail following the joint, IK is a target
    # cage, and poles use a short crosshair. Keep the existing local axes
    # and approximately the same envelope for the rest-space fit routines.
    def rail(key, width, end, neck, cut=.18, *, side_width=1.):
        points = [(0., .04), (-width, cut), (-width * neck, end * .80),
                  (0., end), (width * neck, end * .80), (width, cut)]
        shape(key, outline_xy(points),
              loop([(0., y, x * side_width) for x, y in points]))

    rail('fk', .15, .94, .94, .19)
    rail('finger_fk', .12, .88, .68, .20, side_width=.80)
    rail('hair_fk', .094, .88, .42, .22, side_width=.75)
    rail('ear_fk', .14, .92, .48, .33)
    rail('tail_fk', .12, .92, .88, .29, side_width=.82)

    shape('hand_ik', *tapered_cage([(-.24,-.12),(.24,-.12),(.34,0),(.52,.77),
                                   (.41,.92),(-.41,.92),(-.52,.77),(-.34,0)], .14),
          line((0,.84,-.14),(0,.93,-.14)), line((0,.84,.14),(0,.93,.14)))
    shape('foot_ik', *tapered_cage([(-.29,-.20),(.29,-.20),(.38,-.10),(.31,.44),
                                   (.22,.50),(-.22,.50),(-.31,.44),(-.38,-.10)], .15))
    shape('foot_master', outline_xy([(-.27,-.06),(.27,-.06),(.43,.11),(.48,.65),
                                     (.32,.91),(0,1.08),(-.32,.91),(-.48,.65),(-.43,.11)]),
          line((-.15,.72,0),(0,.90,0),(.15,.72,0)))
    shape('heel_roll', outline_xy([(-.58,-.16),(.58,-.16),(.65,-.04),(.46,.35),
                                   (-.46,.35),(-.65,-.04)]),
          line((-.31,-.06,0),(.31,-.06,0)))
    shape('ball_roll', outline_xy([(0,-.45),(.48,0),(0,.45),(-.48,0)]),
          line((-.25,0,0),(.25,0,0)), line((0,-.25,0),(0,0,.2),(0,.25,0)))
    shape('toe_roll', outline_xy([(-.42,-.10),(.42,-.10),(.29,.30),(0,.62),(-.29,.30)]),
          line((-.15,.25,0),(0,.43,0),(.15,.25,0)))
    shape('pole', loop([(0,.58,0),(.58,0,0),(0,-.58,0),(-.58,0,0)]),
          loop([(0,.58,0),(0,0,.58),(0,-.58,0),(0,0,-.58)]),
          line((-.22,0,0),(.22,0,0)), line((0,-.23,0),(0,.23,0)),
          line((0,0,-.22),(0,0,.22)))

    shape('root', ellipse(.82,.82),
          line((-.16,0,.68),(0,0,.82),(.16,0,.68)),
          line((-.12,0,-.82),(.12,0,-.82)))
    shape('cog', loop([(0,0,-.8),(.8,0,0),(0,0,.8),(-.8,0,0)]),
          line((-.32,0,0),(.32,0,0)), line((0,0,-.32),(0,0,.32)),
          line((0,0,0),(0,.28,0)))
    shape('head', ellipse(.92,.92,'XZ',offset=.38),
          *(line((.92*math.cos(a),.38,.92*math.sin(a)),
                 (.85*math.cos(a),.50,.85*math.sin(a)),
                 (.70*math.cos(a),.62,.70*math.sin(a)))
            for a in (0, math.pi/2, math.pi, 3*math.pi/2)),
          line((-.15,.38,.77),(0,.50,.84),(.15,.38,.77)))
    return shapes


def eligible(bone):
    return bool(bone.get('saberrig_generated')) and str(bone.get('saberrig_kind','')).upper() == 'CTRL'


def managed_shape(obj):
    # Names alone are insufficient to claim ownership.
    return bool(obj is not None and obj.get('saberrig_widget') and
                (obj.get('saberrig_uma_clean_widget') in (VERSION, PREVIOUS_VERSION, LEGACY_VERSION) or
                 (obj.name.startswith('SR_WGT_') and obj.get('saberrig_widget_library') == '0.4-RC3-1')))


# Fingerprints of the previous generated mesh library, not user geometry.
_LEGACY_SIGNATURES = {'fk': '6c174bef006c6427ef36d7e9809dbc7ad3270115aeaeab02bf9bcde652498939', 'finger_fk': '3a137e1aefbf5ad4b47c14d8efe850bcadcf29e5a98c2931572db27012c92ae1', 'hair_fk': '7779dc2dd7c86b7696f48133e16441ea04e0dfab460537638ffd376549d4ebaa', 'ear_fk': '297f5fda23ad4238244cfaf41e00fa4e22fc2a25742de1d29630153cf2040a21', 'tail_fk': '44a9ee37e0b075802d9caf0190e8257ec8cb14f92b69a910e541df8353f0c737', 'hand_ik': '2036b9893f784ba3f83ff57b2bf653999948c3df7ca1fd35c0c3354da2a007f5', 'foot_ik': 'd99ecadaf79b52c337aeb7dc7a4851808a8294b915cd2b193970a838c099b037', 'foot_master': '3bb9a5680dac5ee1d86a81f5b66e680bf35122bca3a0eaf81a15da595c5c1861', 'heel_roll': 'c90311b077a13cc440a9b96f7559860b789652928626b93720f420c205093cf5', 'ball_roll': '11971c5a88ea1dc57f9ea80e1b8ebb335da3ee44b411e15e120b582aa83670db', 'toe_roll': 'ddebdf362359ee2e421c73f8cbda5e87fdadae911c2e6b922e6c93781b157e3b', 'pole': '81981df40347c59a2ba3fbab253094d41c5280e851e8eb27edbb726ea822cee2', 'master': '9d9177ac579121b497bcf3ba7df39f1592764b245b2ff6cd8ff0c09ad3ec65e2', 'root': '938c7826798671211135d3222a6a14524f9a01113f383c25a4848cf753336eff', 'cog': 'd4757a3c11c2c1082389ff491498578049d52265f9280e5c37304c6d107add2e', 'hips': 'de82aaf5c46f62c078f6907f4c09692272b6e4c158d310b204fa1e484bf9fd55', 'spine': 'abd16fec20e9fa6b22ee8302908c6d760c1865c9af82d6192f4c49149915ba28', 'chest': '47379c2ba8a23cf554bc01bb8ac8117e49bcbae95648548e7ebdabed34276253', 'head': '567fa426e3d1ba681f4a3fe6d62b01b10375be163c29e53c6f5663fee4488f05', 'fingers': 'b915e0d05bb4e3ea20974098937a8de0fc9d907486cf1044c4f37533f8b091c7', 'generic': 'df36b64a79493eb9974b1d52fcfe1c9ebb43b7520ade19ff75c5d510e90ef135'}


@lru_cache(maxsize=1)
def _anatomical_geometry():
    return geometry(PREVIOUS_VERSION)


def migration_safe(obj):
    """Keep edited prior UMA meshes attached; never change them in place."""
    version = obj.get('saberrig_uma_clean_widget')
    if version == PREVIOUS_VERSION:
        try:
            if obj.type != 'MESH' or obj.library or obj.override_library:
                return False
            for key, canonical in _anatomical_geometry().items():
                base = PREVIOUS_PREFIX + key
                if obj.name == base or (obj.name.startswith(base+'_') and
                                         obj.name[len(base)+1:].isdigit()):
                    return matches_geometry(obj, canonical)
            return False
        except (AttributeError, TypeError, RuntimeError, ReferenceError):
            return False
    if version != LEGACY_VERSION:
        return True
    try:
        name = obj.name
        key = next((k for k in _LEGACY_SIGNATURES if name == LEGACY_PREFIX+k or
                    (name.startswith(LEGACY_PREFIX+k+'_') and name[len(LEGACY_PREFIX+k)+1:].isdigit())), None)
        if key is None or obj.type != 'MESH' or obj.library or obj.override_library:
            return False
        mesh = obj.data
        h = hashlib.sha256()
        h.update(struct.pack('<II',len(mesh.vertices),len(mesh.edges)))
        for v in mesh.vertices:
            h.update(struct.pack('<3f',*(float(x) or 0. for x in v.co)))
        for a,b in sorted(tuple(sorted(e.vertices)) for e in mesh.edges):
            h.update(struct.pack('<II',a,b))
        return not len(mesh.polygons) and h.hexdigest() == _LEGACY_SIGNATURES[key]
    except (AttributeError,TypeError,ValueError,OverflowError,struct.error):
        return False
