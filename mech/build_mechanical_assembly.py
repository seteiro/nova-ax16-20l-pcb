#!/usr/bin/env python3
"""NOVA AX16 Rev 0.6 mechanical design, in mm. SPDX-License-Identifier: MIT

Run from any working directory with Python 3.9+, NumPy, SciPy, Shapely 2,
Pillow, Matplotlib (fonts) and ReportLab. No external CAD kernel, network or KiCad install.
Internal axes (X,Y,Z) = KiCad XY and height above F.Cu. STEP/STL use
(X,-Y,Z) with F.Cu at Z=0. GLB follows the KiCad Y-up scene, in metres.
"""
import base64
import gzip
import hashlib
import json
import math
import re
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation
from shapely import Point, Polygon, box, union_all, set_precision
from shapely.geometry.polygon import orient

ROOT = Path(__file__).resolve().parents[1]
PCB = ROOT / 'hardware/rev06/pcie_accel_20l_rev06.kicad_pcb'
SHA = 'c4d12155c0fea09c8331923563179463b254e6e4d38de32a03b1f8cdc459c93a'
OUT = ROOT / 'releases/rev06/mechanical'
BOARD_MESH = OUT / 'nova_ax16_20l_rev06.glb'
MODELS = ROOT / 'docs/models'
FRONT = 1.565  # KiCad GLB placement plane; rear plane -0.085
REAR = -0.085


def glb_data(file):
    data = file.read_bytes()
    magic, version, size, length, tag = struct.unpack_from('<4sIII4s', data)
    assert (magic, version, size, tag) == (b'glTF', 2, len(data), b'JSON')
    return json.loads(data[20:20+length]), memoryview(data)[28+length:]


def placements(doc):
    """Resolve *all* placed meshes, including rotated and flipped passives."""
    for i in doc['nodes'][0]['children']:
        node = doc['nodes'][i]
        if 'mesh' in node:
            yield '', [doc['meshes'][node['mesh']]], np.eye(3), np.zeros(3)
            continue
        meshes = [doc['meshes'][doc['nodes'][k]['mesh']] for k in node['children']]
        rot = Rotation.from_quat(node.get('rotation', [0, 0, 0, 1])).as_matrix()
        assert np.allclose(rot, np.rint(rot))  # orthogonal Rev 0.6 placements
        yield node['name'], meshes, np.rint(rot), np.array(node['translation']) * 1000


def envelopes(doc):
    result = {}
    for ref, meshes, rot, t in placements(doc):
        if not ref:
            continue
        # Signed permutation transforms preserve axis-aligned accessor extrema.
        points = [doc['accessors'][p['attributes']['POSITION']][key]
                  for m in meshes for p in m['primitives'] for key in ('min', 'max')]
        p = (np.einsum('ij,kj->ik',np.asarray(points)*1000,rot) + t)[:, [0, 2, 1]].round(5)
        result[ref] = (meshes[0]['name'], p.min(axis=0), p.max(axis=0), t)
    assert len(result) == 519
    return result


@dataclass
class Zone:
    name: str
    poly: object
    lo: float
    hi: float
    axis: int = 2  # sweep XY along Z, YZ along X (0), or ZX along Y (1)

    def bounds(self):
        a, b, c, d = self.poly.bounds
        p = [a, b, self.lo]
        q = [c, d, self.hi]
        k = (2 - self.axis) % 3
        return p[k:] + p[:k], q[k:] + q[:k]


@dataclass
class Feature:
    ref: str
    side: str
    anchor: tuple
    model: str
    zones: list
    height: float


def disk(x, y, r):
    return Point(x, y).buffer(r, quad_segs=12)


def rect(x, y, w, d, r=0):
    a, b = w/2 - r, d/2 - r
    p = box(x-a, y-b, x+a, y+b)
    return p.buffer(r, quad_segs=5) if r else p


def read_board():
    src = PCB.read_bytes()
    if hashlib.sha256(src).hexdigest() != SHA:
        raise ValueError('Expected the frozen Rev 0.6 board')
    if hashlib.sha256(BOARD_MESH.read_bytes()).hexdigest() != '977742b531ce2728f90873b39c7186886d1045d8be61eb8e0af461c153e920a3':
        raise ValueError('Unexpected placement model')
    doc, data = glb_data(BOARD_MESH)
    env = envelopes(doc)
    text = src.decode()
    thick = float(re.search(r'\(general \(thickness ([\d.]+)', text)[1])
    # Centre the finished stack on the KiCad substrate centreline. Preserve
    # the 40 um model lift on EACH face (F=1.525, B=-0.045 in the GLB).
    surface = round((FRONT + REAR + thick) / 2, 6)
    assert surface == 1.525 and thick == 1.57
    edges = []
    for s in re.findall(r'\(gr_(?:line|arc) .*?\(layer "Edge.Cuts"\)', text):
        xy = [tuple(map(float, p.split())) for p in re.findall(r'\((?:start|mid|end) ([^)]*)', s)]
        if edges:
            assert edges[-1] == xy[0]
        else:
            edges.append(xy[0])
        if len(xy) == 3:
            a, m, b = xy
            x, y, r = m[0], a[1], a[0]-m[0]
            assert abs(y-m[1]-r) < 1e-8 and abs(x-b[0]-r) < 1e-8
            edges.extend((x+r*math.cos(t), y-r*math.sin(t)) for t in np.linspace(0, math.pi, 25)[1:-1])
        edges.append(xy[-1])
    assert edges[0] == edges[-1]
    outline = Polygon(edges)
    assert outline.is_valid
    features, holes, tails = {}, {}, []
    for fp in text.split('\n\t(footprint ')[1:]:
        ref = re.search(r'\(property "Reference" "(.*?)"', fp)[1]
        side = re.search(r'\(layer "([FB])\.Cu"', fp)[1]
        x, y = anchor = tuple(map(float, re.search(r'\(at ([^)]*)', fp)[1].split()))
        if ref.startswith('H'):
            r = float(re.search(r'\(drill ([\d.]+)', fp)[1])/2
            void = holes[ref] = disk(x, y, r)
            # The NPTH is empty. Check the surrounding board annulus.
            zones = [Zone(ref, disk(x, y, 3.5)-void, -thick, 0)]
            model, h = 'NPTH / board annulus', 0
        elif ref == 'J1':
            zones = []
            for pin, a, b, w, d, layer in re.findall(
                    r'\(pad "(\w+)" connect rect \(at ([-.\d]+) ([-.\d]+)\) '
                    r'\(size ([.\d]+) ([.\d]+)\) \(layers "([FB])\.Cu"', fp):
                z = 0 if layer == 'F' else -thick-.035
                zones.append(Zone(ref+'.'+pin, rect(x+float(a), y+float(b), float(w), float(d)), z, z+.035))
            assert len(zones) == 164
            model, h = 'edge contacts / both faces', .035
        else:
            model, low, high, t = env.pop(ref)
            assert np.allclose([x, y], t[[0, 2]]) and (t[1] > 0) == (side == 'F')
            assert '(model ' in fp
            h = round(high[2]-surface if side == 'F' else surface-thick-low[2], 5)
            z = 0 if side == 'F' else -thick-h
            zones = [Zone(ref, box(*low[:2], *high[:2]), z, z+h)]
            # Through-hole leads are absent in parts of the GLB. Reserve a
            # conservative rear solder envelope at every such pad separately.
            for pin, a, b, w, d in re.findall(
                    r'\(pad "(\w+)" thru_hole \w+ \(at ([-.\d]+) ([-.\d]+)\) \(size ([.\d]+) ([.\d]+)', fp):
                p = rect(x+float(a), y+float(b), float(w)+.30, float(d)+.30)
                lead = Zone(ref+'.'+pin+'/tail', p, -thick-1.80, -thick)
                zones.append(lead)
                tails.append(lead)
        features[ref] = Feature(ref, side, anchor, model, zones, float(h))
    assert len(features) == 524 and len(tails) == 38 and not env and len(holes) == 4
    outline -= union_all(list(holes.values()))
    return features, outline, thick, tails, (doc, data)


# Structure parameters. Closed prismatic sections are shared by the STEP,
# STL, GLB, drawings, mass integrals and the interference checker.
BASE, DECK, TIP = 3.20, 7.20, 32.00
FIN_T, FIN_PITCH = .80, 2.15
BP_IN, BP_OUT, FILM = 1.70, 2.54, .10
PANEL_X, GAUGE, R_IN = -1.90, .80, .80
PORT_W, PORT_H = 20., 10.15
COLORS = {  # linear RGB for the viewer
    'sink': (.145, .245, .37), 'plate': (.36, .47, .575),
    'bezel': (.58, .65, .73), 'tim': (.02, .87, .66),
    'rear_pad': (.98, .45, .085), 'insulator': (.032, .12, .20),
    'steel': (.68, .735, .82), 'spring': (.26, .16, .075)
}
DENSITY = dict(sink=2.70, plate=2.70, bezel=7.93, tim=2.9, rear_pad=2.5,
               insulator=1.39, steel=7.85, spring=3.7)  # g/cm3 effective
EXPLODE = dict(sink=(0, 58, 0), plate=(0, -54, 0), bezel=(-43, 26, 0),
               tim=(0, 28, 0), rear_pad=(0, -27, 0), insulator=(0, -54, 0),
               steel=(0, 58, 0), spring=(0, 58, 0))


@dataclass
class Part:
    label: str
    group: str
    layers: list
    travel: tuple = None

    def __post_init__(self):
        if self.travel is None:
            self.travel = EXPLODE.get(self.group, (0, 0, 0))
        for s in self.layers:
            s.poly = set_precision(s.poly, .000001)
            assert s.poly.is_valid and s.poly.area > 1e-7 and s.hi > s.lo, s.name


