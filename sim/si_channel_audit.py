#!/usr/bin/env python3
"""NOVA AX16 signal audit, Python >=3.9, Shapely >=2, scikit-rf >=1.9.

Run python3 sim/si_channel_audit.py from any directory for the complete
report. The SHA lock makes the deliberately board-specific reader fail
closed. All dimensions are mm except where units are explicit. This is
a reproducible screening model, without packages, connectors or a 3D EM solve.
"""
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
from scipy import constants, sparse, signal
from scipy.sparse.linalg import spsolve
import shapely as sh
import skrf as rf

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "hardware/pcie_accel_20l.kicad_pcb"
DIGEST = "bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51"
FIG = ROOT / "docs/figures"
S4P = ROOT / "sim/touchstone"
REPORT = ROOT / "audit/si_metrics.json"
C = constants.c * 1e-9  # mm/ps
BG, PANEL, GRID, TEXT, SUB = "#08111f", "#0e1d30", "#29405a", "#f1f7ff", "#adc2d9"
ICE, FIRE, GOLD, BLUE = "#48efd0", "#ff786f", "#ffcf70", "#72aaff"
plt.rcParams.update({
    "figure.facecolor": BG, "axes.facecolor": PANEL, "axes.edgecolor": GRID,
    "text.color": TEXT, "axes.labelcolor": SUB, "xtick.color": SUB, "ytick.color": SUB,
    "axes.grid": True, "axes.axisbelow": True, "grid.color": GRID, "grid.alpha": .7,
    "axes.titleweight": "bold", "axes.titlepad": 12, "font.size": 10.5,
    "legend.frameon": False, "axes.spines.top": False, "axes.spines.right": False,
    "axes.labelpad": 6, "axes.titlesize": 13, "lines.linewidth": 1.6,
})


def canvas(index, title, sub, footer):
    fig = plt.figure(figsize=(13.5, 8))
    fig.text(.05, .947, f"NOVA   /   AX16      +      20 LAYER PCB      /      SIGNAL INTEGRITY     {index:02d}",
             fontsize=10.5, weight="bold", color=ICE, family="monospace")
    fig.text(.95, .947, f"A0    /    {DIGEST[:12]}", ha="right", color=SUB, family="monospace")
    fig.text(.05, .88, title, fontsize=23, weight="bold")
    fig.text(.05, .835, sub, fontsize=11.5, color=SUB)
    fig.text(.05, .032, footer, fontsize=9.6, color=SUB)
    return fig


def save(fig, name):
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / ("si_" + name + ".png"), dpi=300)
    plt.close(fig)


def hot(point, layer, kind, severity, detail):
    return dict(x=round(point.x, 5), y=round(point.y, 5), layer=layer,
                type=kind, severity=severity, detail=detail)


@dataclass
class Track:
    net: str
    layer: str
    a: tuple
    b: tuple
    w: float

    def __post_init__(self):
        self.line = sh.LineString([self.a, self.b])
        self.mm = self.line.length


@dataclass
class Via:
    net: str
    xy: tuple
    pad: float
    drill: float
    contacts: tuple


class Plane:
    """Remove zero-width KiCad hole bridges, index disjoint voids."""
    def __init__(self, pts):
        xy = re.findall(r'\(xy ([\d.-]+) ([\d.-]+)\)', pts)
        copper = sh.Polygon(np.asarray(xy, float)).buffer(0)
        assert copper.geom_type == "Polygon" and copper.is_valid
        self.area = copper.area
        # Outside the pour includes the edge fingers.
        self.holes = [sh.box(-1, -1, 170, 70).difference(sh.Polygon(copper.exterior))]
        self.holes.extend(sh.Polygon(h) for h in copper.interiors)
        self.tree = sh.STRtree(self.holes)

    def gaps(self, line):
        for i in sorted(self.tree.query(line, predicate="intersects")):
            for part in sh.get_parts(line.intersection(self.holes[i])):
                if part.length > 1e-7:
                    yield part


# The return audit includes the auxiliary differential clocks and DDR control nets.
HS = re.compile(r"PCIE_(?:(?:TX|RX)\d+(?:_AC)?|REFCLK_100M)_[PN]|QSFP[12]_[RT]X\d_[PN]"
                r"|DDR5_.*|REF(?:156M25|125M)_[PN]")


