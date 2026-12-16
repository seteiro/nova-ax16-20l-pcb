#!/usr/bin/env python3
"""Rev 0.5 independently read board, CAM and verification. Run after apply_rev05_fixes.py --export."""

import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
from collections import Counter, defaultdict
from xml.etree import ElementTree as ET
from functools import lru_cache
from pathlib import Path
import csv, json, math, re
import numpy as np
from scipy import sparse, constants
from scipy.spatial import cKDTree
import shapely as sh
import dfm_copper_balance as dfm
from dfm_copper_balance import child, children, prop, xy, CORE
from eval_rev02_compare import Geometry, GND
import eval_rev04_compare as r4
import si_channel_audit as si
import pi_ir_drop_fem as fem
from apply_rev05_fixes import ROOT, PCB, PREV, MFG, SCH, FIG, MECH, RELEASE, digest, PREV_SHA
from matplotlib import pyplot as plt

AUDIT = ROOT / "audit"
OUT = AUDIT / "rev05_comparison.json"
SIG = 46.2e6
WALL = 0.020
MU = constants.mu_0
PI_RED = json.loads((AUDIT / "redteam_pi.json").read_text())["independent_metrics"]
SI_RED = json.loads((AUDIT / "redteam_si.json").read_text())["independent_metrics"]


class SignalBoard(si.Board):
    """Use KiCad's original segment order for si.topology, not layer order."""

    def __init__(self, board, tree):
        self.nets, self.stack, self.t = board.nets, board.layers, board.cu
        self.hs = {n for n in board.nets.values() if si.HS.fullmatch(n)}
        self.z, self.gaps, self.bga, self.plane, self.refs = {}, {}, {}, {}, {}
        self.tracks, self.vias = defaultdict(list), defaultdict(list)
        d = 0
        for s in children(child(child(tree, "setup"), "stackup"), "layer"):
            thick = float(prop(s, "thickness", 0))
            if s[1] in self.stack:
                self.z[s[1]] = round(d + thick / 2, 8)
            elif s[1].startswith("dielectric"):
                self.gaps[len(self.z)] = thick
            d += thick
        assert math.isclose(d, board.thickness)
        ((self.dk, self.df),) = {(k[1], k[2]) for k in board.dielectric}
        contact = defaultdict(set)
        for ref, p in board.parts.items():
            if "BGA" in p.value:
                self.bga[ref] = sh.MultiPoint([a.pos for a in p.pads]).envelope.buffer(0.4, join_style=2)
                for a in p.pads:
                    contact[a.net, a.pos].add(a.layer)
        for s in children(tree, "segment"):
            n, k = board.nets[prop(s, "net")], prop(s, "layer")
            a, b = xy(s, "start"), xy(s, "end")
            self.tracks[n].append(si.Track(n, k, a, b, float(prop(s, "width"))))
            for p in (a, b):
                contact[n, p].add(k)
        for v in board.vias:
            legs = tuple(sorted(contact[v.net, v.pos], key=self.stack.index)) if v.net in self.hs else ()
            self.vias[v.net].append(si.Via(v.net, v.pos, v.size[0], v.drill, legs))
        for layer, zones in board.zones.items():
            if not layer.startswith("In") or not zones:
                continue
            n = " / ".join(z[0] for z in zones)
            assert len({z[2] for z in zones}) == 1
            fill = sh.union_all([z[1] for z in zones])
            plane = si.Plane.__new__(si.Plane)
            plane.area = fill.area
            plane.holes = list(sh.get_parts(sh.box(-1, -1, 170, 70).difference(fill)))
            plane.tree = sh.STRtree(plane.holes)
            self.plane[layer], self.refs[layer] = plane, n
        self.gnd = [k for k, n in self.refs.items() if n == GND]
        (self.clearance,) = {board.zones[k][0][2] for k in self.gnd}
        self.ref = {
            k: next(r for r in self.gnd if abs(self.stack.index(r) - i) == 1)
            for i, k in enumerate(self.stack)
            if k not in self.plane
        }
        self.high_tracks = [t for n, ts in self.tracks.items() if n in self.hs for t in ts]
        self.high_vias = [v for n, vs in self.vias.items() if n in self.hs for v in vs]
        self.counts = dict(
            segments=sum(map(len, self.tracks.values())),
            vias=len(board.vias),
            hs_segments=len(self.high_tracks),
            hs_vias=len(self.high_vias),
            gnd_vias=len(self.vias[GND]),
        )
        assert len(self.gnd) == 6 and len(self.bga) == 5 and len(self.high_vias) == 332
        assert len(self.high_tracks) in (6780, 6864) and all(len(v.contacts) == 2 for v in self.high_vias)

    def sections(self, layer):
        """Distances to the facing plane surfaces in the routed stack.
        A neighbouring signal layer is dielectric at the isolated line cut.
        Broadside coupling is screened separately by geometric overlap.
        """
        i = self.stack.index(layer)

        def distance(candidates):
            for p in candidates:
                if p in self.plane:
                    assert self.refs[p] == GND
                    return round(abs(self.z[layer] - self.z[p]) - (self.t[layer] + self.t[p]) / 2, 9)
            return 0.0

        return (self.t[layer], distance(reversed(self.stack[:i])), distance(self.stack[i + 1 :]))


def load(path):
    tree = dfm.parse(path.read_text())
    b = Geometry(tree)
    return b, SignalBoard(b, tree), tree


def stiffness(points, cells, area, dof):
    xyz = points[cells]
    ab, ac = xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]
    twice = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    assert np.all(twice > 0) and abs(twice.sum() / 2 - area) < 1e-5
    delta = np.roll(xyz, -1, axis=1) - np.roll(xyz, 1, axis=1)
    grad = delta[:, :, ::-1] * [1.0, -1.0] / twice[:, None, None]
    K = (grad @ grad.transpose(0, 2, 1)) * (twice[:, None, None] / 2)
    loc = dof[cells]
    return sparse.coo_matrix(
        (K.ravel(), (np.repeat(loc, 3, axis=1).ravel(), np.tile(loc, (1, 3)).ravel()))
    ).tocsr()


def plane_ports(b, posts, h):
    domain = b.plane("In8.Cu")
    assert domain.equals(b.plane("In11.Cu"))
    pts, cells, area = fem.mesh(domain, posts, h)
    labels = np.full(len(pts), -1)
    tree = cKDTree(pts)
    for i, v in enumerate(posts):
        rim = tree.query_ball_point(v.pos, v.drill / 2 + 1e-6)
        assert len(rim) >= 8
        labels[rim] = i
    n = len(posts)
    labels[labels < 0] = np.arange((labels < 0).sum()) + n
    K = stiffness(pts, cells, area, labels)
    print("Schur", len(pts), len(cells), n, flush=True)
    lu = sparse.linalg.splu(
        K[n:, n:].tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True}
    )
    kr = K[:n, :n].toarray()
    cross = K[n:, :n].tocsc()
    for i in range(0, n, 16):
        kr[:, i : i + 16] -= cross.T @ lu.solve(cross[:, i : i + 16].toarray())
    assert abs(kr.sum(0)).max() < 1e-7
    return kr, dict(
        h_mm=h, nodes=len(pts), elements=len(cells), ports=n, meshed_mm2=area, physical_mm2=domain.area
    )


def assoc(b, posts):
    hits = {}
    for r, p in b.parts.items():
        for a in p.pads:
            if a.net == CORE:
                hits[r, a.number] = np.flatnonzero(
                    sh.contains_xy(a.copper(), *np.array([v.pos for v in posts]).T)
                )
    return hits


def barrel(v, h):
    return h * 1000 / (SIG * np.pi * WALL * (v.drill + WALL))


def grouped(ids, groups):
    """Identify electrical ports. The identity matrix maps the old nodes to the reduced nodes."""
    root = np.arange(ids)
    for g in groups:
        if len(g):
            root[np.isin(root, root[g])] = root[g[0]]
    return np.unique(root, return_inverse=True)[1]


def skin(t, w):
    gamma = np.sqrt(1j * w * MU * SIG)
    return gamma / np.tanh(gamma * t) / SIG