def arc(cx, cy, r, start, end, n=12):
    return [(cx+r*math.cos(a), cy+r*math.sin(a)) for a in
            np.linspace(math.radians(start), math.radians(end), n+1)]


def bracket(features):
    """Bent SUS304. Shared end faces at the bend tangencies are sewn below."""
    x = PANEL_X
    outer = x-GAUGE
    top = features['H1'].anchor[1]-4.84
    tangent = top+R_IN+GAUGE
    bottom = top+79.20
    z0, z1 = -4.05, 14.37
    # YZ section. Taper to the locating toe, then R1.90 corners.
    face = Polygon([(tangent, z0), (top+69, z0), (top+73.11, z0+4.11)]
                   + arc(bottom-1.90, z0+6.01, 1.90, -90, 0)
                   + arc(bottom-1.90, z1-6.01, 1.90, 0, 90)
                   + [(top+73.11, z1-4.11), (top+69, z1), (tangent, z1)])
    openings = []
    for r in ['J2', 'J3']:
        body = features[r].zones[0]
        openings.append(rect(body.poly.centroid.y, body.hi/2, PORT_W, PORT_H, .28))
    for i in range(15):
        # Oblong 2.00 x 2.80 slots along the upper rail
        face -= rect(5.2+4*i, 12.11, 2.80, 2.00, .95)
    # Two inward tabs rest on dielectric washers above the PCB.
    bends = []
    for r in ['H1', 'H2']:
        u, v = features[r].anchor
        a, b = round(v-3.10, 5), round(v+3.10, 5)
        cx, cz = x+R_IN, .15+GAUGE+R_IN
        face -= box(a, z0-1, b, cz)
        # Annular quadrant, coordinates (Z,X) along Y.
        bend = Polygon([(j, i) for i, j in
                        arc(cx, cz, R_IN+GAUGE, 180, 270)+arc(cx, cz, R_IN, 270, 180)])
        bends.append(Zone(r+' bend', bend, a, b, 1))
        tab = Polygon([(cx,a), (u+2,a), (u+3.1,a+1.1), (u+3.1,b-1.1), (u+2,b), (cx,b)])
        bends.append(Zone(r+' ear', tab-disk(u, v, 1.70), .15, .15+GAUGE))
    # Recess an EMI landing 0.20 deep around each opening, on the inside.
    # Split the sheet only at the local lip, keeping the tangent joints intact.
    holes = union_all(openings)
    land = union_all([p.buffer(.55, join_style='mitre') for p in openings])
    layers = [Zone('panel', face-holes, outer, x-.20, 0),
              Zone('EMI shoulder', face-land, x-.20, x, 0)]
    # Chassis ear with open-ended 4.42 slot. Bend tangent at x = outer - R.
    cx = outer-R_IN
    roll = Polygon(arc(cx, tangent, R_IN+GAUGE, -90, 0)+arc(cx, tangent, R_IN, 0, -90))
    layers.append(Zone('chassis bend', roll, z0, z1))
    tip = outer-11.84
    flange = Polygon([(z0,cx), (z0,tip+1.91)] +
                     arc(z0+1.91,tip+1.91,1.91,180,270)[1:] +
                     arc(z1-1.91,tip+1.91,1.91,270,360) + [(z1,cx)])
    notch = disk(z1-4.45,outer-6.35,2.21) | box(z1-4.45,outer-8.56,z1+1,outer-4.14)
    layers.append(Zone('retention flange', flange-notch, top, top+GAUGE, 1))
    return Part('B01 HHHL SUS304', 'bezel', layers+bends), openings


def structure(f, thick, tails):
    bezel, openings = bracket(f)
    parts = [bezel]
    mounts = [f['H'+str(i)] for i in range(1, 5)]
    bores = union_all([disk(*m.anchor, 1.70) for m in mounts])
    # Side rails reach H1/H2 without covering the cage tops or card edge.
    blank = Polygon([(4.1,.65), (166,.65), (167,1.65), (167,58.9), (166,59.9),
                     (160,59.9), (158,57.9), (16,57.9), (12,62.3), (4.1,62.3)])
    base = blank-bores
    for ref in ('J2', 'J3', 'J4', 'J5'):
        p = f[ref].zones[0].poly
        gap = 1.30 if ref in ('J2', 'J3') else 1.40
        l, b, r, t = p.bounds
        if ref in ('J2','J3'):
            base -= box(-1,b-gap,r+gap,t+gap)
        else:
            base -= box(l-gap,-1,r+gap,t+(.55 if ref == "J5" else gap))
    # Remove the slender bridge between the cages.
    bridge = [f[ref].zones[0].poly for ref in ('J2','J3')]
    base -= box(-1,bridge[0].centroid.y,round(bridge[0].bounds[2]+1.30,5),bridge[1].centroid.y)
    reliefs = [f['L'+str(i)].zones[0].poly.buffer(.60, quad_segs=5) for i in range(1,5)]
    # Keep the J5 notch and L1 pocket separate with a 0.475 mm web.
    base = base.simplify(1e-7)
    fins = []
    for i in range(26):
        y = 2.2+i*FIN_PITCH
        end = 112.0 if y-FIN_T/2 < 14.5 else 158.0
        fins.append(box(47., y-FIN_T/2, end, y+FIN_T/2))
    assert all(base.contains(p) for p in fins+reliefs)
    sink = [Zone('milled pockets', base-union_all(reliefs), BASE, 5.00),
            Zone('spreader', base, 5.00, DECK),
            Zone('fins', union_all(fins), DECK, TIP)]
    for i in (1,2,3,4,5,11,12,13,14):
        ref = 'U'+str(i)
        chip = f[ref]
        block = chip.zones[0].poly.buffer(-.35)
        pad = block.buffer(-.15)
        t = .20 if i == 1 else (.80 if i <= 5 else .65)
        seat = round(chip.height+t, 5)
        sink.append(Zone(ref+' boss', block, seat, BASE))
        parts.append(Part('TIM '+ref,'tim',[Zone(ref+' pad', pad, chip.height, seat)]))
    for m in mounts:
        # Integral posts on the cooler, concentric with actual board drills.
        z = 1.10 if m.ref in ('H1', 'H2') else .15
        sink.append(Zone(m.ref+' post', disk(*m.anchor,2.90)-bores, z, BASE))
    parts.append(Part('S01 stepped cooler','sink',sink))
    # Machine full relief around high rear components, stake and lead tails.
    bp = blank
    keepouts = [p.zones[0].poly.buffer(.7, quad_segs=5) for p in f.values()
                if p.side=='B' and p.height > 1.30]
    keepouts += [p.poly.buffer(.5, quad_segs=4) for p in tails if p.name[:2] in ('J2','J3')]
    # Group dense J4/J5 arrays so CNC never leaves foil-thin inter-pin ribs.
    for ref in ('J4','J5'):
        pins = union_all([s.poly for s in tails if s.name.startswith(ref+'.')])
        keepouts.append(pins.envelope.buffer(.65, quad_segs=5))
    bp = (bp-union_all(keepouts)).simplify(1e-6)
    assert bp.geom_type == 'Polygon'
    z = -thick
    plate = [Zone('rear web', bp, z-BP_OUT, z-BP_IN)]
    film = bp
    for m in mounts:
        x, y = m.anchor
        ring = disk(x,y,2.90)-disk(x,y,1.70)
        collar = disk(x,y,2.90)-disk(x,y,1.50)
        assert bp.contains(collar)
        plate.append(Zone(m.ref+' M3 boss', collar, z-BP_IN, z-.15))
        film -= disk(x,y,3.05)
        parts.append(Part('PET '+m.ref+' rear','insulator',[Zone('rear washer',ring,z-.15,z)]))
        parts.append(Part('PET '+m.ref+' front','insulator',[Zone('front washer',ring,0,.15)],(0,58,0)))
        if m.ref in ('H1','H2'):
            parts.append(Part('PET '+m.ref+' ear','insulator',[Zone('ear washer',ring,.95,1.10)],(0,58,0)))
        # Thread and spring envelopes. End at 0.15 above the blind floor.
        shaft = disk(x,y,1.46)
        head = disk(x,y,2.75)
        cross = rect(x,y,3.4,.65) | rect(x,y,.65,3.4)
        parts.append(Part('M3 '+m.ref,'steel',[
            Zone('shank',shaft,z-BP_IN+.15,9.0), Zone('cap',head,9.,10.40),
            Zone('drive',head-cross,10.40,11.)]))
        parts.append(Part('Belleville '+m.ref,'spring',[
            Zone('spring stack',disk(x,y,3.)-disk(x,y,1.65),DECK,9.)]))
    parts.append(Part('P01 6061 rear plate','plate',plate))
    parts.append(Part('Mylar liner','insulator',[Zone('liner',film,z-BP_IN,z-BP_IN+FILM)]))
    # Compliant rear TIM sheets contact the tallest packages in each bank.
    for name, patch in [('core',rect(*f['U1'].anchor,21.,21.)),
                        ('VRM A',box(129.2,14.1,135.9,54.9)),
                        ('VRM B',box(152.6,13.6,159.1,54.9))]:
        assert film.contains(patch), name
        h = max(p.height for p in f.values() if p.side=='B' and patch.intersects(p.zones[0].poly))
        parts.append(Part('Rear TIM '+name,'rear_pad',[Zone(name,patch,z-BP_IN+FILM,z-h)]))
    return parts, openings, fins


def polygons(shape):
    if shape.geom_type == 'Polygon':
        if shape.area > 1e-9:
            yield orient(shape, sign=1.)
    elif hasattr(shape, 'geoms'):
        for g in shape.geoms:
            yield from polygons(g)