class Board:
    def __init__(self):
        raw = BOARD.read_bytes()
        if hashlib.sha256(raw).hexdigest() != DIGEST:
            raise ValueError("This script requires the unmodified A0 PCB")
        src = raw.decode()
        header = src[:src.index("(footprint ")]
        self.nets = {i: n for i, n in re.findall(r'\(net (\d+) "([^"]*)"\)', header)}
        self.z, self.t, self.gaps, self.refs = {}, {}, {}, {}
        self.plane, self.bga, self.edges = {}, {}, []
        self.tracks, self.vias = defaultdict(list), defaultdict(list)
        z = 0.
        for k, t in re.findall(r'\(layer "([^"]+)" [^\n]*?\(thickness ([\d.]+)\)', header):
            d = float(t)
            if k.endswith(".Cu"):
                self.z[k], self.t[k] = round(z + d / 2, 8), d
            elif k.startswith("dielectric"):
                self.gaps[len(self.z)] = d
            z += d
        assert len(self.z) == 20 and math.isclose(z, 1.6)
        self.stack = list(self.z)
        self.dk, self.df = map(float, re.search(
            r'\(epsilon_r ([.\d]+)\) \(loss_tangent ([.\d]+)\)', header).groups())
        self.hs = {n for n in self.nets.values() if HS.fullmatch(n)}
        contact = defaultdict(set)
        bodies = src.split("\t(zone ")
        front = bodies[0]
        for foot in front.split("\t(footprint ")[1:]:
            if "BGA" not in foot.split('"')[1]:
                continue
            cx, cy = map(float, re.search(r'\(at ([-.\d]+) ([-.\d]+)\)', foot).groups())
            ref = re.search(r'property "Reference" "([^"]+)"', foot)[1]
            pads = []
            for line in foot.splitlines():
                if not line.startswith("\t\t(pad "):
                    continue
                x, y = map(float, re.search(r'\(at ([-.\d]+) ([-.\d]+)', line).groups())
                pt = (round(cx + x, 5), round(cy + y, 5))
                pads.append(pt)
                net = re.search(r'\(net \d+ "([^"]+)"', line)
                if net:
                    contact[net[1], pt].add("F.Cu")
            self.bga[ref] = sh.MultiPoint(pads).envelope.buffer(.4, join_style=2)
        for a, b, w, k, i in re.findall(
                r'\(segment \(start (.*?)\) \(end (.*?)\) \(width (.*?)\) \(layer "(.*?)"\) \(net (\d+)\)', front):
            n = self.nets[i]
            tr = Track(n, k, tuple(map(float, a.split())), tuple(map(float, b.split())), float(w))
            self.tracks[n].append(tr)
            for pt in (tr.a, tr.b):
                contact[n, pt].add(k)
        for xy, pad, drill, i in re.findall(
                r'\(via \(at (.*?)\) \(size (.*?)\) \(drill (.*?)\) \(layers "F.Cu" "B.Cu"\) \(net (\d+)\)', front):
            n, pt = self.nets[i], tuple(map(float, xy.split()))
            layers = tuple(sorted(contact[n, pt], key=self.stack.index)) if n in self.hs else ()
            self.vias[n].append(Via(n, pt, float(pad), float(drill), layers))
        for a, b in re.findall(r'\(gr_line \(start (.*?)\) \(end (.*?)\).*?\(layer "Edge.Cuts"\)', front):
            self.edges.append([tuple(map(float, s.split())) for s in [a, b]])
        cache = {}
        for block in bodies[1:]:
            name, layer = re.search(r'\(net_name "(.*?)"\) \(layer "(.*?)"\)', block).groups()
            if not layer.startswith("In"):
                continue
            if name == "GND":
                self.clearance = float(re.search(r'clearance ([.\d]+)', block)[1])
            pts = block.split("(filled_polygon")[1].split("(pts")[1].split("\n\t\t\t)")[0]
            if pts not in cache:
                cache[pts] = Plane(pts)
            self.plane[layer] = cache[pts]
            self.refs[layer] = name
        self.gnd = [k for k, net in self.refs.items() if net == "GND"]
        self.ref = {k: next(r for r in self.gnd if abs(self.stack.index(r)-i) == 1)
                    for i, k in enumerate(self.stack) if k not in self.plane}
        self.high_tracks = [tr for n, ts in self.tracks.items() if n in self.hs for tr in ts]
        self.high_vias = [v for n, vs in self.vias.items() if n in self.hs for v in vs]
        self.counts = dict(segments=sum(map(len, self.tracks.values())), vias=sum(map(len, self.vias.values())),
                           hs_segments=len(self.high_tracks), hs_vias=len(self.high_vias),
                           gnd_vias=len(self.vias["GND"]))
        assert self.counts["segments"] == 7580 and self.counts["vias"] == 1990
        assert len(self.refs) == 10 and len(self.bga) == 5
        assert all(len(v.contacts) == 2 for v in self.high_vias)
        assert {tr.w for tr in self.high_tracks} == {.2}

    def span(self, v):
        return self.z[v.contacts[-1]] - self.z[v.contacts[0]]

    def sections(self, layer):
        i = self.stack.index(layer)
        return (self.t[layer], self.gaps.get(i, 0), self.gaps.get(i+1, 0))

    def material(self, layer, w=.2):
        if layer not in ("F.Cu", "B.Cu"):
            return self.dk
        # Quasi-static, uncoated microstrip. Layer thicknesses come from setup.
        h = max(self.sections(layer)[1:])
        return (self.dk + 1)/2 + (self.dk - 1)/(2*math.sqrt(1+12*h/w))

    def leg(self, net):
        nets = [net]
        if net.startswith("PCIE_TX"):
            nets.insert(0, net[:-2] + "_AC" + net[-2:])
        tracks = [tr for n in nets for tr in self.tracks[n]]
        via = [v for n in nets for v in self.vias[n]]
        by_layer = Counter()
        for tr in tracks:
            by_layer[tr.layer] += tr.mm
        trace = sum(by_layer.values())
        active = sum(self.span(v) for v in via)
        ps = sum(tr.mm * math.sqrt(self.material(tr.layer, tr.w))/C for tr in tracks)
        taps = []
        if net.startswith(("DDR5_CA", "DDR5_CK")):
            # Only the source and selected destination barrels are in series.
            start = next(v for v in via if v.xy == tracks[0].a)
            length = 0.
            for tr in tracks:
                length += tr.mm
                for v in via:
                    if v.xy == tr.b:
                        mm = length + self.span(start) + self.span(v)
                        ps_tap = (length*math.sqrt(self.material(tr.layer)) +
                                  (mm-length)*math.sqrt(self.dk))/C
                        taps.append(dict(x=v.xy[0], y=v.xy[1], path_mm=mm, flight_ps=ps_tap))
            assert len(taps) == 4
        return dict(nets=nets, segment_count=len(tracks), via_count=len(via), by_layer_mm=dict(by_layer),
                    trace_mm=trace, barrel_mm=active, total_mm=trace + active,
                    path_mm=taps[-1]["path_mm"] if taps else trace + active,
                    flight_ps=taps[-1]["flight_ps"] if taps else ps + active*math.sqrt(self.dk)/C,
                    **({"taps": taps} if taps else {}))

    def pair(self, stem):
        p, n = (self.leg(stem+"_"+k) for k in "PN")
        return dict(name=stem, p=p, n=n, mean_mm=(p["path_mm"]+n["path_mm"])/2,
                    via_count=p["via_count"] + n["via_count"],
                    flight_ps=(p["flight_ps"]+n["flight_ps"])/2,
                    skew_ps=abs(p["flight_ps"]-n["flight_ps"]))

    def timing(self):
        def pairs(regex):
            return [self.pair(n[:-2]) for n in sorted(self.hs) if re.fullmatch(regex, n)]

        pci = pairs(r"PCIE_(?:[RT]X\d+|REFCLK_100M)_P")
        qs = pairs(r"QSFP[12]_[RT]X\d_P")
        dq = [self.leg(f"DDR5_DQ{i}") for i in range(32)]
        ds = pairs(r"DDR5_DQS\d_P")
        ca = [self.leg(f"DDR5_CA{i}") for i in range(14)]
        ck = self.pair("DDR5_CK")
        assert (len(pci), len(qs), len(ds)) == (33, 16, 4)
        groups = {}
        for group in ("PCIE_RX", "PCIE_TX", "QSFP1_TX", "QSFP1_RX", "QSFP2_TX", "QSFP2_RX"):
            lanes = [p for p in pci+qs if p["name"].startswith(group)]
            groups[group] = summary([p["flight_ps"] for p in lanes])
        for i, strobe in enumerate(ds):
            byte = dq[i*8:i*8+8]
            for d in byte:
                d["dq_minus_dqs_ps"] = d["flight_ps"] - strobe["flight_ps"]
            groups[f"byte{i}"] = summary([d["flight_ps"] for d in byte]+[strobe["flight_ps"]])
        for i in range(4):
            groups[f"CA_tap{i+1}"] = summary([c["taps"][i]["flight_ps"] for c in ca])
        for p in pci+qs+ds:
            if abs(p["skew_ps"]) < 1e-9:
                p["skew_ps"] = 0.
        for i, ca_lane in enumerate(ca):
            for j, tap in enumerate(ca_lane["taps"]):
                tap["ca_minus_ck_ps"] = tap["flight_ps"]-sum(
                    ck[k]["taps"][j]["flight_ps"] for k in ("p","n"))/2
        return dict(pcie=pci, qsfp28=qs, ddr5=dict(dq=dq, dqs=ds, ca=ca, ck=ck),
                    groups_ps=groups, max_pcie_skew_ps=max(p["skew_ps"] for p in pci),
                    max_qsfp_skew_ps=max(p["skew_ps"] for p in qs),
                    max_dq_dqs_skew_ps=max(abs(d["dq_minus_dqs_ps"]) for d in dq))