def pdn(b, s, posts, hits, K, nf=12001):
    src = np.concatenate([v for (ref, p), v in hits.items() if ref.startswith("L")])
    load = np.concatenate([v for (ref, p), v in hits.items() if ref == "U1"])
    assert len(src) == 84 and len(load) in (25, 61)
    ids = grouped(len(posts), [src, load] + list(hits.values()))
    projection = np.eye(ids.max() + 1)[ids]
    sheet = np.einsum("ji,jk->ik", projection, np.einsum("ij,jk->ik", K, projection))
    power, port = ids[src[0]], ids[load[0]]
    ground = [v for v in b.vias if v.net == GND]
    gz = np.array([v.pos for v in ground])
    caps = []
    table = PI_RED["AC_PDN"]["parameters"]["independent_scenario"]
    for r, p in sorted(b.parts.items()):
        if not r.startswith("C") or {a.net for a in p.pads} != {CORE, GND}:
            continue
        g, c = sorted(p.pads, key=lambda a: a.net)
        assert g.net == GND
        gv = np.flatnonzero(sh.contains_xy(g.copper(), *gz.T))
        cv = hits[r, c.number]
        _, i, j = min((math.dist(posts[i].pos, ground[j].pos), i, j) for i in cv for j in gv)
        core, ret = posts[i], ground[j]
        pair = ("In8.Cu", "In7.Cu") if p.layer == "F.Cu" else ("In11.Cu", "In12.Cu")
        hc, hg = [abs(s.z[k] - s.z[p.layer]) for k in pair]
        pitch = math.dist(core.pos, ret.pos)
        L = 0.2 * (hc + hg) * np.arccosh(pitch / np.sqrt(core.drill * ret.drill))
        R = 1000 * (barrel(core, hc) + barrel(ret, hg))
        C, esr, esl = table[p.value]
        caps.append((ids[i], C, esr + R, esl + L))
    # Distribute overlap capacitance by nearest via in a 0.35 mm quadrature.
    x, y = np.meshgrid(np.arange(0.175, 168, 0.35), np.arange(0.175, 69, 0.35))
    region = b.plane("In8.Cu").intersection(b.plane("In7.Cu"))
    sh.prepare(region)
    q = sh.contains_xy(region, x, y)
    nearest = cKDTree([v.pos for v in posts]).query(np.c_[x[q], y[q]])[1]
    cp = np.bincount(ids[nearest], minlength=len(sheet)) / len(nearest)
    cp *= 2 * constants.epsilon_0 * s.dk * region.area * 1e-6 / 38e-6
    f = np.geomspace(1e4, 30e6, nf)
    w = 2 * np.pi * f
    jw = 1j * w
    zsq = (skin(70e-6, w) + skin(12e-6, w) + jw * MU * 38e-6) / 2
    shunts = jw[:, None] * (1 - 1j * s.df) * cp
    shunts[:, power] += 1 / (0.00035 + jw * 0.85e-9)
    for node, C, R, L in caps:
        shunts[:, node] += 1 / (R * 1e-3 + jw * L * 1e-9 + 1 / (jw * C * 1e-6))
    I = np.eye(len(sheet))[:, port]
    z = np.empty(nf, complex)
    for i in range(0, nf, 32):
        sl = slice(i, i + 32)
        A = sheet[None, :, :] / zsq[sl, None, None]
        idx = np.arange(len(sheet))
        A[:, idx, idx] += shunts[sl]
        z[sl] = np.linalg.solve(A, I)[:, port]
    mag = np.abs(z) * 1e3
    print("PDN", len(caps), len(sheet), mag.max(), f[mag.argmax()], flush=True)
    return (
        dict(
            capacitors=len(caps),
            nodes=len(sheet),
            plane_nF=cp.sum() * 1e9,
            source_vias=len(src),
            U1_vias=len(load),
            peak_mOhm=mag.max(),
            peak_Hz=f[mag.argmax()],
            points=nf,
            limit_mOhm=2.55,
        ),
        f,
        mag,
    )


def surface(b, layer, posts, h):
    """P1 sheets from real top/bottom pours, annuli, pads and rounded conductor segments.
    Constrain each pad separately, including via rims in contact with that pad.
    """
    from types import SimpleNamespace

    pads = {
        (r, a.number): a for r, p in b.parts.items() for a in p.pads if a.net == CORE and a.layer == layer
    }
    lands = {k: p.copper() for k, p in pads.items()}
    regions = [geom for net, geom, _ in b.zones[layer] if net == CORE]
    regions += [sh.LineString([a, d]).buffer(w / 2) for a, d, w, net in b.tracks[layer] if net == CORE]
    merged = sh.union_all(regions + list(lands.values()) + [v.copper() for v in posts])
    n = len(posts)
    tree = cKDTree([v.pos for v in posts])
    labels = grouped(
        n + len(lands),
        [[n + k, *np.flatnonzero(sh.contains_xy(g, *tree.data.T))] for k, g in enumerate(lands.values())],
    )
    dof = labels.max() + 1
    pieces = []
    count = nodes = 0
    for piece in sh.get_parts(merged):
        ids = np.flatnonzero(sh.contains_xy(piece, *tree.data.T))
        mask = [k for k, p in enumerate(pads.values()) if piece.covers(sh.Point(p.pos))]
        if len(set(labels[[*ids, *[n + k for k in mask]]])) <= 1:
            continue
        holes = sh.union_all([sh.Point(posts[i].pos).buffer(posts[i].drill / 2, quad_segs=24) for i in ids])
        # h is already small on the surface. No additional interior patches.
        pts, cells, area = fem.mesh(piece.difference(holes), [SimpleNamespace(pos=(-10, -10))], h)
        mapping = np.full(len(pts), -1)
        for k in mask:
            g = list(lands.values())[k].buffer(1e-6)
            mapping[sh.contains_xy(g, *pts.T)] = labels[n + k]
        local = cKDTree(pts)
        for i in ids:
            rim = local.query_ball_point(posts[i].pos, posts[i].drill / 2 + 1e-6)
            assert len(rim) >= 8
            mapping[rim] = labels[i]
        new = (mapping < 0).sum()
        mapping[mapping < 0] = np.arange(new) + dof
        dof += new
        pieces.append(stiffness(pts, cells, area, mapping).tocoo())
        count += len(cells)
        nodes += len(pts)
    row, col, vals = [np.concatenate([getattr(mat, key) for mat in pieces]) for key in ["row", "col", "data"]]
    K = sparse.coo_matrix((vals, (row, col)), shape=(dof, dof)).tocsr()
    print(layer, dof, count, flush=True)
    return (
        K * SIG * b.cu[layer] * 0.001,
        labels[:n],
        dict(zip(pads, labels[n:])),
        dict(nodes=nodes, triangles=count, h_mm=h),
    )


def dc(b, s, posts, K, h):
    F, ft, pads, front = surface(b, "F.Cu", posts, h)
    B, bt, _, back = surface(b, "B.Cu", posts, h)
    inner = K * SIG * b.cu["In8.Cu"] * 0.001
    system = sparse.block_diag([F, inner, inner, B], format="csr")
    n = len(posts)
    nodes = [ft, F.shape[0] + np.arange(n), F.shape[0] + n + np.arange(n), F.shape[0] + 2 * n + bt]
    z = [s.z[k] for k in ("F.Cu", "In8.Cu", "In11.Cu", "B.Cu")]
    conduct = np.array([1 / barrel(v, dz) for dz in np.diff(z) for v in posts])
    edges = np.arange(len(conduct))
    D = sparse.coo_matrix(
        (np.repeat([1.0, -1.0], len(edges)), (np.tile(edges, 2), np.concatenate([*nodes[:-1], *nodes[1:]]))),
        shape=(len(edges), system.shape[0]),
    ).tocsr()
    system += D.T @ sparse.diags(conduct) @ D
    feed = {r: i for (r, p), i in pads.items() if r.startswith("L")}
    load = {p: i for (r, p), i in pads.items() if r == "U1"}
    assert len(load) == 67 and len(feed) == 4
    active = np.ones(system.shape[0], bool)
    active[list(feed.values())] = False
    rhs = np.zeros(len(active))
    np.add.at(rhs, list(load.values()), 60 / len(load))
    u = np.zeros_like(rhs)
    u[active] = sparse.linalg.spsolve(system[active][:, active], rhs[active])
    resid = system @ u - rhs
    assert abs(resid[active]).max() < 1e-6 and abs(resid[~active].sum() + 60) < 1e-6
    currents = conduct * (D @ u)
    worst = max(load, key=lambda p: u[load[p]])
    print("DC", worst, u[load[worst]] * 1000, flush=True)
    return dict(
        surface={"F.Cu": front, "B.Cu": back},
        load_A=60,
        balls=len(load),
        worst_ball="U1." + worst,
        worst_mV=u[load[worst]] * 1000,
        mean_mV=np.sum(rhs * u) / 60 * 1000,
        loss_W=np.sum(rhs * u),
        barrel_loss_W=np.sum(currents * (D @ u)),
        peak_barrel_A=abs(currents).max(),
        kcl_A=abs(resid[active]).max(),
        sources_A={r: -resid[i] for r, i in feed.items()},
        drop_mV={p: 1000 * u[i] for p, i in load.items()},
        limit_mV=25.5,
    )


# Odd/even quasi-static section. Geometrically graded vertices include
# every material boundary. Integrate electric energy on half cells.
def grid(breaks, step=0.00032):
    points = set(breaks)
    cuts = sorted(points)
    for a, b in zip(cuts, cuts[1:]):
        h = step
        while b - a > 2.3 * h:
            a += h
            b -= h
            points.update([a, b])
            h *= 1.145
        if b - a > 1.4 * h:
            points.add((a + b) / 2)
    return np.array(sorted(points))