def loops(shape):
    return [list(r.coords)[:-1] for r in [shape.exterior, *shape.interiors]]


def cycle(points):
    return zip(points, points[1:]+points[:1])


def lift(axis, x, y, z):
    v = [round(float(i), 6) for i in (x, y, z)]
    k = (2-axis) % 3
    return tuple(v[k:]+v[:k])


def shell(part):
    """Union coincident cap interfaces and sew tangent bends, keeping the
    large planar faces (including inner wires) for downstream CAD tools."""
    caps = defaultdict(lambda: [[], []])
    sides = defaultdict(list)
    for layer in part.layers:
        a = layer.axis
        caps[a,layer.lo][0].append(layer.poly)
        caps[a,layer.hi][1].append(layer.poly)
        for poly in polygons(layer.poly):
            for loop in loops(poly):
                for p, q in cycle(loop):
                    sides[a,p,q].append((layer.lo, layer.hi))
    faces = []
    for (axis,z), pair in caps.items():
        low, high = map(union_all, pair)
        for sign, geom in ((-1,low-high), (1,high-low)):
            for poly in polygons(geom):
                faces.append([[lift(axis,*p,z) for p in line[::sign]] for line in loops(poly)])
    joins = {}
    for (axis,p,q), intervals in sides.items():
        merged = []
        for lo, hi in sorted(intervals):
            if merged and merged[-1][1] == lo:
                lo = merged.pop()[0]
            merged.append((lo,hi))
        for lo,hi in merged:
            quad = [lift(axis,*pt,z) for pt,z in ((p,lo),(q,lo),(q,hi),(p,hi))]
            key = tuple(sorted(quad))
            if key in joins:
                del joins[key]
            else:
                joins[key] = [quad]
    faces.extend(joins.values())
    # Each manifold edge has exactly two oppositely oriented coedges.
    edges = Counter(e for face in faces for loop in face for e in cycle(loop))
    bad = [e for e,n in edges.items() if e[0]==e[1] or n!=1 or edges[e[::-1]]!=1]
    if bad:
        raise ValueError((part.label,'open or non-manifold edges',len(bad),bad[:4]))
    return faces


def triangulate_face(face):
    """Planar triangulation without adding boundary vertices (no T-joints)."""
    from shapely.ops import triangulate
    ring = face[0]
    if len(face)==1 and len(ring)==4:
        return [[ring[0],ring[1],ring[2]], [ring[0],ring[2],ring[3]]]
    axis = next(i for i in range(3) if len({p[i] for p in ring})==1)
    vertices = {(p[(axis+1)%3], p[(axis+2)%3]): p for wire in face for p in wire}
    xy = [[(p[(axis+1)%3], p[(axis+2)%3]) for p in wire] for wire in face]
    poly = Polygon(xy[0], xy[1:])
    assert poly.is_valid
    sense = 1 if poly.exterior.is_ccw else -1
    queue, result = [poly], []
    while queue:
        region = queue.pop()
        accepted = [t for t in triangulate(region) if region.covers(t)]
        if not accepted:
            raise ValueError('Could not triangulate '+region.wkt[:250])
        for t in accepted:
            result.append([vertices[p] for p in list(orient(t,sign=sense).exterior.coords)[:-1]])
        # Retriangulate only residual concavities, never clip a boundary edge.
        remainder = region - union_all(accepted)
        queue.extend(polygons(remainder))
    return result


def tessellate(faces, part):
    triangles = [t for face in faces for t in triangulate_face(face)]
    check = Counter(e for tri in triangles for e in cycle(tri))
    assert all(c == 1 and check[b,a] == 1 for (a,b),c in check.items()), part.label
    xyz = np.array(triangles)
    a, b, c = xyz.transpose((1,0,2))
    v = np.einsum('ij,ij', a, np.cross(b,c))/6
    volume = sum(s.poly.area*(s.hi-s.lo) for s in part.layers)
    assert abs(v.sum()-volume) < 1e-3, (part.label,volume,v.sum())
    return xyz


def step_axes(xyz):
    # KiCad native CAD orientation. Reverse winding after Y reflection.
    return xyz[:,::-1,:]*[1,-1,1]


def normals(tri):
    a, b, c = tri.transpose((1,0,2))
    n = np.cross(b-a,c-a)
    length = np.linalg.norm(n,axis=1)[:,None]
    return np.divide(n,length,out=np.zeros_like(n),where=length>0)


def stl(path, triangles):
    xyz = step_axes(triangles).astype('<f4')
    data = np.zeros(len(xyz),dtype=[('n','<f4',3),('v','<f4',(3,3)),('a','<u2')])
    data['n'], data['v'] = normals(xyz), xyz
    assert np.isfinite(data['n']).all() and (np.linalg.norm(data['n'],axis=1)>.999).all()
    path.write_bytes(struct.pack('<80sI',b'NOVA AX16 / Review mm',len(xyz))+data.tobytes())


class Step:
    """AP214 planar advanced B-reps with shared vertices, analytic lines
    and planes. The assembly references the original AP214 PCB as a child."""
    def __init__(self, assembly):
        self.rows, self.index = [], 0
        if assembly:
            data = BOARD_MESH.with_suffix('.step').read_bytes()
            if hashlib.sha256(data).hexdigest() != '0cc61e1a46b3291802e826073269562b3598ff3ef24d52003a7bfdfc393ae604':
                raise ValueError('Unexpected source STEP')
            entities = data.decode('ascii').split('DATA;\n',1)[1].rsplit('ENDSEC;',1)[0]
            self.rows.append(entities.rstrip())
            self.index = max(map(int,re.findall(r'#(\d+)\s*=', entities)))
            self.app = '#2'
        else:
            self.app = self.add("APPLICATION_CONTEXT('core data for automotive mechanical design processes')")
            self.add("APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#1)")
        mm = self.add('(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))')
        rad = self.add('(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))')
        sr = self.add('(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())')
        tol = self.add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-6),{mm},'distance_accuracy_value','')")
        self.ctx = self.add(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT(({tol}))"
                            f"GLOBAL_UNIT_ASSIGNED_CONTEXT(({mm},{rad},{sr}))REPRESENTATION_CONTEXT('','3D'))")
        self.origin = self.axis((0,0,0))

    def add(self, text):
        self.index += 1
        key = '#'+str(self.index)
        self.rows.append(key+'='+text+';')
        return key

    def vector(self, kind, p):
        return self.add(kind+"('',("+','.join(f'{float(a):.12f}' for a in p)+'))')

    def axis(self, p, z=(0,0,1), x=(1,0,0)):
        o = self.vector('CARTESIAN_POINT',p)
        n = self.vector('DIRECTION',z)
        r = self.vector('DIRECTION',x)
        return self.add(f"AXIS2_PLACEMENT_3D('',{o},{n},{r})")

    def product(self, label, rep):
        ctx = self.add(f"PRODUCT_CONTEXT('',{self.app},'mechanical')")
        product = self.add(f"PRODUCT('{label}','{label}','',({ctx}))")
        self.add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,({product}))")
        form = self.add(f"PRODUCT_DEFINITION_FORMATION('','',{product})")
        context = self.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',{self.app},'design')")
        definition = self.add(f"PRODUCT_DEFINITION('design','',{form},{context})")
        shape = self.add(f"PRODUCT_DEFINITION_SHAPE('','',{definition})")
        self.add(f'SHAPE_DEFINITION_REPRESENTATION({shape},{rep})')
        return label, definition, rep

    def component(self, label, faces, group):
        points, vertices, edges = {}, {}, {}
        plane_faces = []
        for face in faces:
            bounds = []
            for j, loop in enumerate(face):
                wire = []
                xyz = [(x,-y,z) for x,y,z in reversed(loop)]
                for p in xyz:
                    if p not in vertices:
                        points[p] = self.vector('CARTESIAN_POINT',p)
                        vertices[p] = self.add(f"VERTEX_POINT('',{points[p]})")
                for p,q in cycle(xyz):
                    if (q,p) in edges:
                        edge, sign = edges[q,p], '.F.'
                    else:
                        delta = np.subtract(q,p)
                        direction = self.vector('DIRECTION',delta/np.linalg.norm(delta))
                        v = self.add(f"VECTOR('',{direction},1.)")
                        line = self.add(f"LINE('',{points[p]},{v})")
                        edge = self.add(f"EDGE_CURVE('',{vertices[p]},{vertices[q]},{line},.T.)")
                        edges[p,q], sign = edge, '.T.'
                    wire.append(self.add(f"ORIENTED_EDGE('',*,*,{edge},{sign})"))
                chain = self.add("EDGE_LOOP('',("+','.join(wire)+'))')
                kind = 'FACE_BOUND' if j else 'FACE_OUTER_BOUND'
                bounds.append(self.add(f"{kind}('',{chain},.T.)"))
                if j == 0:
                    a = np.array(xyz)
                    normal = np.cross(a-a[0],np.roll(a,-1,axis=0)-a[0]).sum(axis=0)
                    d = a[1]-a[0]
                    placement = self.axis(a[0],normal/np.linalg.norm(normal),d/np.linalg.norm(d))
                    plane = self.add(f"PLANE('',{placement})")
            plane_faces.append(self.add("ADVANCED_FACE('',("+','.join(bounds)+f"),{plane},.T.)"))
        closed = self.add("CLOSED_SHELL('',("+','.join(plane_faces)+'))')
        solid = self.add(f"MANIFOLD_SOLID_BREP('{label}',{closed})")
        rep = self.add(f"ADVANCED_BREP_SHAPE_REPRESENTATION('',({self.origin},{solid}),{self.ctx})")
        rgb = self.add("COLOUR_RGB('',"+','.join(f'{c:.5f}' for c in COLORS[group])+')')
        fill = self.add(f"FILL_AREA_STYLE_COLOUR('',{rgb})")
        area = self.add(f"FILL_AREA_STYLE('',({fill}))")
        style = self.add(f"SURFACE_STYLE_FILL_AREA({area})")
        surf = self.add(f"SURFACE_SIDE_STYLE('',({style}))")
        usage = self.add(f"SURFACE_STYLE_USAGE(.BOTH.,{surf})")
        assign = self.add(f"PRESENTATION_STYLE_ASSIGNMENT(({usage}))")
        item = self.add(f"STYLED_ITEM('',({assign}),{solid})")
        self.add(f"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({item}),{self.ctx})")
        return self.product(label,rep)

    def assemble(self, children):
        placements = [self.axis((0,0,-1.525))]+[self.axis((0,0,0)) for _ in children]
        root = self.add("SHAPE_REPRESENTATION('',("+','.join([self.origin]+placements)+f"),{self.ctx})")
        _, parent, _ = self.product('NOVA AX16 Rev06 complete assembly',root)
        for i,(name,child,rep) in enumerate([('KiCad Rev06','#5','#10')]+children):
            axis = '#11' if i==0 else self.origin
            move = self.add(f"ITEM_DEFINED_TRANSFORMATION('','',{axis},{placements[i]})")
            rel = self.add(f"(REPRESENTATION_RELATIONSHIP('','',{rep},{root})"
                           f"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION({move})SHAPE_REPRESENTATION_RELATIONSHIP())")
            usage = self.add(f"NEXT_ASSEMBLY_USAGE_OCCURRENCE('{i}','{name}','',{parent},{child},$)")
            link = self.add(f"PRODUCT_DEFINITION_SHAPE('Placement','',{usage})")
            self.add(f"CONTEXT_DEPENDENT_SHAPE_REPRESENTATION({rel},{link})")

    def write(self, file):
        header = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('Mechanical review'),'2;1');\n"
                  f"FILE_NAME('{file.name}','2026-12-16T00:00:00',('NOVA'),('NOVA'),"
                  "'Python AP214','NOVA AX16','Review only');\n"
                  "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n")
        file.write_text(header+'\n'.join(self.rows)+'\nENDSEC;\nEND-ISO-10303-21;\n',encoding='ascii')