def summary(vals):
    return dict(min=min(vals), max=max(vals), mean=sum(vals)/len(vals), spread=max(vals)-min(vals))


def overlap(a, b):
    """Parallel projection, irrespective of drawing direction. Return bisector and pitch."""
    ux, uy = (a.b[0]-a.a[0])/a.mm, (a.b[1]-a.a[1])/a.mm
    if abs(uy*(b.b[0]-b.a[0])-ux*(b.b[1]-b.a[1])) > 1e-6 * b.mm:
        return
    dx, dy = b.a[0]-a.a[0], b.a[1]-a.a[1]
    side = ux*dy - uy*dx
    if abs(side) > 1.0:
        return
    p, q = sorted(((x-a.a[0])*ux+(y-a.a[1])*uy for x, y in (b.a, b.b)))
    lo, hi = max(0., p), min(a.mm, q)
    if hi-lo > 1e-5:
        return sh.LineString([(a.a[0]+s*ux-side*uy/2, a.a[1]+s*uy+side*ux/2)
                              for s in (lo, hi)]), abs(side)


def coupling_windows(b):
    """Inventory same-layer and all stacked DQ bus parallel runs including shields."""
    traces = [tr for tr in b.high_tracks if tr.net.startswith("DDR5_DQ")]
    tree = sh.STRtree([t.line for t in traces])
    for i, a in enumerate(traces):
        for j in sorted(tree.query(a.line, predicate="dwithin", distance=1.00001)):
            if j <= i:
                continue
            other = traces[j]
            if a.net == other.net or (a.net.startswith("DDR5_DQS") and a.net[:-1] == other.net[:-1]):
                continue  # intended DQS +/- coupling
            projection = overlap(a, other)
            if projection is None:
                continue
            mid, pitch = projection
            top, bot = sorted([a.layer, other.layer], key=b.stack.index)
            screens = [k for k in b.plane if b.z[top] < b.z[k] < b.z[bot]]
            open_parts = [mid]
            for plane in screens:
                open_parts = [g for part in open_parts for g in b.plane[plane].gaps(part)]
                if not open_parts:
                    break
            yield a, other, top, bot, mid, pitch, screens, open_parts



@lru_cache(None)
def section(t, upper, lower, dz, pitch, width, er):
    """2-D quasi-static even/odd parameters via finite-volume electrostatics.

    Distances in mm. The conductor centres are at y=0 and y=dz. A missing
    upper plane is open air, truncated 0.8 mm above bare surface copper.
    C = integrated electric flux at +/-1 V or +1/+1 V (per conductor).
    L from a second, vacuum solve. For homogeneous stripline C = er*Cvac.
    """
    assert lower > 0
    def grid(breaks):
        # Resolve the copper and nearby fields, coarsen the outer air box.
        spans = []
        marks = sorted(set(round(x, 9) for x in breaks))
        for a, z in zip(marks, marks[1:]):
            step = .006 if z-a < .35 else .025
            spans.append(np.linspace(a, z, max(2, math.ceil((z-a)/step)), endpoint=False))
        return np.r_[np.concatenate(spans), marks[-1]]

    x = grid([-.5*width-.8, -.5*width-.12, -.5*width, .5*width, pitch-.5*width,
              pitch+.5*width, pitch+.5*width+.12, pitch+.5*width+.8])
    y = grid(([-.5*t-upper] if upper else [-.8, -.16]) +
             [-t/2, t/2, dz-t/2, dz+t/2, dz+t/2+lower])
    dx, dy = np.diff(x), np.diff(y)
    xx, yy = np.meshgrid(x, y)
    p = (abs(xx) <= width/2+1e-8) & (abs(yy) <= t/2+1e-8)
    n = (abs(xx-pitch) <= width/2+1e-8) & (abs(yy-dz) <= t/2+1e-8)
    grounded = (yy == y[-1]) | ((yy == y[0]) & bool(upper))
    free = np.flatnonzero(~(grounded | p | n))
    nodes = np.arange(xx.size).reshape(xx.shape)
    a = np.r_[nodes[:, :-1].ravel(), nodes[:-1, :].ravel()]
    b = np.r_[nodes[:, 1:].ravel(), nodes[1:, :].ravel()]

    def charges(dk):
        eps = np.where(((y[:-1]+y[1:])/2 < t/2) & (not upper), 1., dk)
        # Half-cell fluxes on each side of horizontal and vertical edges.
        hy = .5*(np.r_[dy*eps, 0]+np.r_[0, dy*eps])
        hx = .5*(np.r_[dx, 0]+np.r_[0, dx])
        g = np.r_[(hy[:, None]/dx).ravel(), ((eps/dy)[:, None]*hx).ravel()]
        lap = sparse.coo_matrix((np.r_[g, g, -g, -g],
                                 (np.r_[a, b, a, b], np.r_[a, b, b, a])),
                                shape=(xx.size, xx.size)).tocsr()
        u = np.zeros((xx.size, 2))
        u[p.ravel()] = [1., 1.]
        u[n.ravel()] = [1., -1.]
        u[free] = spsolve(lap[free][:, free], -(lap @ u)[free])
        return constants.epsilon_0 * np.sum(u*(lap @ u), axis=0)/2

    vac = charges(1.)
    filled = er*vac if upper else charges(er)
    return [(1/(constants.c**2 * c0), c0, ce) for c0, ce in zip(vac, filled)]


def modes(board, top, bot, pitch, w, dk):
    t, upper, _ = board.sections(top)
    lower = board.sections(bot)[2]
    if not lower:
        upper, lower = 0, upper  # mirror B.Cu
    return section(t, upper, lower, round(board.z[bot]-board.z[top], 6), round(pitch, 5), w, dk)


def db(x):
    return 20*np.log10(np.maximum(1e-16, np.abs(x)))


def through(gamma_l, z):
    h = np.sinh(gamma_l)
    c = np.cosh(gamma_l)
    return c, z*h, h/z, c