@lru_cache(None)
def capacitance(outer, width, pitch, odd, mask=3.5, shrink=0.0):
    # Coordinates in mm. The near reference is below the conductor.
    h, t = (0.065, 0.035) if outer else (0.054, 0.012)
    a = (pitch - width) / 2 + shrink
    d = (pitch + width) / 2 - shrink
    bottom, top = shrink, t - shrink
    x = grid(
        [0.0, a, d, d + (1.6 if outer else 0.65)] + ([a - 0.01, d + 0.01] if outer and not shrink else [])
    )
    y = grid(
        [-h - shrink, bottom, top, 1.6 if outer else t + 0.136 + shrink]
        + ([0.01, t + 0.01] if outer and not shrink else [])
    )
    dx, dy = np.diff(x), np.diff(y)
    xx, yy = np.meshgrid(x, y)
    cu = (xx >= a) & (xx <= d) & (yy >= bottom) & (yy <= top)
    free = ~cu
    free[0] = False
    if odd:
        free[:, 0] = False
    if not outer:
        free[-1] = False
    idx = np.arange(xx.size).reshape(xx.shape)
    p = np.r_[idx[:, :-1].ravel(), idx[:-1].ravel()]
    q = np.r_[idx[:, 1:].ravel(), idx[1:].ravel()]
    live = free.ravel()

    def energy(eps):
        gx = eps * dy[:, None] / dx[None, :] / 2
        gy = eps * dx[None, :] / dy[:, None] / 2
        g = np.r_[
            (np.pad(gx, ((0, 1), (0, 0))) + np.pad(gx, ((1, 0), (0, 0)))).ravel(),
            (np.pad(gy, ((0, 0), (0, 1))) + np.pad(gy, ((0, 0), (1, 0)))).ravel(),
        ]
        A = sparse.coo_matrix((np.r_[g, g, -g, -g], (np.r_[p, q, p, q], np.r_[p, q, q, p]))).tocsr()
        v = cu.ravel().astype(float)
        v[live] = sparse.linalg.spsolve(A[live][:, live], -(A @ v)[live], permc_spec="MMD_AT_PLUS_A")
        return constants.epsilon_0 * np.sum(g * (v[p] - v[q]) ** 2)

    vacuum = energy(1.0)
    if shrink:
        return vacuum
    if not outer:
        return vacuum, 3.34 * vacuum
    X, Y = np.meshgrid(x[:-1] + dx / 2, y[:-1] + dy / 2)
    film = (Y <= 0.01) | ((X >= a - 0.01) & (X <= d + 0.01) & (Y <= t + 0.01))
    return vacuum, energy(np.where(Y < 0, 3.34, np.where(film, mask, 1.0)))


F = np.arange(4001) * 25e6
F[0] = 12.5e6
JW = 2j * np.pi * F
EPS = si.djordjevic(F, dict(dk=3.34, df=0.0037, ref_ghz=13.0))
RESIDUAL = 0.10


@lru_cache(None)
def line_kernel(outer, width, pitch, odd):
    c0, c = capacitance(outer, width, pitch, odd)

    def induct(shrink):
        return 1 / (constants.c**2 * capacitance(outer, width, pitch, odd, shrink=shrink))

    geom = (induct(0.0005) - induct(-0.0005)) / (1e-6 * MU)
    assert geom > 0
    L = 1 / (constants.c**2 * c0)
    series = JW * L + np.sqrt(
        (1 / (58e6 * width * (0.035 if outer else 0.012) * 1e-6)) ** 2 + JW * MU * geom**2 / 58e6
    )
    shunt = JW * (c0 + (c - c0) * (EPS - 1) / 2.34)
    return (
        np.sqrt(series * shunt) * 0.001,
        np.sqrt(series / shunt),
        2 * np.sqrt(L / c),
        np.sqrt(c / c0) / si.C,
    )


def intervals(t, other):
    ux, uy = (t.b[0] - t.a[0]) / t.mm, (t.b[1] - t.a[1]) / t.mm
    overlaps = []
    cuts = {0.0, t.mm}
    for u in other:
        if u.layer != t.layer or abs(uy * (u.b[0] - u.a[0]) - ux * (u.b[1] - u.a[1])) > 1e-6 * u.mm:
            continue
        p = round(abs(ux * (u.a[1] - t.a[1]) - uy * (u.a[0] - t.a[0])), 5)
        if p >= 1.5:
            continue
        a, b = sorted((x - t.a[0]) * ux + (y - t.a[1]) * uy for x, y in (u.a, u.b))
        a, b = max(0.0, a), min(t.mm, b)
        if b - a > 1e-5:
            overlaps.append((a, b, p))
            cuts.update([a, b])
    cuts = sorted(cuts)
    for a, b in zip(cuts, cuts[1:]):
        if b - a > 1e-10:
            yield b - a, min([p for i, j, p in overlaps if i <= (a + b) / 2 <= j] + [3.0])


def path(s, leg):
    for n in leg["nets"]:
        tracks = s.tracks[n]
        assert all(a.b == b.a for a, b in zip(tracks, tracks[1:]))
        other = s.tracks[n[:-1] + ("N" if n.endswith("_P") else "P")]
        vias = {v.xy: v for v in s.vias[n]}
        if tracks[0].a in vias:
            yield "via", vias.pop(tracks[0].a), True
        for t in tracks:
            for length, pitch in intervals(t, other):
                yield "trace", t.layer, t.w, pitch, length
            if t.b in vias:
                yield "via", vias.pop(t.b), not t.layer.startswith("In")
        assert not vias


def transmission(s, pair, residual, odd=True, widths=None):
    ref = 85 if pair["name"].startswith("PCIE") else 100
    legs = []
    for side in ["p", "n"]:
        chain = (1.0, 0.0, 0.0, 1.0)
        delay = weighted = length = 0.0
        for event in path(s, pair[side]):
            if event[0] == "via":
                _, v, enter = event
                delay += s.span(v) * np.sqrt(s.dk) / si.C
                prm = dict(
                    dk=s.dk,
                    df=s.df,
                    ref_ghz=13.0,
                    antipad_mm=0.70,
                    backdrill_residual_mm=residual if stub_length(s, v) >= 0.30 else None,
                )
                block = si.via_model(s, v, prm, F, enter)
            else:
                _, layer, w, pitch, d = event
                w = (widths or {}).get(w, w)
                gamma, z, zstatic, ps = line_kernel(not layer.startswith("In"), w, pitch, odd)
                delay += ps * d
                weighted += zstatic * d
                length += d
                block = si.through(gamma * d, z)
            chain = si.cascade(chain, block)
        left, through, right = si.scattering(chain, ref / 2)
        legs.append(
            (
                np.stack([left, through, through, right], axis=1).reshape(-1, 2, 2),
                delay,
                weighted / length,
                length,
            )
        )
    return tuple((p + n) / 2 for p, n in zip(*legs))