def glb(parts, meshes):
    """One glTF node per solid. Exploded translations are in Y-up mm."""
    doc = dict(asset=dict(version='2.0',generator='NOVA AX16 mechanical review'),
               scene=0,scenes=[dict(nodes=list(range(len(parts))))],
               nodes=[],meshes=[],materials=[],accessors=[],bufferViews=[])
    binary = bytearray()

    def accessor(a, indices=False):
        view = dict(buffer=0,byteLength=a.nbytes,byteOffset=len(binary),
                    target=34963 if indices else 34962)
        desc = dict(bufferView=len(doc['bufferViews']),componentType=5123 if indices else 5126,
                    type='SCALAR' if indices else 'VEC3',count=len(a))
        if not indices:
            desc.update(min=a.min(axis=0).tolist(),max=a.max(axis=0).tolist())
        binary.extend(a.tobytes())
        binary.extend(bytes(-len(binary)%4))
        doc['bufferViews'].append(view)
        doc['accessors'].append(desc)
        return len(doc['accessors'])-1

    for k, color in COLORS.items():
        metallic = k in ('sink','plate','bezel','steel','spring')
        doc['materials'].append(dict(name=k,pbrMetallicRoughness=dict(
            baseColorFactor=[*color,1], metallicFactor=.72 if metallic else 0, roughnessFactor=.39)))
    for i,(part,tri) in enumerate(zip(parts,meshes)):
        xyz = (tri[:,::-1][:,:,[0,2,1]] + [0,1.525,0]) / 1000
        n = np.repeat(normals(xyz).round(7),3,axis=0)
        unique, indices = np.unique(np.column_stack([xyz.reshape(-1,3),n]).astype('<f4'),
                                    axis=0,return_inverse=True)
        assert len(unique) <= 65535
        attr = dict(POSITION=accessor(unique[:,:3]),NORMAL=accessor(unique[:,3:]))
        p = dict(attributes=attr,indices=accessor(indices.ravel().astype('<u2'),True),
                 material=list(COLORS).index(part.group),mode=4)
        doc['meshes'].append(dict(name=part.label,primitives=[p]))
        doc['nodes'].append(dict(name=part.label,mesh=i,extras=dict(
            group=part.group,explodeMm=part.travel)))
    doc['buffers'] = [dict(byteLength=len(binary))]
    text = json.dumps(doc,separators=(',',':')).encode()
    text += b' '*(-len(text)%4)
    return (struct.pack('<4sIII4s',b'glTF',2,28+len(text)+len(binary),len(text),b'JSON')+
            text+struct.pack('<I4s',len(binary),b'BIN\0')+binary)


def export(parts):
    names = dict(sink='heatsink',plate='backplate',bezel='bracket_hhhl')
    master = Step(True)
    children, meshes = [], []
    for part in parts:
        faces = shell(part)
        mesh = tessellate(faces,part)
        meshes.append(mesh)
        children.append(master.component(part.label,faces,part.group))
        if part.group in names:
            path = OUT/(names[part.group]+'_rev06.step')
            file = Step(False)
            file.component(part.label,faces,part.group)
            file.write(path)
            stl(path.with_suffix('.stl'),mesh)
    master.assemble(children)
    master.write(OUT/'nova_ax16_full_assembly_rev06.step')
    payload = glb(parts,meshes)
    name = 'nova_ax16_mech_rev06.glb'
    (MODELS/name).write_bytes(payload)
    (OUT/name).write_bytes(payload)
    return meshes


def interval_gap(a, b, c, d):
    return max(a-d, c-b, 0.)


def body_distance(body, layer, axes):
    """Distance between orthogonal prism and a package's rectangular envelope.
    For vertical bends only, bound an NPTH annulus by its outer rectangle.
    Vertical bends are wholly outside the board. The positive X bound is
    conservative even there. The drilled solid is checked exactly below."""
    low, high = body.bounds()
    k = layer.axis
    a, b = (k+1)%3, (k+2)%3
    poly = body.poly if k==2 else box(low[a], low[b], high[a], high[b])
    w = interval_gap(low[k],high[k],layer.lo,layer.hi)
    p = layer.poly
    d = p.distance(poly)
    if d < 1e-8:
        if w < 1e-8 and min(high[k],layer.hi)-max(low[k],layer.lo) > 1e-8:
            if p.intersection(poly).area > 1e-8:
                return -1.
        if w > 1e-8:
            axes[k] = min(w,axes[k])
    elif w < 1e-8 and not body.name.startswith('H'):
        # Directional gap = translation to contact along a single axis.
        # Clip the metal by the package span on the other coordinate.
        x0,y0,x1,y1 = poly.bounds
        for i, stripe in [(a,box(-200,y0,200,y1)), (b,box(x0,-200,x1,200))]:
            if p.intersects(stripe):
                axes[i] = min(axes[i],poly.distance(p & stripe))
    return math.hypot(w,d)


def intersect(a, b):
    # All non-horizontal sheet sections lie on the exterior side of X=0.
    # If their AABBs are disjoint, no common sweep axis is needed.
    a0,a1 = a.bounds()
    b0,b1 = b.bounds()
    if any(min(u,v)-max(x,y) <= 1e-8 for x,y,u,v in zip(a0,b0,a1,b1)):
        return False
    if a.axis != b.axis:
        raise ValueError(('Unresolved orthogonal overlap',a.name,b.name))
    return (a.poly & b.poly).area > 1e-8


def mass(parts, features, pcb, thick):
    weights = defaultdict(lambda: np.zeros(4))

    def add(key,s,rho):
        m = s.poly.area * (s.hi-s.lo) * rho*.001
        c = s.poly.centroid
        xyz = lift(s.axis,c.x,c.y,(s.lo+s.hi)/2)
        weights[key] += np.array([1,*xyz])*m

    for p in parts:
        for zone in p.layers:
            add(p.group,zone,DENSITY[p.group])
    add('PCB', Zone('board',pcb,-thick,0), 2.55)
    for p in features.values():
        if p.ref.startswith('H') or p.ref=='J1':
            continue
        rho = (.55 if p.ref.startswith('J') else 4.0 if p.ref.startswith(('C','L')) else 1.9)
        add('packages',p.zones[0],rho)
    total = sum(weights.values())
    return dict(total_g=round(float(total[0]),3),
                centroid_XYZ_mm=np.round(total[1:]/total[0],3).tolist(),
                group_g={k: round(float(v[0]),3) for k,v in weights.items()},
                effective_density_g_cm3={**DENSITY, 'PCB':2.55,'connectors':.55,
                                         'C_L':4.,'other_packages':1.9},
                method='Solid sections. Effective box densities for packages (DNI included) and spring stacks. No cables or optics.')