def cascade(left, right):
    a, b, c, d = left
    e, f, g, h = right
    return a*e+b*g, a*f+b*h, c*e+d*g, c*f+d*h


def scattering(abcd, r):
    a, b, c, d = abcd
    den = a+b/r+c*r+d
    return (a+b/r-c*r-d)/den, 2/den, (-a+b/r-c*r+d)/den


def crosstalk(board):
    # 6.4 GT/s DDR5 scenario, 40 ohm single-ended port references.
    f = np.linspace(.1, 3.2, 125) * 1e9
    sums, windows, layers, projected = {}, [], {}, {}
    along = {}
    for net, traces in board.tracks.items():
        if net.startswith("DDR5_DQ"):
            length = 0.
            for tr in traces:
                along[id(tr)] = length
                length += tr.mm
                assert tr.layer == traces[0].layer
    for a, b, top, bot, mid, pitch, screens, parts in coupling_windows(board):
        name = f"{top} / {bot}"
        record = layers.setdefault(name, dict(planes=screens, count=0, parallel_mm=0.,
                                               exposed_mm=0., min_pitch_mm=pitch))
        record["count"] += 1
        record["min_pitch_mm"] = min(record["min_pitch_mm"], pitch)
        record["parallel_mm"] += mid.length
        geom = projected.setdefault((a.net, b.net), dict(nets=[a.net,b.net], layers=[top, bot],
                                    parallel_mm=0., aperture_or_same_layer_mm=0., min_pitch_mm=pitch))
        geom["parallel_mm"] += mid.length
        geom["min_pitch_mm"] = min(geom["min_pitch_mm"], pitch)
        for part in parts:
            geom["aperture_or_same_layer_mm"] += part.length
            record["exposed_mm"] += part.length
            vals = modes(board, top, bot, pitch, a.w, board.dk)
            zm = [math.sqrt(l/c) for l, _, c in vals]
            even, odd = [scattering(through(2j*np.pi*f*math.sqrt(l*c)*part.length*1e-3, z), 40.)
                         for (l, _, c), z in zip(vals, zm)]
            near, far = [(e-o)/2 for e, o in zip(even[:2], odd[:2])]
            def fraction(t):
                return along[id(t)] + t.line.project(part.centroid) - part.length/2

            # Phase-reference each local contribution to the routed endpoints.
            # Reverse near and far when the traces run in opposite directions.
            if (a.b[0]-a.a[0])*(b.b[0]-b.a[0]) + (a.b[1]-a.a[1])*(b.b[1]-b.a[1]) < 0:
                near, far = far, near
            beta = 2j*np.pi*f*math.sqrt(board.material(top))/C*1e-12
            key = a.net, b.net
            s = sums.setdefault(key, dict(near=0j, far=0j, exposed_mm=0.))
            s["near"] += near*np.exp(-beta*(fraction(a)+fraction(b)))
            # Common victim flight omitted, only relative phase changes magnitude.
            s["far"] += far*np.exp(-beta*(fraction(a)-fraction(b)-part.length))
            s["exposed_mm"] += part.length
            dz = board.z[bot]-board.z[top]
            edge = math.hypot(max(0., pitch-a.w), max(0., dz-(board.t[top]+board.t[bot])/2))
            windows.append(dict(nets=key, layers=[top, bot], x=part.centroid.x, y=part.centroid.y,
                                pitch_mm=pitch, z_mm=dz, edge_mm=edge, length_mm=part.length,
                                even_ohm=zm[0], odd_ohm=zm[1], next_db=max(db(near)), fext_db=max(db(far))))
    rows = []
    for key, s in sums.items():
        row = dict(nets=key, exposed_mm=s["exposed_mm"], dq_dqs=any("DQS" in n for n in key))
        local = [w for w in windows if w["nets"] == key]
        for k, label in [("near", "next"), ("far", "fext")]:
            idx = np.argmax(abs(s[k]))
            row[label+"_db"] = db(s[k][idx])
            row[label+"_ghz"] = f[idx]*1e-9
            row[label+"_strongest_window"] = max(local, key=lambda w:w[label+"_db"])
        rows.append(row)
    rows.sort(key=lambda r: -r["next_db"])
    hotlist = []
    for w in sorted(windows, key=lambda q: -max(q["next_db"], q["fext_db"])):
        label = " / ".join(n.replace("DDR5_", "") for n in w["nets"])
        if any("DQS" in n for n in w["nets"]) or max(w["next_db"], w["fext_db"]) > -50:
            hotlist.append(hot(sh.Point(w["x"], w["y"]), w["layers"][0], "crosstalk", "info",
                               f"{label} on {' / '.join(w['layers'])}, {w['length_mm']:.3f} mm, "
                               f"local NEXT {w['next_db']:.1f} dB, FEXT {w['fext_db']:.1f} dB"))
    def worst(pool):
        return {k: max(pool, key=lambda row: row[k+"_db"]) for k in ["next", "fext"]}

    return dict(method="Parallel traces to 1 mm pitch, excluding DQS mates. Midline through every intervening "
                       "fill aperture or same layer. Ideal plane shields, lossless even/odd 2D sections, "
                       "40 ohm ports, first-order coherent sum from DRAM side, 0.1 to 3.2 GHz. "
                       "Excludes launches, via coupling, fringing around apertures and multiple scattering. "
                       "DQS legs treated separately. Values are screening estimates.",
                by_layer=layers, projected_pairs=list(projected.values()),
                pairs=rows, windows=windows, worst=worst(rows),
                worst_dq_dqs=worst([r for r in rows if r["dq_dqs"]]),
                worst_window=worst(windows),
                worst_dq_dqs_window=worst([w for w in windows if any("DQS" in n for n in w["nets"])])), hotlist



M6_SOURCE = "https://industrial.panasonic.com/content/data/EM/PDF/CDS_MEGTRON6_R-5775%28N%29_220401.pdf"
F = np.arange(0, 96.001, .025) * 1e9
ZREF = 42.5
RHO = 1.72e-8
BUDGET = 36.


def scenarios(b):
    return {
        "before": dict(label="Standard FR-4", dk=4.2, df=.020, ref_ghz=1., rq_um=2., width_mm=.2,
                       antipad_mm=.5+2*b.clearance, backdrill_residual_mm=None),
        "after": dict(label="Megtron 6 R-5775(N)", dk=3.34, df=.0037, ref_ghz=13., rq_um=.4,
                      width_mm=.0254*3.5, antipad_mm=1.1, backdrill_residual_mm=.10, source=M6_SOURCE),
        "board_nominal": dict(label="KiCad low loss FR4", dk=b.dk, df=b.df, ref_ghz=1., rq_um=1.,
                              width_mm=.2, antipad_mm=.5+2*b.clearance, backdrill_residual_mm=None),
    }