def tdr(data, ref, flight):
    n = 80000
    w = np.exp(-0.5 * (2 * np.pi * F * 15e-12 / 2.563) ** 2)
    h = np.fft.fftshift(np.fft.irfft(data[:, 0, 0] * w, n))
    rho = np.cumsum(h)
    z = ref * (1 + rho) / (1 - rho)
    t = (np.arange(n) - n // 2) * 0.5
    return t, z, np.median(z[(t > 200) & (t < 700)]), np.median(z[(t > 0.4 * flight) & (t < 1.6 * flight)])


def ipc_verify(file, b, tree, negative_control=False):
    """Independent three-way package/PinRef/board comparison in IPC Y-up space."""
    ns = "{http://webstds.ipc.org/2581}"
    root = ET.parse(file).getroot()
    assert root.get("revision") == "C"

    def location(node):
        p = node.find(ns + "Location")
        return float(p.get("x")), float(p.get("y"))

    packages = {
        p.get("name"): {a.get("number"): location(a) for a in p.findall(ns + "Pin")}
        for p in root.iter(ns + "Package")
    }
    world = {}
    components = set()
    for item in root.iter(ns + "Component"):
        ref = item.get("refDes")
        assert ref not in components
        components.add(ref)
        x, y = location(item)
        xf = item.find(ns + "Xform")
        deg, mirror = (
            (0, False) if xf is None else (float(xf.get("rotation", "0")), xf.get("mirror") == "true")
        )
        assert (deg, mirror) in [(0, False), (180, True)]
        # A backside placement mirrors X and rotates 180 degrees about Z.
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        for number, (a, d) in packages[item.get("packageRef")].items():
            a = -a if mirror else a
            world[ref, number] = (x + a * c - d * s, y + a * s + d * c)
    assert components == set(b.parts)
    expected = {(ref, p.number): p for ref, m in b.parts.items() for p in m.pads if p.number}
    copper = defaultdict(list)
    for layer in root.iter(ns + "LayerFeature"):
        face = layer.get("layerRef")
        if face not in b.layers:
            continue
        for group in layer.findall(ns + "Set"):
            for land in group.findall(ns + "Pad"):
                pin = land.find(ns + "PinRef")
                if pin is None:
                    continue
                key = pin.get("componentRef"), pin.get("pin")
                copper[key].append((face, group.get("net"), location(land)))
    diffs = []
    for key, p in expected.items():
        xy_board = p.pos[0], -p.pos[1]
        if (
            key not in world
            or key not in copper
            or math.dist(xy_board, world[key]) > 1e-6
            or not any(p.layer in (face, "*.Cu") for face, _, _ in copper[key])
            or any(
                net != p.net
                or math.dist(xy_board, pos) > 1e-6
                or math.dist(world[key], pos) > 1e-6
                or p.layer not in (face, "*.Cu")
                for face, net, pos in copper[key]
            )
        ):
            diffs.append([key, xy_board, world.get(key), copper.get(key)])
    if negative_control:
        wrong = {(f"C{i}", pin) for i in range(418, 430) for pin in ("1", "2")}
        assert {key for key, *_ in diffs} == wrong, (len(diffs), diffs[:4])
    else:
        assert not diffs, (len(diffs), diffs[:4])
    # KiCad assigns local numbers to paste apertures and NPTH mechanical features.
    # Those features have no electrical PinRef. Check their package positions too.
    auxiliary = Counter()
    for fp in children(tree, "footprint"):
        ref = next(v[2] for v in children(fp, "property") if v[1] == "Reference")
        for p in children(fp, "pad"):
            if p[1]:
                continue
            px, py = xy(fp)
            dx, dy = xy(p)
            auxiliary[ref, round(px + dx, 6), round(-py - dy, 6)] += 1
    extras = Counter(
        (key[0], round(x, 6), round(y, 6)) for key, (x, y) in world.items() if key not in expected
    )
    assert extras == auxiliary and sum(extras.values()) == 12, (extras, auxiliary)
    assert not (set(copper) - set(expected)), list(set(copper) - set(expected))[:5]
    return dict(
        revision="C",
        sha256=digest(file),
        components=len(components),
        numbered_pins=len(expected),
        physical_copper_pinrefs=sum(map(len, copper.values())),
        auxiliary_paste_or_NPTH=sum(extras.values()),
        mismatches=len(diffs),
        C418_C429=sum(k[0] in {f"C{i}" for i in range(418, 430)} for k in expected),
        tolerance_mm=0.000001,
        method="Component Xform + Package.Pin vs every copper PinRef position, layer, net and source pad. No third-party CAM importer.",
    )


def negative_control():
    previous, _, source = load(PREV)
    xml = RELEASE.parent / "rev04/manufacturing/ipc2581" / (PREV.stem + ".xml")
    assert digest(PREV) == PREV_SHA
    return ipc_verify(xml, previous, source, negative_control=True)


def stub_length(s, v):
    return round(s.z["B.Cu"] - s.z["F.Cu"] - s.span(v), 6)


def drilling(b, s):
    # Entrance-side checks include every foreign signal track, component
    # land, through land and saved plane. Keep absent XY contacts explicit.
    zones = {k: sh.union_all([z[1] for z in zs]) for k, zs in b.zones.items()}
    objects = [(p.layer, p.copper()) for p in b.pads + b.vias]
    objects.extend(
        (k, sh.LineString([a, d]).buffer(w / 2)) for k, ts in b.tracks.items() for a, d, w, n in ts
    )
    tree = sh.STRtree([geom for _, geom in objects])
    rows = []
    for v in sorted(s.high_vias, key=lambda v: (v.net, v.xy)):
        if not v.net.startswith(("PCIE", "QSFP")) or stub_length(s, v) < 0.30:
            continue
        top = v.contacts[0] != "F.Cu"
        tap = v.contacts[0] if top else v.contacts[-1]
        stop = s.z[tap] + (-1 if top else 1) * RESIDUAL
        depth = stop if top else b.thickness - stop
        swept = [k for k in b.layers if (s.z[k] < stop if top else s.z[k] > stop)]
        point = sh.Point(v.xy)
        gaps = [point.distance(zones[k]) for k in swept if k in zones]
        for i in tree.query(point.buffer(0.65)):
            k, g = objects[i]
            if k == "*.Cu" and math.dist(g.centroid.coords[0], v.xy) < 1e-6:
                continue
            if k in swept or k in ("*.Cu", "NPTH"):
                gaps.append(point.distance(g))
        gap = min(gaps) - 0.20
        rows.append(
            [
                v.net,
                *v.xy,
                "F" if top else "B",
                tap,
                v.drill,
                0.4,
                stub_length(s, v),
                round(depth, 5),
                RESIDUAL,
                0.05,
                0.03,
                round(gap, 5),
            ]
        )
    assert min(r[-1] for r in rows) >= 0.075, sorted(rows, key=lambda r: r[-1])[:3]

    def save(name, fields, data):
        with (MFG / name).open("w", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(fields.split())
            w.writerows(data)

    save(
        "BACKDRILL_TABLE.csv",
        "net X_mm Y_down_mm entry_side retain_layer hole_mm tool_mm initial_stub_mm depth_from_mask_mm target_residual_mm depth_tol_mm radial_registration_mm nominal_edge_clearance_mm",
        rows,
    )
    smd = [
        (ref, p) for ref, m in b.parts.items() for p in m.pads if p.layer in ("F.Cu", "B.Cu") and ref != "J1"
    ]
    pads = sh.STRtree([p.copper() for _, p in smd])
    vip = []
    bd = {(r[1], r[2]): r for r in rows}
    for v in sorted(b.vias, key=lambda v: v.pos):
        hits = sorted(
            [smd[i] for i in pads.query(sh.Point(v.pos), predicate="intersects")], key=lambda x: x[0]
        )
        if not hits:
            continue
        drill = bd.get(v.pos)
        assert all(p.net == v.net and (not drill or p.layer[0] != drill[3]) for r, p in hits)
        vip.append(
            [
                v.net,
                *v.pos,
                v.drill,
                v.size[0],
                "|".join(f"{ref}.{p.number}/{p.layer}" for ref, p in hits),
                drill[3] if drill else "",
            ]
        )
    save("VIPPO_TABLE.csv", "net X_mm Y_down_mm hole_mm pad_mm contacts backdrill_entry", vip)
    save(
        "REV05_BOM_DELTA.csv",
        "reference value side X_mm Y_down_mm",
        [
            [r, p.value, p.layer, *p.pos]
            for r, p in b.parts.items()
            if r.startswith("C") and int(r[1:]) >= 463
        ],
    )
    return dict(
        backdrills=len(rows),
        entry=Counter(r[3] for r in rows),
        VIPPO_centers=len(vip),
        VIPPO_backdrilled=sum(bool(r[-1]) for r in vip),
        min_tool_edge_mm=min(r[-1] for r in rows),
        max_serial_stub_mm=max(
            stub_length(s, v) if v.xy not in bd else RESIDUAL
            for v in s.high_vias
            if v.net.startswith(("PCIE", "QSFP"))
        ),
    )


def touchstone(name, odd, even, ref):
    """Single-ended ordering 1/2 = +/− connector, 3/4 = +/− ASIC."""
    folder = RELEASE / "si/touchstone"
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / (name + ".s4p")
    s = np.zeros((len(F), 4, 4), complex)
    s[:, ::2, ::2] = s[:, 1::2, 1::2] = (even + odd) / 2
    s[:, ::2, 1::2] = s[:, 1::2, ::2] = (even - odd) / 2
    assert np.linalg.svd(s, compute_uv=False).max() <= 1 + 1e-9
    values = s.reshape(len(F), 16)
    rows = np.empty((len(F), 33))
    rows[:, 0] = F
    rows[:, 1::2], rows[:, 2::2] = values.real, values.imag
    with file.open("w", encoding="ascii") as stream:
        stream.write(f"! AX16 Rev 0.5 {name}, ports 1 2 connector P N, 3 4 ASIC P N\n")
        stream.write("! Symmetric modal screen, ideal series AC blocks, no package or connector models\n")
        stream.write(f"# Hz S RI R {ref / 2:g}\n")
        for row in rows:
            v = row[1:].reshape(4, 8)
            stream.write(
                "".join(
                    (f"{row[0]:.0f} " if not i else "  ") + " ".join(f"{x:.10e}" for x in r) + "\n"
                    for i, r in enumerate(v)
                )
            )
    check = si.rf.Network(str(file))
    np.testing.assert_allclose(check.s, s, atol=1e-10)
    assert np.all(check.z0 == ref / 2) and np.allclose(check.f, F)
    return digest(file)


def eye(data, ref, eq):
    old = si.EYE
    try:
        si.EYE = dict(r4.ORIGINAL, **(r4.PRESET if ref == 85 else r4.OPTICAL_PRESET))
        return si.eye(data[: len(si.F)], eq)
    finally:
        si.EYE = old


def eye_plot(data, name):
    fig = plt.figure(figsize=(16, 8))
    fig.text(
        0.06,
        0.91,
        "NOVA     /     AX16      •      REV 0.5        /        32 GT/s        +        PRBS15",
        family="monospace",
        color=si.ICE,
        fontsize=14,
    )
    fig.text(0.06, 0.81, name + "   /   Receiver eye at the ASIC", fontsize=28, weight="bold")
    for i in (0, 1):
        ax = fig.add_axes([0.06 + 0.48 * i, 0.28, 0.41, 0.41])
        metrics, wave, worst = eye(data, 85, i)
        counts = np.array([np.histogram(y, bins=360, range=(-520, 520))[0] for y in wave.T])
        counts = np.roll(np.tile(counts, (2, 1)), 32, axis=0)
        color = [si.FIRE, si.ICE][i]
        cmap = si.LinearSegmentedColormap.from_list("scope", [si.BG, "#183b62", color, "#fffade"])
        ax.imshow(
            np.log1p(counts.T),
            cmap=cmap,
            aspect="auto",
            origin="lower",
            extent=(-1 - 1 / 128, 1 - 1 / 128, -520, 520),
            interpolation="bicubic",
        )
        ax.set(xlabel="Phase (UI)", ylabel="Differential voltage (mV)", xlim=(-1, 1))
        ax.set_title(["Uncorrected", "CTLE + five-tap DFE"][i], loc="left", color=color, fontsize=15)
        for sign in (-1, 1):
            ax.plot(np.arange(64) / 64 - 0.5, sign * worst, color="white", lw=1, ls="--")
        fig.text(
            0.06 + 0.48 * i,
            0.14,
            f"{metrics['height_mv']:.1f} mV    /    {metrics['width_ui']:.3f} UI",
            color=color,
            fontsize=19,
        )
    fig.text(
        0.06,
        0.05,
        "1–99% opening    •    800 mVpp    /    6 mV RMS noise    /    0.6 ps RMS jitter    •    Dashed lines show the noiseless ISI bound. No BER inference.",
        fontsize=11,
    )
    fig.savefig(FIG / "eye_32gt_rev05.png", dpi=240)
    plt.close(fig)


def serial_sweep(s, rev05):
    timing = s.timing()
    result = {}
    for pair in timing["pcie"] + timing["qsfp28"]:
        name = pair["name"]
        ref = 85 if name.startswith("PCIE") else 100
        tol = 3 if ref == 85 else 5
        data, flight, z, l = transmission(s, pair, RESIDUAL if rev05 else None)
        t, v, med, route = tdr(data, ref, flight)
        loss = -si.db(data[:, 1, 0])
        j = np.argmax(loss[4:641]) + 4
        row = dict(
            reference_ohm=ref,
            static_ohm=z,
            tdr_fixed_ohm=med,
            tdr_route_ohm=route,
            skew_ps=pair["skew_ps"],
            flight_ps=flight,
            trace_mm=l,
            path_mm=pair["mean_mm"],
            IL_16GHz_dB=loss[640],
            IL_15p25GHz_dB=loss[610],
            peak_loss_dB=loss[j],
            peak_GHz=F[j] / 1e9,
            S11_15p25GHz_dB=si.db(data[610, 0, 0]),
            tdr_pass=max(abs(med - ref), abs(route - ref)) <= tol,
            static_pass=abs(z - ref) <= tol,
        )
        if name == "QSFP2_RX1":
            row["loss_14_16GHz_25MHz_dB"] = loss[560:641].tolist()
            if rev05:
                nodrill = transmission(s, pair, None)[0]
                row["without_backdrill_15p25GHz_dB"] = -si.db(nodrill[610, 1, 0])
        if rev05:
            even = transmission(s, pair, RESIDUAL, False)[0]
            row["s4p_sha256"] = touchstone(name, data, even, ref)
            row["eye_32GTs"] = eye(data, ref, True)[0]
            if name == "PCIE_RX14":
                row["raw_eye_32GTs"] = eye(data, ref, False)[0]
                eye_plot(data, name)
        print(name, round(z, 2), round(med, 2), round(route, 2), round(loss[j], 3), flush=True)
        result[name] = row
    assert len(result) == 49
    return result


def other_channels(b, s):
    rows = {}
    for n in sorted(s.hs):
        if not n.startswith("DDR5_") or re.fullmatch(r"DDR5_(DQS\d|CK)_N", n):
            continue
        leg = r4.memory_leg(s, n)
        ref = 80 if n.endswith("_P") else 40
        params = r4.material(b, s)
        if ref == 40:
            data, _ = r4.channel(s, leg, params, ref, True)
        else:
            data, _, _ = r4.differential(s, s.pair(n[:-2]), params, ref)
        rows[n if ref == 40 else n[:-2]] = dict(
            flight_ps=leg["flight_ps"],
            length_mm=leg["path_mm"],
            **r4.waveform_metrics(data, ref, leg["flight_ps"], 3.2),
        )
    assert len(rows) == 55
    return rows


def broadside(s):
    """Crossing-aware first-order integral, including nonparallel end effects.
    Limit to adjacent QSFP layers and the red-team DDR5 victim pair."""
    before, _ = r4.launch_delays(s)
    names = sorted({t.net[:-2] for t in s.high_tracks if t.net.startswith("QSFP")})
    pools = {
        n: [t for leg in ("_P", "_N") for t in s.tracks[n + leg] if t.layer.startswith("In")] for n in names
    }
    checks = [
        (n, m)
        for n in names
        for m in names
        if n < m and abs(s.stack.index(pools[n][0].layer) - s.stack.index(pools[m][0].layer)) == 1
    ]
    result = {}
    total = over = 0.0
    cross = 0
    for n, m in [*checks, ("DDR5_CA0", "DDR5_DQ10")]:
        serial = n.startswith("QSFP")
        a, b = (pools[n], pools[m]) if serial else (s.tracks[n], s.tracks[m])
        freq = np.arange(1, 161 if serial else 33) * 1e8
        intersections = set()
        copper = close = 0.0
        for t in a:
            for u in b:
                r = r4.parallel(t, u)
                if r:
                    if r[1] < 0.24 - 1e-8:
                        close += r[0].length
                    if r[1] < (t.w + u.w) / 2 - 1e-8:
                        copper += r[0].length
                elif t.line.intersects(u.line):
                    intersections.add((t.net, u.net, *np.round(t.line.intersection(u.line).coords[0], 6)))
        if serial:
            cross += len(intersections)
            total += close
            over += copper
        # kC=kL for homogeneous stripline, center separation 82 um.
        pitch = np.r_[np.arange(0, 0.201, 0.01), np.arange(0.22, 0.851, 0.03)]
        k = []
        for p in pitch:
            ce, co = [v[2] for v in si.section(0.012, 0.054, 0.054, 0.082, round(p, 5), a[0].w, s.dk)]
            k.append((co - ce) / (co + ce))

        def samples(ts):
            points = []
            for t in ts:
                count = math.ceil(t.mm / 0.01)
                start = np.array(t.a)
                direction = (np.array(t.b) - start) / t.mm
                step = t.mm / count
                length = (np.arange(count) + 0.5) * step
                points.append(
                    np.c_[
                        start + length[:, None] * direction,
                        np.tile(direction, (count, 1)),
                        before[id(t)] + length * np.sqrt(s.dk) / si.C,
                        np.full(count, step),
                    ]
                )
            return np.vstack(points)

        accum = np.zeros(2400)
        for tn in sorted({t.net for t in a}):
            x = samples([t for t in a if t.net == tn])
            for un in sorted({u.net for u in b}):
                y = samples([u for u in b if u.net == un])
                sign = (0.5 if tn[-1] == un[-1] else -0.5) if serial else 1.0
                for p, q in [(x, y), (y, x)]:
                    gap, idx = cKDTree(q[:, :2]).query(p[:, :2])
                    near = q[idx]
                    dot = (p[:, 2:4] * near[:, 2:4]).sum(1)
                    gain = (
                        sign
                        * 0.25
                        * p[:, 5]
                        * np.sqrt(s.dk)
                        / si.C
                        * np.interp(gap, pitch, k, right=0)
                        * (1 + dot)
                    )
                    np.add.at(accum, np.rint((p[:, 4] + near[:, 4]) * 2).astype(int), gain)
        sel = np.flatnonzero(accum)
        jw = 2j * np.pi * freq * 1e-12
        values = jw * np.sum(np.exp(-jw[:, None] * sel * 0.5) * accum[sel], axis=1)
        peak = int(np.argmax(abs(values)))
        result[n + " / " + m] = dict(
            crossings=len(intersections),
            overlap_mm=copper,
            parallel_lt240um_mm=close,
            NEXT_dB=si.db(values[peak]) if sel.size else None,
            GHz=freq[peak] / 1e9,
        )
    return dict(
        adjacent_QSFP_crossings=cross,
        parallel_lt240um_mm=total,
        copper_overlap_mm=over,
        pairs=result,
        scope="Adjacent QSFP inner layers and DDR5 CA0/DQ10. Bidirectional nearest 10 um midpoint samples, 0.5 ps bins. Quasi-static even/odd k, magnetic term scaled by tangent dot product. Screening, no compliance limit.",
    )


def pi(b, s, fine=True):
    posts = [v for v in b.vias if v.net == CORE]
    K, mesh = plane_ports(b, posts, 0.30 if fine else 0.46)
    ac, f, mag = pdn(b, s, posts, assoc(b, posts), K, 12001 if fine else 3001)
    direct = dc(b, s, posts, K, 0.065 if fine else 0.085)
    return dict(DC=direct, AC=ac, mesh=mesh), f, mag


def verify_si(s, serial):
    g = cKDTree([v.xy for v in s.vias[GND]])
    distance = g.query([v.xy for v in s.high_vias])[0]
    results = {}
    for family in ("PCIE", "QSFP"):
        rows = [v for n, v in serial.items() if n.startswith(family)]
        summary = {}
        for field in ("static_ohm", "tdr_fixed_ohm", "tdr_route_ohm", "peak_loss_dB", "skew_ps"):
            vals = [r[field] for r in rows]
            summary[field] = [min(vals), max(vals)]
        if "eye_32GTs" in rows[0]:
            summary["min_eye_height_mv"] = min(v["eye_32GTs"]["height_mv"] for v in rows)
            summary["min_eye_width_ui"] = min(v["eye_32GTs"]["width_ui"] for v in rows)
        results[family] = dict(
            count=len(rows),
            failures=sum(not v["tdr_pass"] for v in rows),
            static_failures=sum(not v["static_pass"] for v in rows),
            **summary,
        )
    results["return_vias"] = dict(
        total=len(distance), max_mm=distance.max(), over_1p2_mm=int((distance > 1.2).sum())
    )
    return results


def numeric():
    runs = {}
    curves = {}
    for path, rev in [(PREV, "rev04"), (PCB, "rev05")]:
        board, s, _ = load(path)
        newer = rev == "rev05"
        power, f, mag = pi(board, s)
        coarse, _, _ = pi(board, s, False)
        curves[rev] = (f, mag)
        serial = serial_sweep(s, newer)
        runs[rev] = dict(
            board=str(path.relative_to(ROOT)),
            board_sha256=digest(path),
            counts=s.counts,
            pi=power,
            pi_coarse=coarse,
            serial=serial,
            si_summary=verify_si(s, serial),
            crossings=broadside(s),
        )
        if newer:
            runs[rev].update(
                ddr5=other_channels(board, s),
                parallel_coupling=r4.coupling(s),
                dfm=dfm.audit(board),
                min_width_mm=min(t.w for ts in s.tracks.values() for t in ts),
                stackup=dict(
                    copper_mm=s.t, center_z_mm=s.z, dielectric_mm=s.gaps, thickness_mm=board.thickness
                ),
            )
    return runs, curves


def cam(b, tree):
    from pypdf import PdfReader

    reports = {}
    for name in ["drc_raw", "drc_refilled", "drc_parity", "erc"]:
        r = json.loads((MFG / (name + ".json")).read_text())
        assert not r["ignored_checks"] and set(r["included_severities"]) == {"warning", "error", "exclusion"}
        assert r["kicad_version"] == "10.0.6"
        entries = (
            [v for page in r["sheets"] for v in page["violations"]] if name == "erc" else r["violations"]
        )
        assert not entries and not r.get("schematic_parity") and not r.get("unconnected_items")
        reports[name] = dict(errors=0, warnings=0, exclusions=0, ignored_checks=[], kicad=r["kicad_version"])
        if name != "erc":
            reports[name]["unconnected"] = len(r["unconnected_items"])
        if name == "drc_parity":
            reports[name]["schematic_parity"] = len(r["schematic_parity"])
    assert len(r["sheets"]) == 8
    components = {}
    for fp in children(tree, "footprint"):
        ref = next(v[2] for v in children(fp, "property") if v[1] == "Reference")
        components[ref] = fp[1]
        court = prop(fp, "layer")[0] + ".CrtYd"
        assert any(isinstance(i, list) and i[0].startswith("fp_") and prop(i, "layer") == court for i in fp)
        assert (PCB.parent / "schematics/NOVA04.pretty" / (fp[1].split(":")[1] + ".kicad_mod")).is_file()
    xml = ET.parse(MFG / "schematic_netlist.xml")
    assert {p.get("ref"): p.findtext("footprint") for p in xml.findall("components/comp")} == components
    assert {p.get("ref"): p.findtext("value") for p in xml.findall("components/comp")} == {
        r: m.value for r, m in b.parts.items()
    }
    expected = {(r, p.number): p for r, m in b.parts.items() for p in m.pads if p.number}
    netlist = {
        (i.get("ref"), i.get("pin")): n.get("name")
        for n in xml.findall("nets/net")
        for i in n.findall("node")
    }
    assert netlist == {k: p.net for k, p in expected.items()} and len(netlist) == len(
        xml.findall("nets/net/node")
    )
    gerbers = sorted((MFG / "gerbers").glob("*.gbr"))
    assert len(gerbers) == 27
    job = json.loads(next((MFG / "gerbers").glob("*.gbrjob")).read_text())
    assert job["GeneralSpecs"]["ProjectId"]["Revision"] == "REV 0.5"
    assert job["GeneralSpecs"]["BoardThickness"] == b.thickness and job["GeneralSpecs"]["LayerNumber"] == 20
    matched = set()
    for side in ["F", "B"]:
        gerber = (MFG / f"gerbers/{PCB.stem}-{side}_Cu.gbr").read_text()
        assert "%FSLAX46Y46*%" in gerber and "%MOMM*%" in gerber
        for block in gerber.split("%TO.P,")[1:]:
            key = tuple(block.split("*%", 1)[0].split(",")[:2])
            if not key[1]:
                continue
            pad = expected[key]
            point = re.search(r"X(-?\d+)Y(-?\d+)D03\*", block)
            assert (
                point
                and pad.layer in ("*.Cu", side + ".Cu")
                and math.dist(pad.pos, (int(point[1]) / 1e6, -int(point[2]) / 1e6)) < 1e-6
            ), (key, pad, block[:120])
            matched.add(key)
    assert matched == set(expected), set(expected) - matched
    holes = {}
    for kind in ("PTH", "NPTH"):
        source = (MFG / f"drill/{PCB.stem}-{kind}.drl").read_text()
        coord = Counter((float(x), -float(y)) for x, y in re.findall(r"(?m)^X([-\d.]+)Y([-\d.]+)", source))
        compare = Counter(
            p.pos for p in b.pads + b.vias if p.drill and (p.layer == "NPTH") == (kind == "NPTH")
        )
        delta, nearest = cKDTree(list(compare)).query(list(coord))
        assert len(coord) == len(compare) == len(set(nearest)) == sum(compare.values()) == sum(coord.values())
        assert delta.max() <= 0.000708  # metric Excellon XY rounded to 1 um per axis
        holes[kind] = sum(coord.values())
    pdf = MFG / (SCH.stem + "_schematics.pdf")
    pages = PdfReader(pdf).pages
    assert len(pages) == 8 and all(len(p.get_contents().get_data()) > 1000 for p in pages)
    model = MECH / "nova_ax16_20l_rev05.step"
    content = model.read_bytes()
    assert content.startswith(b"ISO-10303-21;") and content.rstrip().endswith(b"END-ISO-10303-21;")
    assert content.count(b"MANIFOLD_SOLID_BREP") > 2000
    return dict(
        reports=reports,
        courtyards=len(components),
        footprint_variants=len(set(components.values())),
        references=len(components),
        netlist_numbered_pads=len(netlist),
        pad_net_differences=0,
        IPC2581=ipc_verify(MFG / "ipc2581" / (PCB.stem + ".xml"), b, tree),
        rev04_IPC_negative_control=negative_control(),
        gerbers=len(gerbers),
        gerber_outer_pad_matches=len(matched),
        drill_hits=holes,
        pdf_pages=len(pages),
        pdf_sha256=digest(pdf),
        step_bytes=len(content),
        step_sha256=digest(model),
        step_brep_definitions=content.count(b"MANIFOLD_SOLID_BREP"),
    )


def evolution(runs, curves, summary):
    """Compare equivalent historical geometry separately from changes to the solver."""
    from matplotlib.patches import FancyBboxPatch
    from matplotlib.lines import Line2D

    fig = plt.figure(figsize=(16, 9), dpi=240, facecolor=si.BG)

    def label(x, y, txt, size=11, c=si.TEXT, b=False, mono=False, align="left"):
        fig.text(
            x,
            y,
            txt,
            fontsize=size,
            color=c,
            weight="bold" if b else "normal",
            family="DejaVu Sans Mono" if mono else "DejaVu Sans",
            ha=align,
            va="center",
        )

    def rule(x1, x2, y, color="#25405b"):
        fig.add_artist(Line2D([x1, x2], [y, y], transform=fig.transFigure, color=color, lw=0.9))

    label(
        0.045,
        0.944,
        "NOVA   /   AX16      +      20-LAYER ACCELERATOR      /      DESIGN REVIEW",
        11,
        si.ICE,
        True,
        True,
    )
    label(0.955, 0.944, "01   —   05     /     2026.12", 10, si.SUB, False, True, "right")
    label(0.043, 0.869, "Five revisions of a PCIe Gen5 board", 28, si.TEXT, True)
    label(0.955, 0.864, "Rev 0.5     /     Nominal simulation", 12, si.ICE, False, False, "right")
    rule(0.045, 0.955, 0.808)
    rows = [
        ("via_count", "Plated vias", "{:,.0f}", 1),
        ("min_track_width_mm", "Minimum trace  /  µm", "{:.1f}", 1000),
        ("sub_3mil", "Segments under 3 mil", "{:,.0f}", 1),
        ("missing_return_vias", "Returns beyond 1.2 mm", "{:,.0f}", 1),
        ("max_mirror_delta_pp", "Mirror imbalance  /  pp", "{:.3f}", 1),
    ]
    names = ["rev0" + str(i) for i in range(1, 6)]
    for i, name in enumerate(names):
        x = 0.335 + i * 0.137
        if i == 4:
            fig.add_artist(
                FancyBboxPatch(
                    (x - 0.068, 0.506),
                    0.136,
                    0.275,
                    transform=fig.transFigure,
                    boxstyle="round,pad=.005,rounding_size=.014",
                    facecolor="#10333f",
                    edgecolor="none",
                    zorder=-1,
                )
            )
        label(x, 0.757, "REV 0." + str(i + 1), 12, si.ICE if i == 4 else si.SUB, True, True, "center")
        for j, (field, title, fmt, scale) in enumerate(rows):
            y = 0.709 - 0.045 * j
            if i == 0:
                label(0.045, y, title, 11, si.SUB)
            val = summary[field][name] * scale
            color = si.ICE if i == 4 else si.FIRE if j in (2, 3) and val else si.TEXT
            label(x, y, fmt.format(val), 12, color, i == 4, True, "center")
    rule(0.045, 0.955, 0.48)
    label(0.045, 0.44, "Rev 0.4 and 0.5 recomputed under identical assumptions", 14, si.TEXT, True)
    for i, c in enumerate((si.FIRE, si.ICE)):
        x = 0.772 + 0.1 * i
        rule(x, x + 0.022, 0.44, c)
        label(x + 0.029, 0.44, "Rev 0." + str(i + 4), 11, c, True)
    charts = [
        (0.067, 0.215, "Core drop  /  mV", "85 °C   ·   60 A across 67 balls"),
        (0.369, 0.246, "PDN impedance  /  mΩ", "Frequency (MHz)   ·   85 °C"),
        (0.699, 0.251, "QSFP2_RX1 loss  /  dB", "Frequency (GHz)   ·   100 Ω"),
    ]
    for idx, (x, w, title, xtitle) in enumerate(charts):
        ax = fig.add_axes((x, 0.136, w, 0.211))
        ax.set_facecolor("#0c1c30")
        for k in ax.spines.values():
            k.set_visible(False)
        ax.tick_params(labelsize=9, colors=si.SUB, length=0, pad=5)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#233851", lw=0.75)
        ax.set_xlabel(xtitle, labelpad=7, fontsize=10, color=si.SUB)
        ax.set_title(title, loc="left", pad=9, fontsize=13, color=si.TEXT, weight="bold")
        for i, tag in enumerate(names[-2:]):
            c = [si.FIRE, si.ICE][i]
            if idx == 0:
                drop = runs[tag]["pi"]["DC"]["worst_mV"]
                ax.bar(i, drop, color=c, width=0.49)
                ax.text(i, drop + 1.35, f"{drop:.2f}", ha="center", color=c, weight="bold", size=10)
            elif idx == 1:
                f, z = curves[tag]
                ax.semilogx(f / 1e6, z, c=c, lw=2)
            else:
                data = runs[tag]["serial"]["QSFP2_RX1"]["loss_14_16GHz_25MHz_dB"]
                ax.plot(np.linspace(14, 16, 81), data, c=c, lw=2)
                ax.plot([15.25], [data[50]], "o", color=c, ms=5)
                ax.text(15.33, data[50] + 0.1, f"{data[50]:.2f}", color=c, weight="bold", size=10)
        if idx == 0:
            ax.set(
                xlim=(-0.6, 1.6),
                ylim=(0, 43),
                yticks=[0, 10, 20, 30, 40],
                xticks=[0, 1],
                xticklabels=["0.4", "0.5"],
            )
        elif idx == 1:
            ax.set(
                xlim=(0.01, 30),
                ylim=(0, 3.08),
                yticks=[0, 1, 2, 3],
                xticks=[0.01, 0.1, 1, 10, 30],
                xticklabels=["0.01", "0.1", "1", "10", "30"],
            )
        else:
            ax.set(xlim=(14, 16), ylim=(1, 7.4), yticks=[2, 4, 6], xticks=[14, 14.5, 15, 15.5, 16])
        if idx < 2:
            target = [25.5, 2.55][idx]
            ax.axhline(target, ls=(0, (4, 3)), lw=1, color="#ffcf83")
            ax.text(
                0.945,
                target + 0.035 * ax.get_ylim()[1],
                str(target) + " limit",
                ha="right",
                color="#ffcf83",
                fontsize=8.5,
                transform=ax.get_yaxis_transform(),
            )
    rule(0.045, 0.955, 0.057)
    label(
        0.045,
        0.029,
        "Geometry from board files   /   10 µm solder mask   /   100 µm residual on selected stubs   /   Positive supply path only",
        9,
        si.SUB,
    )
    label(0.955, 0.029, "Engineering review", 9, si.ICE, True, False, "right")
    fig.savefig(FIG / "rev01_to_rev05_evolution.png", dpi=240)
    plt.close(fig)


def export_curves(runs, curves):
    folder = RELEASE / "pi"
    folder.mkdir(parents=True, exist_ok=True)
    assert np.array_equal(curves["rev04"][0], curves["rev05"][0])
    np.savetxt(
        folder / "pdn_85C.csv",
        np.array([*curves["rev04"], curves["rev05"][1]]).T,
        fmt="%.10e",
        delimiter=",",
        header="frequency_Hz,rev04_mOhm,rev05_mOhm",
        comments="",
    )
    with (RELEASE / "si/channel_summary.csv").open("w", newline="") as stream:
        out = csv.writer(stream, lineterminator="\n")
        keys = "reference_ohm static_ohm tdr_fixed_ohm tdr_route_ohm skew_ps IL_15p25GHz_dB IL_16GHz_dB peak_loss_dB peak_GHz".split()
        out.writerow(["pair", *keys, "eq_height_mV", "eq_width_UI", "s4p_sha256"])
        for n, r in sorted(runs["rev05"]["serial"].items()):
            out.writerow(
                [
                    n,
                    *[f"{r[k]:.8f}" for k in keys],
                    f"{r['eye_32GTs']['height_mv']:.6f}",
                    r["eye_32GTs"]["width_ui"],
                    r["s4p_sha256"],
                ]
            )
    with (folder / "U1_85C.csv").open("w", newline="") as stream:
        w = csv.writer(stream, lineterminator="\n")
        w.writerow(["U1_ball", "rev04_mV", "rev05_mV"])
        for k in sorted(runs["rev05"]["pi"]["DC"]["drop_mV"]):
            w.writerow([k, *[f"{runs[rev]['pi']['DC']['drop_mV'][k]:.7f}" for rev in ("rev04", "rev05")]])


def clean(v):
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, dict):
        return {str(k): clean(value) for k, value in v.items()}
    if isinstance(v, (list, tuple, np.ndarray)):
        return [clean(t) for t in v]
    if isinstance(v, float):
        return float(format(v, ".10g"))
    return v


def manifest():
    file = RELEASE / "SHA256SUMS"
    files = set(RELEASE.rglob("*")) | set(FIG.glob("*rev05*.png"))
    files.update(
        p
        for p in PCB.parent.rglob("*rev05*")
        if p.suffix in {".kicad_mod", ".kicad_pcb", ".kicad_sch", ".kicad_pro"}
    )
    files.update(
        [OUT, Path(__file__).resolve(), ROOT / "sim/apply_rev05_fixes.py", ROOT / "docs/REV05_CHANGELOG.md"]
    )
    lines = []
    for p in sorted(files):
        if p == file or p.name.startswith(".") or p.is_dir():
            continue
        assert str(Path.home()).encode() not in p.read_bytes(), p.name
        lines.append(f"{digest(p)}  {p.relative_to(ROOT)}\n")
    file.write_text("".join(lines))


def step_readback(recheck=False):
    """Read the exact normalized STEP assembly when OCCT is available, cache by digest."""
    name = MECH / "nova_ax16_20l_rev05.step"
    record = MECH / "STEP_VALIDATION.json"
    sha = digest(name)
    if record.exists() and not recheck:
        result = json.loads(record.read_text())
        if result["sha256"] == sha and result["invalid_solids"] == 0 and result["solids"] > 2400:
            return result
    from OCP.STEPControl import STEPControl_Reader
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    reader = STEPControl_Reader()
    assert reader.ReadFile(str(name)) == IFSelect_RetDone
    roots = reader.TransferRoots()
    shape = reader.OneShape()
    assert roots > 0 and not shape.IsNull()
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    walk = TopExp_Explorer(shape, TopAbs_SOLID)
    solid = bad = 0
    while walk.More():
        solid += 1
        bad += not BRepCheck_Analyzer(walk.Current()).IsValid()
        walk.Next()
    assert bad == 0 and solid > 2400
    result = dict(
        sha256=sha,
        method="OCCT STEPControl_Reader and BRepCheck_Analyzer for each solid",
        roots=roots,
        solids=solid,
        invalid_solids=bad,
        bounds_mm=[round(x, 4) + 0.0 for x in box.Get()],
        limits="Checks individual solid validity. Dimensions of concept envelopes require supplier review.",
    )
    record.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n")
    return result


def process_sensitivity(s):
    """Use identical route kernels at drill tolerance endpoints and sample actual coupon sections."""
    lanes = s.timing()
    results = {}
    for residual in (0.05, 0.10, 0.15):
        for group in ("pcie", "qsfp28"):
            bounds = 82, 88
            ref = 85
            if group == "qsfp28":
                bounds = 95, 105
                ref = 100
            item = {}
            windows = []
            for pair in lanes[group]:
                data, flight, _, _ = transmission(s, pair, residual)
                windows.append(tdr(data, ref, flight)[2:])
                if pair["name"] == "QSFP2_RX1":
                    item["RX1_IL_15p25GHz_dB"] = -si.db(data[610, 1, 0])
                    item["RX1_peak_dB"] = max(-si.db(data[4:641, 1, 0]))
            vals = np.array(windows)
            item["both_window_range_ohm"] = [vals.min(), vals.max()]
            item["pairs_outside"] = int(((vals < bounds[0]) | (vals > bounds[1])).any(axis=1).sum())
            results.setdefault(str(round(1000 * residual)), {})[group] = item
    coupons = {}
    for width, pitches in (
        (0.158, [0.424, 0.750, 1.0]),
        (0.118, [0.424, 0.800]),
        (0.106, [0.424, 0.700]),
        (0.0784, [0.424, 0.214, 0.744]),
    ):
        for pitch in pitches:
            coupons[f"{width * 1000:g}um_at_{pitch * 1000:g}um"] = line_kernel(
                width > 0.11, width, pitch, True
            )[2]
    return dict(
        residual_um=results,
        uniform_section_ohm=coupons,
        scope="Uniform local sections can differ from channel medians. Both windows checked at each drill residual. No simultaneous stack process corners.",
    )


def finalize(runs, curves):
    b, s, tree = load(PCB)
    cur = runs["rev05"]
    assert digest(PREV) == PREV_SHA == runs["rev04"]["board_sha256"] and cur["board_sha256"] == digest(PCB)
    frozen = json.loads((AUDIT / "redteam_dfm_sch.json").read_text())["independent_metrics"]["pcb_sha256"]
    for i, name in enumerate(("", "_rev02", "_rev03", "_rev04"), 1):
        assert digest(PCB.parent / f"pcie_accel_20l{name}.kicad_pcb") == frozen["0." + str(i)]
    release = cam(b, tree)
    release["STEP_validation"] = step_readback()
    cur["process_sensitivity"] = process_sensitivity(s)
    release["drill_plan"] = drilling(b, s)
    assert release["IPC2581"]["C418_C429"] == 24
    assert release["drill_plan"]["backdrills"] == 102 and release["drill_plan"]["VIPPO_centers"] == 1471
    assert "20°" in (MFG / "IMPEDANCE_COUPON_TABLE.md").read_text()
    assert not PCB.with_suffix(".kicad_dru").exists()
    assert len(list((RELEASE / "si/touchstone").glob("*.s4p"))) == 49
    for n, r in cur["serial"].items():
        assert digest(RELEASE / f"si/touchstone/{n}.s4p") == r["s4p_sha256"]
    import PIL.Image

    renders = {}
    for side in ("top", "bottom"):
        image = FIG / f"render_{side}_3d_rev05.png"
        with PIL.Image.open(image) as pic:
            renders[side] = list(pic.size)
            pic.verify()
    release["raytrace_px"] = renders
    ret = cur["si_summary"]["return_vias"]
    old = json.loads((AUDIT / "rev04_comparison.json").read_text())["summary"]
    additions = dict(
        via_count=len(b.vias),
        drill_hits=sum(release["drill_hits"].values()),
        sub_3mil=sum(t.w < 0.0762 for tracks in s.tracks.values() for t in tracks),
        min_track_width_mm=cur["min_width_mm"],
        max_mirror_delta_pp=cur["dfm"]["max_symmetric_delta_pp"],
        nominal_mm=b.thickness,
        missing_return_vias=ret["over_1p2_mm"],
        max_return_mm=ret["max_mm"],
    )
    summary = {name: dict(old[name], rev05=value) for name, value in additions.items()}
    peak = cur["serial"]["QSFP2_RX1"]
    gate = dict(
        pcie_gen5_masked_33=cur["si_summary"]["PCIE"]["count"] == 33,
        qsfp_masked_16=cur["si_summary"]["QSFP"]["count"] == 16,
        both_TDR_windows=all(a["tdr_pass"] for a in cur["serial"].values()),
        length_weighted_differential=all(a["static_pass"] for a in cur["serial"].values()),
        residual_stub=peak["peak_loss_dB"] < peak["without_backdrill_15p25GHz_dB"] and peak["peak_GHz"] == 16,
        core_DC_85C=all(cur[k]["DC"]["worst_mV"] <= 25.5 for k in ("pi", "pi_coarse")),
        distributed_PDN_85C=all(cur[k]["AC"]["peak_mOhm"] <= 2.55 for k in ("pi", "pi_coarse")),
        mirror_delta_reduced=additions["max_mirror_delta_pp"] < old["max_mirror_delta_pp"]["rev04"],
        returns_1p2mm=ret["over_1p2_mm"] == 0,
        no_sub3mil=additions["sub_3mil"] == 0,
    )
    assert all(gate.values()), gate
    export_curves(runs, curves)
    evolution(runs, curves, summary)
    red = dict(
        pcie_outside_window=SI_RED["serial"]["PCIe"]["median_gate_failures"],
        QSFP2_RX1_loss_dB_GHz=SI_RED["QSFP2_RX1_loss"]["ablation"]["unmodified"]["loss_peak_dB_GHz"],
        core_DC_mV=PI_RED["IR_drop_85C"]["positive_board_path"]["core"]["worst_mV"],
        core_PDN_mOhm=PI_RED["AC_PDN"]["nominal_2D"]["peak_mOhm"],
    )
    report = dict(
        project="NOVA AX16",
        revision="0.5",
        production_ready=False,
        status="Nominal simulation and KiCad gates passed. Fabricator and component qualification pending.",
        frozen_board_sha256=frozen,
        audit_inputs={p.name: digest(p) for p in sorted(AUDIT.glob("redteam_*.json"))},
        red_team_rev04=red,
        summary=summary,
        gates=gate,
        verification=release,
        **runs,
        models=dict(
            SI="Quasi-TEM finite differences. Conformal 10 um mask Dk 3.5, dielectric Dk 3.34 Df .0037 at 13 GHz, smooth copper. Distributed lines and via stubs. Average P/N S matrices. Same solver for both revisions.",
            TDR="15 ps 10-90%, 0.5 ps, medians in 200-700 ps and 20-80% of round trip. PCIe 82-88 ohm, QSFP 95-105. Static is length-weighted over planar traces.",
            backdrill="Rev 0.5 only. Every PCIe and QSFP stub >=300 um shortened to 100 um. 25 MHz resolution through 16 GHz for peak loss.",
            s4p="Single-ended ports 1/2 connector P/N, 3/4 ASIC P/N. Reference 42.5 or 50 ohm. 12.5 MHz first sample, then 25 MHz grid through 100 GHz. Ideal series capacitors. Symmetric even/odd reconstruction.",
            eye_PCIe=dict(r4.ORIGINAL, **r4.PRESET),
            eye_QSFP=dict(r4.ORIGINAL, **r4.OPTICAL_PRESET),
            DC="85 C, 46.2 MS/m. F/In8/In11/B P1 sheets joined by 20 um via walls. Independent equipotential pads. 4 equipotential inductor sources, 67 equal ball currents total 60 A. Positive rail only.",
            AC="Two parallel 70/12 um plane pairs, skin impedance, 38 um dielectric. FEM Schur ports, overlap capacitance by 0.35 mm grid. Equipotential source and load ports. VRM 0.35 mOhm + 0.85 nH. Via pair R/L per capacitor.",
            capacitors_uF_mOhm_nH=PI_RED["AC_PDN"]["parameters"]["independent_scenario"],
        ),
        limitations=[
            "The Rev 0.4 replay uses an independent mesh. Red team values are preserved separately.",
            "Measured material, stack tolerances, roughness, full coupled channels, connectors, packaging, BER and silicon are outside the serial model. DDR5 uses the earlier exploratory line model.",
            "No DC ground return, AC ball spreading, full transient regulator model, thermal gradient or vendor capacitor curves. Peak at the AC upper endpoint leaves behavior above 30 MHz open.",
            "IPC package/pad geometry is checked against the PCB and the netlist. No independent third-party CAM import or factory acceptance.",
            "STEP includes simplified component envelopes and omits edge bevel and internal conductor detail. Review tool access and assembly against final drawings.",
        ],
    )
    OUT.write_text(
        json.dumps(clean(report), indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    )
    manifest()
    print(json.dumps(clean(release), indent=2))
    print("Nominal gates", gate)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cam-only", action="store_true", help="Check existing manufacturing output without re-running SI/PI"
    )
    parser.add_argument(
        "--recheck-step", action="store_true", help="Reopen STEP in OCCT even when a matching record exists"
    )
    args = parser.parse_args()
    if args.recheck_step:
        print(step_readback(True))
    if args.cam_only:
        b, s, tree = load(PCB)
        print(json.dumps(clean(cam(b, tree)), indent=2))
    else:
        finalize(*numeric())