def thermal(parts,fins):
    """Screening only. Bulk-air rise is referenced to inlet air."""
    tim = next(p.layers[0] for p in parts if p.label=='TIM U1')
    ht = (TIP-DECK)*.001
    area = tim.poly.area*1e-6
    k_al, k_pad = 200., 12.5
    theta_jc = .12
    theta_tim = (tim.hi-tim.lo)*.001/(area*k_pad)
    theta_base = (DECK-tim.hi)*.001/(area*k_al)
    side_area = sum(p.length for p in fins)*ht*.001
    top = sum(p.area for p in fins)*1e-6
    core, other, inlet = 204., 20., 45.
    rows = []
    for speed,h in [(3.,58.),(6.,100.),(9.,135.)]:
        # Straight rectangular fins with adiabatic-tip efficiency.
        mL = math.sqrt(2*h/(k_al*FIN_T*.001))*ht
        efficiency = math.tanh(mL)/mL
        theta_fin = 1/(h*efficiency*(side_area+top))
        flow = speed*(len(fins)-1)*(FIN_PITCH-FIN_T)*.001*ht
        theta_air = 1/(2*1.1*1005.*flow)
        total = theta_jc+theta_tim+theta_base+theta_fin+theta_air
        tj = inlet+core*total+other*(theta_air+theta_fin)
        rows.append(dict(channel_m_s=speed, assumed_h_W_m2K=h,
                         fin_efficiency=round(efficiency,4), volume_flow_m3_s=round(flow,6),
                         fin_K_W=round(theta_fin,5), mean_air_rise_K_W=round(theta_air,5),
                         total_K_W=round(total,5), junction_C=round(tj,2),
                         passes_assumed_100C=tj<=100))
    # A separate 204 W total-sink design point. Preserve the original
    # hot inlet / 204 W core stress sweep, including all failing rows.
    design = dict(inlet_C=25., channel_m_s=9., core_W=160., other_to_sink_W=44.,
                  junction_C=round(25.+160.*total+44.*(theta_air+theta_fin),2))
    return dict(design_case=design,status='HOLD / assumed convection. Wind tunnel, CFD and real power limits required.',
                core_stress_W=core,other_to_sink_W=other,inlet_C=inlet,
                nominal=rows[1],sweep=rows, junction_case_K_W=theta_jc,
                tim_K_W=round(theta_tim,5), through_base_K_W=round(theta_base,5),
                tim_area_mm2=round(tim.poly.area,3), fin_area_m2=round(side_area+top,6),
                k_TIM_W_mK=k_pad,k_Al_W_mK=k_al,air_density_kg_m3=1.1,air_cp_J_kgK=1005,
                model='Tj = Tin + Pcore*(Rjc + tTIM/kA + tAl/kA) + (Pcore+Pother)*(1/hAeff + 1/(2*rho*cp*Q)).',
                exclusions='No 3D spreading, extra contact resistance, bypass, pressure drop, rear heat credit or transient. Stress case is not a permitted operating point.')


def audit(f, outline, thick, parts, windows, fins, write=True):
    names = dict(sink='heatsink',plate='backplate',bezel='bracket')
    minima, contacts, refs, collisions = {}, [], {}, []
    layers = [(p,s) for p in parts for s in p.layers]
    board = Zone('PCB',outline,-thick,0)
    for i,(p,s) in enumerate(layers):
        if intersect(board,s):
            collisions.append(['PCB',p.label,s.name])
        for q,t in layers[:i]:
            if p is not q and intersect(t,s):
                collisions.append([p.label,s.name,q.label,t.name])
    # Sweep all 524 references against all structure layers, including the
    # 164 individual J1 contacts and through-hole solder tail reservations.
    def record(key, d, body, layer):
        if key not in minima or d < minima[key]['mm']-1e-6:
            minima[key] = dict(mm=round(d,6),feature=body.name,zone=layer.name)

    for ref,feature in f.items():
        closest = {k:float('inf') for k in names.values()}
        for body in feature.zones:
            for p,s in layers:
                if p.group not in names:
                    if intersect(body,s):
                        collisions.append([ref,body.name,p.label,s.name])
                    if p.group in ('tim','rear_pad') and min(abs(body.hi-s.lo),abs(s.hi-body.lo)) < 1e-7:
                        if (s.poly & body.poly).area > 1e-8:
                            contacts.append([ref,p.label])
                    continue
                group = names[p.group]
                axes = [math.inf]*3
                d = body_distance(body,s,axes)
                if d < 0:
                    collisions.append([ref,body.name,p.label,s.name])
                closest[group] = min(closest[group],d)
                if not ref.startswith('H'):
                    record(group,d,body,s)
                    record('all_except_mount_annuli',d,body,s)
                    for k,value in zip('XYZ',axes):
                        if math.isfinite(value):
                            record(k,value,body,s)
                else:
                    record('mount_to_metal',d,body,s)
        refs[ref] = dict(side=feature.side,anchor_mm=feature.anchor,model=feature.model,
                         height_mm=round(feature.height,5),
                         XY_bounds_mm=[round(v,5) for v in union_all([s.poly for s in feature.zones]).bounds],
                         gap_mm={k:round(v,6) for k,v in closest.items()})
    required = {p.label for p in parts if p.group in ('tim','rear_pad')}
    assert required == {row[1] for row in contacts}
    throats = {}
    for r,win in zip(('J2','J3'),windows):
        cage = f[r].zones[0]
        _,y0,_,y1 = cage.poly.bounds
        throat = box(y0,cage.lo,y1,cage.hi)
        assert win.contains(throat)
        a,b,c,d = win.bounds
        throats[r] = dict(opening_YZ_mm=[round(x,4) for x in win.bounds],
                          y_margin_mm=round(min(y0-a,c-y1),4),
                          z_margin_mm=round(min(cage.lo-b,d-cage.hi),4))
    lo = min(s.bounds()[0][2] for _,s in layers)
    hi = max(s.bounds()[1][2] for _,s in layers)
    report = dict(revision='0.6',board_sha256=SHA,production_ready=False,
                  status='HOLD / nominal mechanical screening only',
                  frame='mm, KiCad X right Y down. Z=0 finished front, rear=-1.570. CAD Y is negated.',
                  sources={'KiCad_mesh':hashlib.sha256(BOARD_MESH.read_bytes()).hexdigest(),
                           'placement':'519 GLB accessor bounds with PCB anchor cross-check. Include 0.04 seat lift. 70 simplified bodies.',
                           'exceptions':'H1-H4 are drilled annuli, J1 has 164 contacts. Reserve 38 rear leads 1.80 high, width and depth +0.30.'},
                  method='AABB and polygon prism separation. Positive common volume is a collision. TIM touches and flush joints allowed. Structure vs structure and PCB checked separately.',
                  limits='No supplier tolerances, preload, board bow, mating stroke, flex, thread roots or chassis geometry. Packages vs one another are outside this audit.',
                  footprint_count=len(f),placements=dict(Counter(p.side for p in f.values())),
                  primary_pairs=len(f)*len(names),structure_layers=len(layers),
                  collision_count=len(collisions),collisions=collisions,
                  minimum_clearance_mm=minima,
                  gap_definition='XYZ are directed translation-to-touch minima where the other two axes overlap, excluding H annuli. Positive 3D distances combine in-plane and normal gaps. Mount hardware and pads excluded from minima.',
                  screw_to_drill_nominal_radial_mm=.13,
                  projected_port_fit=throats,TIM_contacts=contacts,
                  envelope_mm=dict(front=hi,rear=round(-lo-thick,4),single=14.47,
                                   double_screen=34.79,rear_limit=2.67,
                                   remaining_rear=round(2.67+lo+thick,4)),
                  mass=mass(parts,f,outline,thick),thermal=thermal(parts,fins),references=refs)
    if write:
        payload = (json.dumps(report,ensure_ascii=False,indent=2)+'\n').encode()
        for folder in (ROOT/'audit', OUT.parent/'verification'):
            (folder/'mechanical_clearance_rev06.json').write_bytes(payload)
    if collisions or -lo-thick > 2.67 or hi>34.79:
        raise ValueError(('Assembly interference or envelope violation',collisions[:10]))
    return report


def embed():
    viewer = ROOT / 'docs/viewer3d.html'
    html = viewer.read_text(encoding='utf-8')
    marker = 'id="mech-glb">'
    i = html.index(marker)+len(marker)
    j = html.index('</script>',i)
    payload = (MODELS/'nova_ax16_mech_rev06.glb').read_bytes()
    encoded = base64.b64encode(gzip.compress(payload,compresslevel=9,mtime=0)).decode()
    viewer.write_text(html[:i]+encoded+html[j:],encoding='utf-8')


# Vector engineering drawings. Coordinates on the sheet are millimetres.
INK, TEAL, GRID = '#112A40', '#006D79', '#8195A8'
LIGHT, AMBER = '#E8F1F5', '#9A480A'