def djordjevic(f, m):
    """Complex relative permittivity for exp(+jwt), calibrated at f_ref."""
    def log_band(freq):
        return np.log((1e12+1j*freq)/(1e3+1j*freq))
    ref = log_band(m["ref_ghz"]*1e9)
    return m["dk"]*(1-m["df"]*(log_band(f)-ref.real)/ref.imag)


def line_model(b, layer, pitch, length, m, mode, f):
    width = m["width_mm"]
    l, c0, c = modes(b, layer, layer, pitch, width, m["dk"])[mode]
    cf = c0 + (c-c0)*(djordjevic(f, m)-1)/(m["dk"]-1)
    # Hammerstad-Bekkadal roughness acting on the skin resistance. The
    # reactance term is the smooth-conductor internal inductance estimate.
    rs = np.sqrt(np.pi*f*constants.mu_0*RHO)
    kr = 1+2/np.pi*np.arctan(1.4*(m["rq_um"]*1e-6*rs/RHO)**2)
    # One trace face plus spreading return for microstrip, two faces in
    # parallel plus split return between the two planes for stripline.
    faces = 1 if layer in ("F.Cu", "B.Cu") else 2
    rw = (1/width+1/(width+2*max(b.sections(layer)[1:])))*1e3/faces
    rdc = RHO/(width*b.t[layer]*1e-6)
    series = np.hypot(rdc, rs*kr*rw)+1j*(2*np.pi*f*l+rs*rw)
    shunt = 2j*np.pi*f*cf
    # sinh(u)/u form keeps exact DC finite.
    d = length*1e-3
    gl = np.sqrt(series*shunt)*d
    a = np.cosh(gl)
    scale = d*np.sinc(gl/(1j*np.pi))
    return (a, series*scale, shunt*scale, a), math.sqrt(l/c)*2


def via_model(b, v, m, f, entering):
    """Coax surrogate with an open stub at the actual inner-layer tap."""
    eps = djordjevic(f, m)
    z = 60*np.log(m["antipad_mm"]/v.drill)/np.sqrt(eps)
    beta = 2j*np.pi*f*np.sqrt(eps)*1e-12/C
    body = through(beta*b.span(v), z)
    stub = b.z["B.Cu"]-b.z["F.Cu"]-b.span(v)
    if m["backdrill_residual_mm"] is not None:
        stub = min(stub, m["backdrill_residual_mm"])
    load = (1, 0, np.tanh(beta*stub)/z, 1)
    return cascade(body, load) if entering else cascade(load, body)


def topology(b, pair):
    """Connector to ASIC, along the actual ordered chain, including TX capacitors."""
    leg = pair["p"]
    events = []
    for j, n in enumerate(leg["nets"]):
        if j:
            events.append(("ac",))
        via = {v.xy: v for v in b.vias[n]}
        by_layer = defaultdict(list)
        for tr in b.tracks[n]:
            by_layer[tr.layer].append(tr)
        for layer, tracks in by_layer.items():
            mate = [t for t in b.tracks[n[:-1]+"N"] if t.layer == layer]
            # Dominant local pitch of parallel positive/negative runs.
            tally = Counter()
            for a in tracks:
                for other in mate:
                    op = overlap(a, other)
                    if op:
                        tally[round(op[1], 4)] += op[0].length
            pitch = tally.most_common(1)[0][0] if tally else .4
            assert pitch > .20
            events.append(("line", layer, pitch, sum(t.mm for t in tracks)))
            if tracks[-1].b in via:
                v = via.pop(tracks[-1].b)
                events.append(("via", v, layer in ("F.Cu", "B.Cu")))
        assert not via
    return events


def channel(board, path, m, f):
    """Compute both physical modes, balanced P/N on the extracted symmetric route."""
    s = np.zeros((len(f), 4, 4), complex)
    sections = {}
    for mode, i in [(1, 0), (0, 2)]:  # odd differential, even common
        abcd = (1., 0., 0., 1.)
        for e in path:
            if e[0] == "line":
                block, z = line_model(board, *e[1:], m, mode, f)
                if mode == 1:
                    sections[e[1]] = dict(z_diff_ohm=z, pitch_mm=e[2], length_mm=e[3])
            elif e[0] == "via":
                block = via_model(board, e[1], m, f, e[2])
            else:
                jw = 2j*np.pi*f
                block = (1., .05+2e-10*jw+1/(100e-9*jw), 0., 1.)
            abcd = cascade(abcd, block)
        refl, tx, back = scattering(abcd, ZREF)
        s[:, i, i] = refl
        s[:, i+1, i] = s[:, i, i+1] = tx
        s[:, i+1, i+1] = back
    return s, sections


def export(s, file, label):
    """Standard Touchstone 2.0 mixed-mode order. P1/P2 positive, P3/P4 negative."""
    freq = rf.Frequency.from_f(F, unit="hz")
    modal_z = [2*ZREF]*2 + [ZREF/2]*2
    modal = rf.Network(frequency=freq, s=s, z0=modal_z, name=file)
    modal.gmm2se(p=2)
    modal.se2gmm(p=2)
    assert np.allclose(s, modal.s, atol=1e-12)
    # scikit-rf 1.x writes a v1 header only. Preserve its normalized wave
    # matrix and supply the mixed-mode metadata required by Touchstone v2.
    rows = np.empty((len(F), 4, 8))
    rows[:, :, ::2], rows[:, :, 1::2] = modal.s.real, modal.s.imag
    S4P.mkdir(parents=True, exist_ok=True)
    dest = S4P/file
    with dest.open("w", encoding="ascii") as out:
        out.write(f"! NOVA A0 model, {label}, connector-side input to ASIC\n"
                  "! D1 D2 C1 C2, 85 ohm differential, 21.25 ohm common. Balanced pair.\n"
                  "[Version] 2.0\n# Hz S RI R 42.5\n[Number of Ports] 4\n"
                  f"[Number of Frequencies] {len(F)}\n[Matrix Format] Full\n"
                  "[Mixed-Mode Order] D1,3 D2,4 C1,3 C2,4\n[Network Data]\n")
        for hz, block in zip(F, rows):
            for i, row in enumerate(block):
                out.write((f"{hz:.0f} " if i == 0 else "  ")+" ".join(f"{v:.12e}" for v in row)+"\n")
        out.write("[End]\n")
    check = rf.Network(str(dest))
    assert list(check.port_modes) == list("DDCC")
    assert np.allclose(check.z0, modal_z) and np.allclose(check.f, F)
    np.testing.assert_allclose(check.s, s, atol=1e-11)
    assert np.allclose(check.s, check.s.transpose(0, 2, 1))
    assert np.max(np.linalg.svd(check.s, compute_uv=False)) <= 1+1e-8
    return check.s