class Sheet:
    def __init__(self,path):
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.lib.units import mm
        self.c = Canvas(str(path),pagesize=(420*mm,297*mm),invariant=1,pageCompression=0)
        self.c.setAuthor('NOVA AX16')
        self.c.setTitle(path.stem)
        self.mm = mm

    def line(self,x,y,u,v,color=INK,w=.25,dashed=False):
        c = self.c
        c.setStrokeColor(color)
        c.setLineWidth(w)
        c.setDash([2,1] if dashed else [])
        c.line(x,y,u,v)

    def text(self,x,y,text,size=3.,color=INK,bold=False,align='left',angle=0):
        c = self.c
        c.saveState()
        c.translate(x,y)
        c.rotate(angle)
        font = 'Helvetica-Bold' if bold else 'Helvetica'
        c.setFillColor(color)
        c.setFont(font,size)
        width = c.stringWidth(text,font,size)
        dx = {'center':-.5,'right':-1.,'left':0.}[align]*width
        assert angle or (x+dx>=6 and x+dx+width<=414), (x,y,text)
        c.drawString(dx,0,text)
        c.restoreState()

    def shape(self,p,transform,fill=LIGHT,color=INK,w=.28):
        c = self.c
        c.setLineWidth(w)
        c.setStrokeColor(color)
        c.setDash([])
        if fill:
            c.setFillColor(fill)
        for poly in polygons(p):
            path = c.beginPath()
            for ring in loops(poly):
                path.moveTo(*transform(*ring[0]))
                for pt in ring[1:]:
                    path.lineTo(*transform(*pt))
                path.close()
            c.drawPath(path,stroke=1,fill=int(bool(fill)),fillMode=0)

    def title(self,name,code,scale,number):
        c = self.c
        c.scale(self.mm,self.mm)
        c.setLineWidth(.35)
        c.setStrokeColor(INK)
        c.rect(8,8,404,281)
        self.line(8,268,412,268)
        self.text(15,276,'NOVA   /   AX16',5,TEAL,True)
        self.text(71,275.5,name,6,INK,True)
        self.text(404,276,'DESIGN REVIEW    /    FAB HOLD',3.5,AMBER,True,'right')
        self.line(8,31,412,31)
        for x in (165,254,325,376):
            self.line(x,8,x,31)
        for a,k,v in [(15,'PROJECT     /     PCIE GEN5 x16',name),(172,'DRAWING NO.',code),
                      (261,'FORMAT    /    UNITS','A3    /    mm    /    '+scale),
                      (332,'REVISION','0.6   /   2026-12-16'), (383,'SHEET',number)]:
            self.text(a,23.5,k,2.65,TEAL,True)
            self.text(a,14.5,v,3.9,INK,True)

    def table(self,x,y,w,title,rows,pitch=7.3):
        self.text(x,y,title,3.65,TEAL,True)
        self.line(x,y-2.8,x+w,y-2.8,TEAL,.45)
        for i,(a,b) in enumerate(rows):
            j = y-2.8-(i+1)*pitch
            self.text(x,j+2.1,a,2.95,INK,True)
            self.text(x+37,j+2.1,b,2.95)
            self.line(x,j,x+w,j,GRID,.13)

    def dim(self,x,u,origin,y,text,vertical=False):
        # Coordinates are swapped for a vertical dimension.
        def pt(a,b):
            return (b,a) if vertical else (a,b)
        for k,factor in ((x,1),(u,-1)):
            self.line(*pt(k,origin),*pt(k,y+(1 if y>origin else -1)*1.5),TEAL,.16)
            for h in (-.53,.53):
                self.line(*pt(k,y),*pt(k+2.1*factor,y+h),TEAL,.22)
        self.line(*pt(x,y),*pt(u,y),TEAL,.2)
        c = (x+u)/2
        self.text(*pt(c,y+(-1.35 if vertical else 1.35)),text,3.1,TEAL,True,'center',
                  90 if vertical else 0)

    def finish(self):
        self.c.showPage()