def tdr(s):
    # 15 ps 10-90% Gaussian step, DC included, time zero at launch.
    n = 65536
    rise = np.exp(-.5*(2*np.pi*F*15e-12/2.563)**2)
    h = np.fft.fftshift(np.fft.irfft(s[:, 0, 0]*rise, n=n))
    time = (np.arange(n)-n//2)*1e12/(n*F[1])
    rho = np.cumsum(h)
    z = 2*ZREF*(1+rho)/(1-rho)
    return time, z



SPS, UI = 64, 31.25
EYE = dict(rate_gt_s=32, pattern="PRBS15, one period", seed=16020, differential_mv_pp=800.,
           launch_rise_10_90_ps=12., rx_bw_ghz=20., rx_noise_rms_mv=6., sampling_jitter_rms_ps=.6,
           ffe=[-.04, .88, -.08], ctle_zero_ghz=8., ctle_poles_ghz=[14., 36.], dfe_taps=5,
           method="IFFT at 64 samples/UI, Gaussian TX, 4-pole Bessel RX. SBR-trained sampling phase "
                  "and fixed hard-decision DFE. 1st percentile high minus 99th percentile low. "
                  "Width is contiguous zero-threshold clearance at the trained phase. Also calculate "
                  "an independent noiseless worst-pattern bound (main minus absolute residual ISI "
                  "over one IFFT period, previous DFE decisions correct). No BER inference.")


def eye(s, equalized):
    n = int(32e9/F[1])*SPS
    filt = np.exp(-.5*(2*np.pi*F*EYE["launch_rise_10_90_ps"]*1e-12/2.563)**2)
    num, den = signal.bessel(4, 2*np.pi*EYE["rx_bw_ghz"]*1e9, analog=True, norm="mag")
    h = filt*signal.freqs(num, den, worN=2*np.pi*F)[1]*s[:, 1, 0]
    if equalized:
        t = 1j*F/1e9
        h *= (1+t/EYE["ctle_zero_ghz"])/np.prod([1+t/p for p in EYE["ctle_poles_ghz"]], axis=0)
        h *= sum(v*np.exp(-2j*np.pi*F*i/32e9) for v, i in zip(EYE["ffe"], [-1, 0, 1]))
    # NRZ single-bit response, rectangular unit pulse convolved with h(t).
    sbr = np.fft.irfft(h*np.fft.rfft(np.ones(SPS), n=n)[:len(h)], n=n)
    cursor = sbr.argmax()
    taps = EYE["dfe_taps"] if equalized else 0
    # Phase selection from main cursor minus absolute uncancelled ISI.
    def margin(i):
        return 2*sbr[i]-abs(sbr[i % SPS::SPS]).sum()+abs(sbr[i+SPS:i+(taps+1)*SPS:SPS]).sum()

    peak = max(range(cursor-SPS//2, cursor+SPS//2), key=margin)
    coeff = sbr[peak+SPS:peak+(taps+1)*SPS:SPS]
    bits = signal.max_len_seq(15)[0]*2.-1.
    # Periodic convolution by phase (all 1280 UI of the SBR, including precursors).
    pulse = np.roll(sbr, n//2-peak+SPS//2).reshape(-1, SPS)
    pulse = np.pad(pulse, ((0, len(bits)-len(pulse)), (0, 0)))
    pulse = np.roll(pulse, -n//(2*SPS), axis=0)
    # Keep an independent noiseless, adversarial-pattern envelope. Previous
    # DFE decisions are assumed correct. The correction is held over one UI.
    effective = pulse[:n//(2*SPS)].copy()
    effective[1:1+taps] -= coeff[:, None]
    worst = (effective[0]-abs(effective[1:]).sum(axis=0)-
             abs(pulse[-n//(2*SPS):]).sum(axis=0))*EYE["differential_mv_pp"]/2
    wave = np.fft.irfft(np.fft.rfft(bits)[:, None]*np.fft.rfft(pulse, axis=0),
                        n=len(bits), axis=0)
    rng = np.random.default_rng(EYE["seed"])
    # Shift the sampler for each bit, linearly interpolating across UI boundaries.
    idx = (np.arange(wave.size).reshape(wave.shape) +
           rng.normal(0, EYE["sampling_jitter_rms_ps"]*SPS/UI, (len(bits), 1)))
    wave = np.interp(idx % wave.size, np.arange(wave.size+1), np.r_[wave.ravel(), wave[0, 0]])
    swing = EYE["differential_mv_pp"]/2
    wave *= swing
    wave += rng.normal(0, EYE["rx_noise_rms_mv"], wave.shape)
    if taps:
        hist = np.zeros(taps)
        for i in range(-128, len(bits)):
            fb = np.dot(coeff, hist)*swing
            k = i % len(bits)
            bit = 1 if wave[k, SPS//2] >= fb else -1
            if i >= 0:
                wave[i] -= fb
            hist[1:], hist[0] = hist[:-1].copy(), bit
    upper = np.percentile(wave[bits > 0], 1, axis=0)
    lower = np.percentile(wave[bits < 0], 99, axis=0)
    clear = np.minimum(upper, -lower)
    def opening(clearance):
        left = right = SPS//2
        if clearance[left] <= 0:
            return 0.
        while left > 0 and clearance[left-1] > 0:
            left -= 1
        while right < SPS-1 and clearance[right+1] > 0:
            right += 1
        return (right-left+1)/SPS
    width = opening(clear)
    gap = upper[SPS//2]-lower[SPS//2]
    metrics = dict(height_mv=max(0., gap), signed_gap_mv=gap, width_ui=width,
                   cursor_ps=peak*UI/SPS, dfe_coefficients=coeff.tolist(),
                   errors=int(np.sum(wave[:, SPS//2]*bits < 0)), bits=len(bits))
    metrics["worst_pattern"] = dict(height_mv=max(0., 2*worst[SPS//2]), width_ui=opening(worst),
                                    signed_gap_mv=2*worst[SPS//2])
    return metrics, wave, worst



def plot_channel(name, results, metrics):
    fig = canvas(1, "PCIe Gen5   /   Channel response",
                 f"{name}    ·    Longest PCB path    /    85 Ω differential    /    15 ps TDR step    /    balanced 4-port model",
                 "The 3.5 mil option raises surface impedance. Tune outer and inner widths separately.   •   The 36 dB allowance covers the full link.")
    ax1, ax2, ax3 = [fig.add_axes(rect) for rect in
                     [[.077,.527,.395,.21], [.565,.527,.395,.21], [.077,.145,.883,.25]]]
    for ax, title in zip([ax1, ax2, ax3], ["Sdd21   /   at 16 GHz",
                                           "Sdd11   /   at 16 GHz", "Differential TDR   /   impedance vs round-trip time"]):
        ax.set_title(title, loc="left")
    ax3.axhline(85, color=SUB, lw=1, ls="--")
    for key, color, label in [("before", FIRE, "0.20 mm   /   FR-4"),
                              ("after", ICE, "3.5 mil   /   M6 + backdrill")]:
        s, (t, z) = results[key]
        cut = (F >= .1e9) & (F <= 20e9)
        for i, ax in [(1, ax1), (0, ax2)]:
            ax.plot(F[cut]*1e-9, db(s[cut,i,0]), color=color)
            ax.scatter(16, db(s[F == 16e9,i,0]), c=color, s=34, ec=BG, zorder=5)
        ax3.plot(t, z, color=color, label=label)
    for i, ax in [(1, ax1), (0, ax2)]:
        ax.set(xlim=(.1,20), ylabel="dB", xlabel="Frequency (GHz)", xticks=[.1,4,8,12,16,20])
        ax.axvline(16, lw=1., ls="--", color=SUB)
        for j, k in enumerate(["before","after"]):
            value = -metrics[k]["il_16ghz_db"] if i else metrics[k]["sdd11_16ghz_db"]
            ax.text(.59+.24*j, 1.097, f"{value:.2f} dB", color=[FIRE,ICE][j],
                    ha="left", transform=ax.transAxes, fontsize=10.5, weight="bold")
    ax3.set(xlim=(-30,1180), xlabel="Time (ps)", ylabel="Impedance (Ω)", ylim=(28,150))
    ax3.legend(loc="upper center", ncol=2)
    ax3.axvspan(200, 700, color=SUB, alpha=.055)
    for k, color in [("before", FIRE), ("after", ICE)]:
        val = metrics[k]["tdr_median_ohm"]
        ax3.text(450, val+6, f"{val:.1f} Ω  median", ha="center", color=color, weight="bold")
    save(fig, "sparam_tdr_compare")


def plot_eye(name, eyes):
    fig = canvas(2, "32 GT/s   /   How much eye is left?",
                 f"{name}    ·    31.25 ps per UI    /    800 mVpp differential    /    PRBS15 density with worst-pattern limits",
                 "Dashes show noiseless ISI bounds with correct DFE decisions. Density includes 0.6 ps RMS timing jitter and 6 mV RMS noise. No BER extrapolation.")
    for i, (metrics, wave, worst) in enumerate(eyes):
        color = [FIRE, ICE][i]
        title = ["Before    /    0.20 mm FR-4   ·   raw", "After    /    3.5 mil M6   ·   FFE + CTLE + DFE"][i]
        x = .076+.475*i
        ax = fig.add_axes([x,.34,.403,.385])
        ax.set_title(title, loc="left", color=color)
        # Show two full UIs with the trained sample in the middle. Fold
        # probability density instead of drawing a handful of hand-picked bits.
        counts = np.array([np.histogram(col, bins=320, range=(-450,450))[0] for col in wave.T])
        counts = np.roll(np.tile(counts,(2,1)), SPS//2, axis=0)
        cmap = LinearSegmentedColormap.from_list("scope", [BG,"#163965",color,"#fff8d8"])
        ax.imshow(np.log1p(counts.T), cmap=cmap, aspect="auto", origin="lower",
                  extent=(-1-.5/SPS,1-.5/SPS,-450,450), interpolation="bicubic")
        ax.grid(alpha=.42)
        ax.axvline(0, color=TEXT, lw=.8, alpha=.6)
        phase = np.arange(SPS)/SPS-.5
        for sign in (1,-1):
            ax.plot(phase, sign*worst, color="white", lw=1.3, ls=(0,(3,3)))
        ax.set(xlim=(-1,1), xticks=np.arange(-1,1.1,.5), xlabel="Phase (UI)",
               ylabel="Differential voltage (mV)" if not i else "")
        wc = metrics["worst_pattern"]
        fig.text(x,.218,"WORST PATTERN     /     HEIGHT  ×  WIDTH",color=SUB,family="monospace",fontsize=10.5)
        fig.text(x,.155,f"{wc['height_mv']:.1f} mV   ×   {wc['width_ui']:.3f} UI",
                 color=color, fontsize=21, weight="bold")
        fig.text(x,.101,f"PRBS15  (1–99%)      {metrics['height_mv']:.1f} mV   ×   {metrics['width_ui']:.3f} UI",
                 fontsize=12)
    save(fig, "eyediagram_32gt")


def plot_xtalk(b, cross):
    fig = canvas(3, "DDR5   /   Where data and strobes couple",
                 "32 DQ + 4 differential strobes    /    parallel windows within 1 mm    /    40 Ω ports    /    0.1–3.2 GHz sweep",
                 "2D even/odd modes with coherent phase summation. Ideal plane shielding outside apertures. DQS legs evaluated individually. Via coupling excluded.")
    ax = fig.add_axes([.068,.518,.56,.225])
    ax.set_title("Routed copper   /   top view", loc="left")
    from matplotlib.collections import LineCollection
    for strobe, color in [(False,BLUE),(True,GOLD)]:
        lines = [[t.a,t.b] for t in b.high_tracks if t.net.startswith("DDR5_DQ") and ("DQS" in t.net) == strobe]
        ax.add_collection(LineCollection(lines, color=color, lw=1.25 if strobe else .8, alpha=.85))
    ax.set(xlim=(57,111),ylim=(31,9),xlabel="Board X (mm)",ylabel="Y (mm)")
    for j, key in enumerate(["worst_window","worst_dq_dqs_window"]):
        w = cross[key]["next"]
        x, y = w["x"], w["y"]
        color = [FIRE,ICE][j]
        ax.scatter(x,y,s=120,facecolor=BG,edgecolor=color,lw=1.2,zorder=4)
        ax.text(x,y,"AB"[j],ha="center",va="center",fontsize=8,color=color,weight="bold",zorder=5)
        a = .657
        yy = .747-.16*j
        fig.text(a,yy,"AB"[j]+"    /    "+" × ".join(n[5:] for n in w["nets"]), color=color,weight="bold", fontsize=13)
        fig.text(a,yy-.043, f"{x:.3f}, {y:.3f} mm     •     "+ " ↔ ".join(dict.fromkeys(w["layers"])), fontsize=10.5)
        fig.text(a,yy-.081, f"{w['length_mm']:.3f} mm parallel     /     {w['edge_mm']:.3f} mm gap",color=SUB)
        fig.text(a,yy-.117, f"Local NEXT {w['next_db']:.1f} dB   ·   FEXT {w['fext_db']:.1f} dB",color=SUB)
    ax = fig.add_axes([.068,.15,.56,.209])
    ax.set_title("Peak coupling by net pair   /   strongest NEXT first",loc="left")
    rows = cross["pairs"]
    for k,c in [("next",ICE),("fext",FIRE)]:
        ax.scatter(range(1,len(rows)+1),[r[k+"_db"] for r in rows],color=c,s=20,label=k.upper())
    ax.set(xlabel="Pair rank",ylabel="Coupling (dB)",xlim=(0,len(rows)+1))
    ax.legend(loc="lower left",ncol=2)
    for j, key in enumerate(["worst","worst_dq_dqs"]):
        yy = .347-.145*j
        fig.text(.657,yy,["All data-bus pairs","DQ to DQS only"][j],weight="bold",fontsize=12)
        for a, k, c in [(.657,"next",ICE),(.817,"fext",FIRE)]:
            r = cross[key][k]
            fig.text(a,yy-.052,f"{k.upper()}  {r[k+'_db']:.1f} dB",color=c, weight="bold")
            fig.text(a,yy-.092," / ".join(n[5:] for n in r["nets"]),color=SUB,fontsize=10)
    save(fig, "dq_dqs_crosstalk")


def run_channels(b, timing):
    lanes = [p for p in timing["pcie"] if "REFCLK" not in p["name"]]
    longest = max(lanes, key=lambda p: p["mean_mm"])
    name = longest["name"]
    paths = {p["name"]: topology(b,p) for p in lanes}
    idx = np.where(F == 16e9)[0].item()
    data, metrics, diagrams = {}, {}, []
    for key, m in scenarios(b).items():
        s, sections = channel(b, paths[name], m, F)
        file = {"before":"pcie_orig_8mil_fr4.s4p", "after":"pcie_fixed_3p5mil_m6.s4p"}.get(key)
        if file:
            s = export(s, file, name+", "+m["label"])
        t, z = tdr(s)
        data[key] = s, (t,z)
        eyes = [eye(s, enable) for enable in [False,True]]
        if file:
            diagrams.append(eyes[int(key=="after")])
        losses = {}
        for lane, path in paths.items():
            v = -db(channel(b,path,m,F[idx:idx+1])[0][0,1,0])
            losses[lane] = dict(il_db=v, remaining_db=BUDGET-v)
        eps = djordjevic(F[idx], m)
        r = dict(parameters=m, sections=sections, dk_16ghz=eps.real, df_16ghz=-eps.imag/eps.real,
                 il_16ghz_db=-db(s[idx,1,0]), sdd11_16ghz_db=db(s[idx,0,0]),
                 remaining_db=BUDGET+db(s[idx,1,0]), tdr_median_ohm=np.median(z[(t>200)&(t<700)]),
                 tdr_min_ohm=z[(t>=0)&(t<=1100)].min(), tdr_max_ohm=z[(t>=0)&(t<=1100)].max(),
                 raw_eye=eyes[0][0], equalized_eye=eyes[1][0], lanes_16ghz=losses,
                 worst_lane=max(losses,key=lambda k: losses[k]["il_db"]))
        if file:
            r["touchstone"] = "sim/touchstone/"+file
        metrics[key] = r
        print(key, name, "16 GHz IL", round(r["il_16ghz_db"],3), "dB, TDR", round(r["tdr_median_ohm"],3),
              "ohm, worst lane",r["worst_lane"],losses[r["worst_lane"]])
    plot_channel(name, data, metrics)
    plot_eye(name, diagrams)
    return dict(pair=name, path_mm=longest["mean_mm"], full_link_budget_db=BUDGET,
                scope="Board through-path only. No connectors, packages or host. Remaining budget is arithmetic, "
                      "not compliance. PCIe TX AC cap 100 nF, 0.20 nH ESL, 50 mohm ESR. "
                      "RX14 model from edge launch to ASIC. Uniform width options, unaltered pitch and stack. "
                      "Fills not imported into channel model. Via stubs use unused centre-plane span. "
                      "Antipad values are diameters. No plane cavity, pad, return detour or bend effects.",
                method="2D finite-volume quasi-TEM even/odd C and L with modal parallel pitch by length, "
                       "balanced legs (zero conversion), coaxial vias plus open stubs, Djordjevic-Sarkar "
                       "1 kHz to 1 THz, Hammerstad-Bekkadal Rq, copper 1.72e-8 ohm m. "
                       "Touchstone 2.0 DDCC, 85/21.25 ohm. DC to 96 GHz by 25 MHz. Gaussian 15 ps TDR, "
                       "median 200-700 ps, extrema 0-1100 ps. Roughness and generic FR4 are assumptions.",
                eye_settings=EYE, **metrics)



def rounded(v):
    if isinstance(v, (tuple, list)):
        return [rounded(item) for item in v]
    if isinstance(v, dict):
        return {k: rounded(x) for k, x in v.items()}
    if isinstance(v, (float, np.floating)):
        return round(float(v), 9)
    return v


def main():
    sys.dont_write_bytecode = True
    if __name__ == "__main__":
        sys.modules["si_channel_audit"] = sys.modules[__name__]
    from si_return_path_audit import returns
    b = Board()
    timing = b.timing()
    print(b.counts)
    channel_data = run_channels(b, timing)
    cross, xt = crosstalk(b)
    plot_xtalk(b, cross)
    paths, issues = returns(b, timing)
    report = dict(board="hardware/pcie_accel_20l.kicad_pcb", coordinates="KiCad mm, +x right, +y down",
                  board_sha256=DIGEST, counts=b.counts,
                  assumptions=dict(board="A0 low loss FR4 as declared. Both other material cases are hypothetical.",
                                   dk=b.dk, df=b.df, copper_centres_mm=b.z, copper_thickness_mm=b.t,
                                   dielectric_gaps_mm=list(b.gaps.values()), c_mm_per_ps=C,
                                   timing="Centreline plus contacted barrel span only. Surface quasi-static "
                                          "microstrip effective Dk, inner and barrel bulk Dk. No mask, pads, "
                                          "loading, or component group delay. AC split nets joined logically. "
                                          "Total includes all tap barrels, flight to each CA/CK tap includes "
                                          "only source and destination barrels. Pair timing is mean P/N.",
                                   effective_dk={k:b.material(k) for k in b.ref}),
                  timing=timing, channel=channel_data, crosstalk=cross, return_path=paths, hotspots=issues+xt)
    REPORT.parent.mkdir(exist_ok=True, parents=True)
    REPORT.write_text(json.dumps(rounded(report), ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                      encoding="utf8")
    print(len(issues), "return warnings,",len(xt),"coupling markers,",REPORT)


if __name__ == "__main__":
    main()