def drawings(parts, f, outline, thick, report, openings, fins):
    bezel, cooler, plate = [next(p for p in parts if p.group==key)
                             for key in ('bezel','sink','plate')]
    s = Sheet(OUT/'BRACKET_DRAWING_rev06.pdf')
    s.title('B01    /    Low-profile I/O bracket','AX16-M-061','3:1','1 / 1')
    s.text(18,257,'A    /    OUTSIDE FACE      +Y RIGHT     +Z UP',3.6,TEAL,True)
    # Outside face with both sheet bends and recessed lands in projection.
    face = lambda y,z: (30+3*y,174+3*z)
    s.shape(bezel.layers[0].poly,face)
    s.shape(box(.21,-4.05,1.81,14.37),face)
    for k,win in enumerate(openings):
        s.shape(win.buffer(.55,join_style='mitre'),face,None,TEAL,.19)
        x,y = face(win.centroid.x,win.centroid.y)
        s.text(x,y+2,'J'+str(k+2),4.8,INK,True,'center')
        s.line(x-33,y,x+33,y,GRID,.16,True)
        s.line(x,y-18,x,y+18,GRID,.16,True)
    s.dim(30.63,268.23,217.11,245,'79.20 ±0.20')
    s.dim(90.9,159.3,203,232,'22.80 ±0.10')
    s.dim(161.85,217.11,30.63,20,'18.42',True)
    s.dim(60.9,120.9,172.755,151,'20.00 ±0.10')
    s.dim(172.755,203.205,189.3,203,'10.15 ±0.10',True)
    s.text(146,150,'2x   R0.28 MAX     /     EMI LAND ON INSIDE FACE',3.1,TEAL,True)
    s.text(18,134,'B    /    FORMED PROFILE      +Y RIGHT     +X UP',3.6,TEAL,True)
    side = lambda y,x:(30+3*y,87+3*x)
    s.shape(box(1.81,-2.70,79.41,-1.90),side)
    s.shape(bezel.layers[2].poly,lambda x,y:side(y,x))
    s.shape(box(.21,-14.54,1.01,-3.50),side)
    for i in (5,7):
        s.shape(bezel.layers[i].poly,lambda x,y:side(y,x))
        y = f['H1' if i==5 else 'H2'].anchor[1]
        s.shape(box(y-3.1,-2.70,y+3.1,-1.1),side)
        s.line(*side(y-4,7.5),*side(y+4,7.5),GRID,.17,True)
    s.dim(45.15,206.85,109.5,124,'53.90 ±0.10')
    s.dim(81.3,109.5,216.15,226,'9.40',True)
    s.dim(43.38,78.9,30.63,19,'11.84',True)
    s.text(55,61,'2x M3 CLEARANCE   Ø3.40 +0.10 / 0      |      EAR WIDTH 6.20      |      STOCK 0.80 ±0.05',3.2,INK,True)
    s.text(55,50,'H1 / H2 centre Y = 5.05 / 58.95. Both contact faces at Z +0.15 after forming.',3.1)
    s.text(55,42,'Datum X = PCB edge. Inside bezel X = -1.90. Viewed in KiCad coordinates.',3.1)
    s.line(274,37,274,261,GRID,.18)
    s.text(281,257,'C    /    RETENTION EAR     4:1',3.6,TEAL,True)
    s.shape(bezel.layers[3].poly,lambda z,x:(314+4*z,259+4*x))
    s.dim(297.8,371.48,200.84,191,'18.42')
    s.text(281,182,'U-slot 4.42 wide, R2.21 end at X -9.05 / Z +9.92.',3.15)
    s.table(281,170,123,'FORMING AND INSPECTION',[
        ('Material','SUS304, 0.80 sheet. Deburr and passivate.'),
        ('Three bends','90° ±1°, inside R0.80, K = 0.40 trial.'),
        ('Bend allowance','1.76 per bend. Prove on a coupon.'),
        ('Bend axes','Y 1.81 top, Z 1.75 at H1 and H2.'),
        ('Frame','Top outside Y 0.21, Z -4.05 to +14.37.'),
        ('Toe','45° shoulders, 10.20 wide, R1.90 ends.'),
        ('Port centres','Y 20.30 / 43.10, Z 4.660. Use view A.'),
        ('EMI shoulder','0.55 land, recess 0.20 ±0.05 inside.'),
        ('Vents','15x 2.80 x 2.00, R0.95, pitch 4.00.'),
        ('First vent','Y 5.20, Z 12.11. Profile ±0.10.'),
        ('General','±0.15 unless shown. Break edges 0.10.'),
        ('Release gate','Gauge ports, chassis tabs and spring travel.')
    ],8.45)
    s.text(281,53,'Review the flat pattern and press tooling before release.',3.,AMBER,True)
    s.text(281,44,'Use formed STEP for undimensioned profiles. Do not scale.',3.)
    s.finish()
    s.c.save()

    s = Sheet(OUT/'MECH_ASSEMBLY_DRAWING_rev06.pdf')
    s.title('Complete card    /    Mechanical assembly','AX16-M-060','1:1','1 / 2')
    s.text(17,257,'A    /    FRONT PLAN     +X RIGHT     +Y DOWN',3.65,TEAL,True)
    plan = lambda x,y:(44+x,240-y)
    s.shape(outline,plan,'#D2EBF1')
    for ref in ('J2','J3','J4','J5'):
        p = f[ref].zones[0].poly
        s.shape(p,plan,'#CAD3DC')
        if ref!='J4':
            s.text(*plan(*p.centroid.coords[0]),ref,2.7,INK,True,'center')
    s.shape(cooler.layers[1].poly,plan)
    for fin in fins:
        s.shape(fin,plan,'#7396AB',INK,.12)
    for r in ['H1','H2','H3','H4']:
        s.shape(disk(*f[r].anchor,2.75),plan,'#FFDEA5')
    s.shape(box(-2.7,1.81,-1.9,79.41),plan)
    s.shape(box(-14.54,.21,-3.5,1.01),plan)
    s.shape(bezel.layers[2].poly,plan)
    for i in (5,7):
        _,v = f['H1' if i==5 else 'H2'].anchor
        s.shape(box(-1.90,v-3.10,4.1,v+3.10),plan)
    s.dim(44,211.65,240,247,'PCB   167.65')
    s.dim(171.1,240,44,20,'68.90',True)
    s.dim(29.46,211.65,160.6,150,'182.19   OVERALL')
    s.text(17,135,'B    /    LONG EDGE     +X RIGHT     +Z UP',3.65,TEAL,True)
    xz = lambda x,z:(44+x,84+z)
    yz = lambda y,z:(269+y,84+z)
    s.shape(box(0,-thick,167.65,0),xz,'#1F788C')
    s.shape(box(4.1,-4.11,167,-3.27),xz)
    s.shape(box(0,0,44,9.32),xz,'#CAD3DC')
    s.shape(box(-2.7,-4.05,-1.9,14.37),xz)
    s.shape(box(-14.54,-4.05,-2.7,14.37),xz)
    s.shape(box(-1.9,.15,4.1,.95),xz)
    for ref in ('J4','J5'):
        p = f[ref].zones[0]
        x0,_,x1,_ = p.poly.bounds
        s.shape(box(x0,0,x1,p.hi),xz,'#CAD3DC')
    for zone in cooler.layers:
        if zone.name.endswith(('boss','post')):
            a,b = zone.bounds()
            s.shape(box(a[0],a[2],b[0],b[2]),xz)
    s.shape(box(4.1,BASE,167,DECK),xz)
    s.shape(box(47,DECK,158,TIP),xz,'#ACC0CF')
    for p in parts:
        if p.group in ('steel','tim'):
            for section in p.layers:
                a,b = section.bounds()
                s.shape(box(a[0],a[2],b[0],b[2]),xz,'#FFD895' if p.group=='steel' else '#4FD4B6')
    s.dim(79.89,116,211.65,221,'36.11',True)
    s.text(243,135,'C    /    I/O END     +Y RIGHT     +Z UP',3.65,TEAL,True)
    for p in fins:
        s.shape(box(p.bounds[1],DECK,p.bounds[3],TIP),yz,'#94AFC4',INK,.17)
    s.shape(box(.65,BASE,62.3,DECK),yz)
    s.shape(box(0,-thick,68.9,0),yz,'#1F788C')
    for r in ('J2','J3'):
        p = f[r].zones[0]
        _,y0,_,y1 = p.poly.bounds
        s.shape(box(y0,0,y1,p.hi),yz,'#51707D')
        s.shape(box(y0+.6,.60,y1-.6,p.hi-.60),yz,'#213B54')
    s.shape(bezel.layers[0].poly,yz,'#DFE9EF')
    for z,name in [(34.79,'Dual  34.79'), (14.47,'Single  14.47'),(-4.24,'Rear  2.67')]:
        s.line(252,84+z,359,84+z,AMBER,.25,True)
        s.text(361,84+z-.7,name,3.,AMBER,True)
    s.dim(84,116,269,249,'32.00',True)
    s.table(237,257,166,'BILL OF MATERIALS    /    COMPRESSED THICKNESS',[
        ('01    1x PCB','Rev 0.6, 20 layers, 1.57 nominal. See fab drawing.'),
        ('02    1x B01','SUS304, 0.80. Place tabs under posts H1 and H2.'),
        ('03    1x S01','Skived Al, 26 fins. Airflow from AUX toward I/O.'),
        ('04    1x P01','6061-T6. Use the rear liner in item 11.'),
        ('05    4x fastener','M3 x 0.5 custom spring screw, 12.12 grip below head.'),
        ('06    4x spring','Belleville pack, Ø6.00 OD, installed height 1.80.'),
        ('07    10x PET','Mylar washers 0.15, Ø5.80 / 3.40. Two extra at ears.'),
        ('08    1x U1 TIM','0.20, 12.5 W/mK, 30 Shore 00. Check dielectric.'),
        ('09    8x soft TIM','DDR5 4x 0.80, DrMOS 4x 0.65, target 35 Shore 00.'),
        ('10    3x rear TIM','1x 0.96 core, 2x 0.31 VRM. Target 25 Shore 00.'),
        ('11    1x PET','0.10 continuous Mylar liner, trimmed to P01 apertures.')
    ],8.25)
    s.line(16,70,404,70,GRID,.2)
    s.text(17,60,'ASSEMBLY NOTES',3.65,TEAL,True)
    s.text(17,51,'M3 shanks and springs shown by envelopes. Validate blind thread engagement, preload, pad pressure and card bow.',3.05)
    s.text(17,42,'Seat four insulated stacks evenly. Verify solder tail height, cage engagement and AUX latch access in the target chassis.',3.05)
    s.text(243,60,'CEM SCREEN    /    DUAL-SLOT TARGET',3.65,TEAL,True)
    s.text(243,51,'Rear 2.54, nominal headroom 0.13. Front 32.00 exceeds single slot.',3.1)
    s.text(243,42,'Review envelope only. Check local height restrictions and host drawings.',3.1)
    s.finish()

    s.title('S01 + P01    /    CNC profiles and seats','AX16-M-060','1:1','2 / 2')
    s.text(17,257,'D    /    S01 UNDERSIDE     THROUGH-VIEW FROM FRONT',3.55,TEAL,True)
    plan = lambda x,y:(29+x,236-y)
    s.shape(cooler.layers[0].poly,plan)
    for b in cooler.layers[3:]:
        s.shape(b.poly,plan,'#8BCFC5' if 'boss' in b.name else '#FDD391')
        if 'boss' in b.name:
            x,y = plan(*b.poly.centroid.coords[0])
            s.text(x,y-.68,b.name.split()[0],2.12,INK,True,'center')
    s.dim(33.1,196,236,244,'162.90')
    s.dim(173.7,235.35,33.1,23,'61.65',True)
    s.text(29,164,'4x L pockets to Z 5.00. 26 fins, 0.80 thick on 2.15 pitch. First centre Y 2.20.',3.)
    s.text(29,156,'Tip Z 32.00. Fin starts X 47.00, ends X 112.00 (first 6) or 158.00 (last 20).',3.)
    s.text(17,138,'E    /    P01 REAR LINER AND THERMAL PAD ZONES',3.55,TEAL,True)
    plan = lambda x,y:(29+x,123-y)
    s.shape(plate.layers[0].poly,plan)
    for b in plate.layers[1:]:
        s.shape(b.poly,plan,'#FDD391')
    for p in parts:
        if p.group == 'rear_pad':
            s.shape(p.layers[0].poly,plan,'#8BCFC5')
    s.text(29,51,'Through relief around high rear packages, cage stakes, JTAG and AUX tails.',3.)
    s.text(29,42,'Coordinates use the PCB datum. Z 0.00 front, -1.57 rear. Import STEP with CAD Y negated.',3.)
    s.line(214,37,214,262,GRID,.2)
    s.table(223,257,180,'S01    /    MACHINE FROM SKIVED STOCK     Al 1050',[
        ('Main deck','Z 3.20 to 7.20. Machine all contact seats from the same datum.'),
        ('U1 face','16.20 square at (84.00, 33.00), Z 2.28. TIM 15.90 square.'),
        ('U2 to U5','8.10 x 10.70 at Y 8.40, Z 2.03. TIM 7.80 x 10.40.'),
        ('DDR5 X','63.40 / 75.40 / 93.40 / 105.40, in reference order.'),
        ('U11 to U14','5.40 square at X 148.10, Z 1.74. TIM 5.10 square.'),
        ('DrMOS Y','17.00 / 28.00 / 39.00 / 50.00. L centres at X 139.90.'),
        ('L1 to L4 relief','8.95 square R0.60. Depth 1.80, leave 2.20 roof.'),
        ('4x posts','Ø5.80, drill Ø3.40 THRU. H1/2 end Z 1.10, H3/4 end Z 0.15.'),
        ('Seat finish','Ra 1.6 µm, flatness 0.03. Seat Z ±0.03. Mask seats for finish.')
    ],9.1)
    s.table(223,157,180,'P01    /    6061-T6     |     SHARED MOUNT COORDINATES',[
        ('Plate section','0.84 web. Inner Z -3.27, outer Z -4.11. Web thickness ±0.04.'),
        ('4x bosses','Ø5.80 to Z -1.72. M3 x 0.5 blind. Model shows major diameter.'),
        ('Thread study','1.55 available, 1.40 nominal engagement. Verify pull-out.'),
        ('H1 / H2 centres','X 7.50, Y 5.05 / 58.95. Retain 53.90 pitch.'),
        ('H3 / H4 centres','X 163.65, Y 4.00 / 56.58. Position Ø0.08 to PCB datums.'),
        ('Pad footprints','Core 21 x 21. A 6.70 x 40.80. B 6.50 x 41.30.'),
        ('Pad centres','(84, 33) / (132.55, 34.50) / (155.85, 34.25).'),
        ('Profile','Undimensioned contours per STEP. ±0.10 general. Deburr.'),
        ('Open tooling','Resolve inside radii, relief cutters and thread runout before CAM.')
    ],9.1)
    s.text(223,51,'Both views share +X right, +Y down. Do not scale. All dimensions in mm.',3.,TEAL,True)
    s.text(223,42,'Confirm spring force and total stack tolerance before releasing hardware.',3.,AMBER,True)
    s.finish()
    s.c.save()


def board_triangles(data):
    """Read exact indexed PCB triangles for the offline 4K illustration."""
    doc, blob = data

    def array(index):
        acc = doc['accessors'][index]
        view = doc['bufferViews'][acc['bufferView']]
        offset = view.get('byteOffset',0)+acc.get('byteOffset',0)
        if acc['componentType'] == 5123:
            return np.frombuffer(blob,'<u2',acc['count'],offset).reshape(-1,3)
        assert acc['componentType']==5126 and view.get('byteStride',12)==12
        return np.frombuffer(blob,'<f4',acc['count']*3,offset).reshape(-1,3)

    for ref,meshes,rot,t in placements(doc):
        for mesh in meshes:
            for prim in mesh['primitives']:
                points = array(prim['attributes']['POSITION'])
                rgb = doc['materials'][prim['material']]['pbrMetallicRoughness']['baseColorFactor'][:3]
                if mesh['name'].endswith('_pad'):
                    rgb = (1.,.50,.06)
                elif mesh['name'].endswith('_PCB'):
                    rgb = (.005,.108,.545)
                elif ref in ('J2','J3') and min(rgb)>.2:
                    rgb = (.56,.63,.72)
                xyz = (np.einsum('ij,kj->ik',points.astype(float)*1000,rot) + t)[:,[0,2,1]]-[0,0,1.525]
                yield xyz[array(prim['indices'])], rgb


def raster(points, width, height):
    """Scan-convert triangles with barycentric depth. Work in scanline chunks
    so micron-sized pads and full-length fins share the same depth buffer."""
    x,y,z = points.transpose(2,1,0)
    det = (x[1]-x[0])*(y[2]-y[0])-(x[2]-x[0])*(y[1]-y[0])
    ids = np.where(abs(det)>1e-5)[0]
    x,y,z,det = x[:,ids],y[:,ids],z[:,ids],det[ids]
    dx = ((z[1]-z[0])*(y[2]-y[0])-(z[2]-z[0])*(y[1]-y[0]))/det
    dy = ((x[1]-x[0])*(z[2]-z[0])-(x[2]-x[0])*(z[1]-z[0]))/det
    base = z[0]-dx*x[0]-dy*y[0]
    low = np.clip(np.ceil(y.min(0)).astype(int),0,height)
    high = np.clip(np.ceil(y.max(0)).astype(int),0,height)
    count = high-low
    row = np.repeat(np.arange(len(count)),count)
    v = np.arange(len(row))+np.repeat(low-np.cumsum(count)+count,count)
    left, right = np.full(len(row),width,dtype=float),np.zeros(len(row))
    for i,j in [(0,1),(1,2),(2,0)]:
        active = (y[i,row]>v)!=(y[j,row]>v)
        k = row[active]
        u = x[i,k]+(v[active]-y[i,k])*(x[j,k]-x[i,k])/(y[j,k]-y[i,k])
        left[active] = np.minimum(left[active],u)
        right[active] = np.maximum(right[active],u)
    left = np.clip(np.ceil(left).astype(int),0,width)
    lengths = np.maximum(0,np.clip(np.ceil(right).astype(int),0,width)-left)
    cumulative = np.cumsum(lengths)
    depth = np.full(width*height,-1e6,dtype=np.float32)
    owner = np.full(width*height,-1,dtype=np.int32)
    start = 0
    while start<len(row):
        end = np.searchsorted(cumulative,cumulative[start]+400000,side='right')
        sl = slice(start,end)
        n = lengths[sl]
        k = np.repeat(row[sl],n)
        u = np.arange(n.sum())+np.repeat(left[sl]-np.cumsum(n)+n,n)
        w = np.repeat(v[sl],n)
        index = w*width+u
        d = (base[k]+dx[k]*u+dy[k]*w).astype(np.float32)
        np.maximum.at(depth,index,d)
        visible = d>=depth[index]
        owner[index[visible]] = ids[k[visible]]
        start = end
    return depth.reshape(height,width),owner.reshape(height,width)


def render(parts, meshes, data, features, quality=2):
    """Orthographic, depth-buffered exploded view of the actual GLB/CAD."""
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
    from matplotlib import get_data_path
    angle, tilt = np.radians([17.,23.])
    c,s = np.cos(angle),np.sin(angle)
    a,b = np.cos(tilt),np.sin(tilt)
    camera = np.array([[c,s,0],[-b*s,b*c,-a],[-a*s,a*c,b]])
    origin = np.array([855.,1240.,0.])
    scale = 10.6

    def project(xyz):
        return np.einsum('...j,kj->...k',np.asarray(xyz),camera) * scale + origin

    def guide(xyz):
        return tuple(np.rint(project(xyz)[:2]).astype(int))

    tr, colors = [], []
    for tri,color in board_triangles(data):
        tr.append(tri)
        colors.append(np.broadcast_to(color,(len(tri),3)))
    for p,tri in zip(parts,meshes):
        move = np.array(p.travel)[[0,2,1]]
        color = COLORS[p.group]
        if p.group=='insulator' and p.label=='Mylar liner':
            color = (.092,.176,.245)
        tr.append(tri+move)
        colors.append(np.broadcast_to(color,(len(tri),3)))
    screen = project(np.concatenate(tr))
    n = normals(screen)
    n[n[:,2]<0] *= -1.
    assert np.isfinite(n).all()
    diffuse = np.clip(np.einsum('ij,j->i',n,[-.46,-.66,.59]),0.,1.)
    shine = np.clip(np.einsum('ij,j->i',n,[-.24,-.37,.897]),0.,1.)**26
    light = .16+.25*n[:,2]+.82*diffuse
    rgb = (np.concatenate(colors)*light[:,None]+.21*shine[:,None])**(1/2.2)
    depth,owner = raster(screen*quality,3840*quality,2160*quality)
    # Screen-space contact shading, metallic highlights and edge lighting.
    # Only process foreground pixels. Keep the view deterministic.
    out = np.zeros((*depth.shape,4),dtype=np.uint8)
    for j in range(0,len(depth),180):
        y,x = np.where(owner[j:j+180]>=0)
        if not len(y):
            continue
        y += j
        here = depth[y,x]
        dark = np.zeros(len(y),np.float32)
        rim = np.zeros(len(y),np.float32)
        for r in (2,7,20,42):
            for dx,dy in [(1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,-1),(-1,1),(1,-1)]:
                distance = depth[y+r*quality*dy,x+r*quality*dx]-here
                dark += ((distance>r*1.5*quality)&(distance<220*quality))*.021
                if r==2:
                    rim += (distance < -8*quality)*(.055 if dy<0 else .013)
        sweep = (x*.0042+y*.0023)/quality
        gain = (.93+.12*np.cos(sweep)+.07*np.cos(2.7*sweep))*(1-dark)
        color = (rgb[owner[y,x]]*gain[:,None]+rim[:,None])*255
        out[y,x,:3] = np.clip(color,0,255).astype(np.uint8)
        out[y,x,3] = 255
    layer = Image.fromarray(out).resize((3840,2160),Image.Resampling.LANCZOS)
    del out,owner,depth
    yy,xx = np.ogrid[:2160,:3840]
    glow = np.exp(-((xx-1640)/1420)**2-((yy-980)/1180)**2)
    background = np.array([9,17,28])+glow[:,:,None]*np.array([24,42,58])
    canvas = Image.fromarray(background.astype('uint8'))
    d = ImageDraw.Draw(canvas,'RGBA')
    for i in range(70,2890,70):
        for j in range(70,2160,70):
            d.ellipse((i-1,j-1,i+1,j+1),fill=(143,200,235,60))
    for ref in ('H1','H2','H3','H4'):
        x,y = features[ref].anchor
        u,v = guide((x,y,58.))
        _,end = guide((x,y,-56.))
        for k in range(v,end,20):
            d.line((u,k,u,k+10),fill=(174,207,229,130),width=2)
    shade = layer.getchannel('A').filter(ImageFilter.GaussianBlur(27)).point(lambda i:i*.53)
    canvas.paste((0,4,14),(5,37,3845,2197),shade)
    canvas.paste(layer,mask=layer.getchannel('A'))
    root = Path(get_data_path())/'fonts/ttf'
    def label(x,y,msg,size,color='#EAF4FF',style=''):
        font = ImageFont.truetype(str(root/('DejaVuSans'+style+'.ttf')),size)
        d.text((x,y),msg,font=font,fill=color,anchor='lt')
    mint, amber = '#64F1D7','#FFC06E'
    label(118,98,'NOVA',90,style='-Bold')
    label(429,98,'AX16',90,mint,'-Bold')
    label(126,229,'MECHANICAL ASSEMBLY     /     REV 0.6',32,'#ACBFD3','Mono')
    label(126,295,'PCIe Gen5 ×16    ·    Dual QSFP28',36)
    label(3022,118,'EXPLODED VIEW',44,mint,'-Bold')
    label(3022,198,'06 PART GROUPS     /     NTS',28,'#9EB4CA','Mono')
    anchors = [
        ((156,50,88),'05','Front cooler','26 fins   /   9 contact seats',mint),
        ((148,39,29.5),'04','Front TIM','ASIC   /   DDR5   /   DrMOS',mint),
        ((165,42,0),'03','20-layer PCB','167.65 × 68.90 × 1.57 mm',mint),
        ((157,43,-30),'02','Rear TIM','Core and VRM banks',amber),
        ((164,54,-57.5),'01','Backplate','6061-T6   /   PET liner',mint)]
    for point,no,title,detail,accent in anchors:
        x,y = guide(point)
        d.line((x,y,2945,y),fill='#7393A7',width=2)
        d.ellipse((x-8,y-8,x+8,y+8),fill=accent)
        label(2990,y-20,no,36,accent,'Mono')
        label(3078,y-23,title,45,style='-Bold')
        label(3078,y+49,detail,31,'#B6C6D6')
    x,y = guide((-45.7,14.,36.))
    d.line((x,y, x,742,122,742),fill='#7393A7',width=2)
    d.ellipse((x-8,y-8,x+8,y+8),fill=mint)
    label(122,586,'06',36,mint,'Mono')
    label(207,582,'I/O bracket',46,style='-Bold')
    label(122,662,'SUS304   /   0.80 mm',32,'#B6C6D6')
    label(122,1990,'FAB HOLD',34,amber,'-Bold')
    label(122,2052,'Engineering review only',31,'#ADC2DA')
    file = ROOT/'docs/figures/mech_exploded_rev06.png'
    canvas.save(file,compress_level=9)
    (OUT.parent/'figures'/file.name).write_bytes(file.read_bytes())


def main():
    features,outline,thick,tails,data = read_board()
    parts,windows,fins = structure(features,thick,tails)
    report = audit(features,outline,thick,parts,windows,fins)
    print('Nominal screening:',report['primary_pairs'],'pairs,',report['collision_count'],'collisions')
    print('Total estimate:',report['mass']['total_g'],'g. Nominal hot inlet:',
          report['thermal']['nominal']['junction_C'],'C. FAB HOLD.')
    meshes = export(parts)
    drawings(parts,features,outline,thick,report,windows,fins)
    embed()
    render(parts,meshes,data,features)
    print('Wrote',len(meshes),'hardware solids,',sum(map(len,meshes)),
          'triangles and 3 vector drawing sheets.')


if __name__=='__main__':
    main()
