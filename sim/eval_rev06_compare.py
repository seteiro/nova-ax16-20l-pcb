#!/usr/bin/env python3
"""NOVA Rev 0.6. Recompute electrical and CAM checks from the filled PCB."""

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
import eval_rev05_compare as r5
from apply_rev05_fixes import ROOT
from matplotlib import pyplot as plt

AUDIT = ROOT / "audit"
OUT = AUDIT / "rev06_comparison.json"
SIG = 46.2e6
WALL = 0.020
MU = constants.mu_0
PI_RED = json.loads((AUDIT / "redteam_pi.json").read_text())["independent_metrics"]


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


CORNER = 1.0


@lru_cache(None)
def capacitance(outer, width, pitch, odd, mask=3.5, shrink=0.0):
    # Coordinates in mm. The near reference is below the conductor.
    h, t = (0.065, 0.035) if outer else (0.054, 0.012)
    h *= CORNER
    a = (pitch - width) / 2 + shrink
    d = (pitch + width) / 2 - shrink
    bottom, top = shrink, t - shrink
    x = grid([0.0, a, d, d + (1.6 if outer else 0.65)] + ([a - 0.01, d + 0.01] if outer and not shrink else []))
    y = grid(
        [-h - shrink, bottom, top, 1.6 if outer else t + 0.012 + 0.124 * CORNER + shrink]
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


def stub_length(s, v):
    return round(s.z["B.Cu"] - s.z["F.Cu"] - s.span(v), 6)


def set_corner(s, ratio):
    """Scale all 19 pressed dielectric gaps. Copper and 10 um surface film stay fixed."""
    global CORNER
    CORNER = ratio
    line_kernel.cache_clear()
    capacitance.cache_clear()
    z = 0.010
    for i, layer in enumerate(s.stack):
        z += s.gaps.get(i, 0) * ratio
        s.z[layer] = round(z + s.t[layer] / 2, 9)
        z += s.t[layer]
    return z + 0.010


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
            if layer != "In9.Cu":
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
        assert len(self.high_tracks) >= 6864 and all(len(v.contacts) == 2 for v in self.high_vias)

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


def surface(b, layer, posts, h, rail):
    """P1 sheets from real top/bottom pours, annuli, pads and rounded conductor segments.
    Constrain each pad separately, including via rims in contact with that pad.
    """
    from types import SimpleNamespace

    pads = {(r, a.number): a for r, p in b.parts.items() for a in p.pads if a.net == rail and a.layer == layer}
    lands = {k: p.copper() for k, p in pads.items()}
    regions = [geom for net, geom, _ in b.zones[layer] if net == rail]
    regions += [sh.LineString([a, d]).buffer(w / 2) for a, d, w, net in b.tracks[layer] if net == rail]
    merged = sh.union_all(regions + list(lands.values()) + [v.copper() for v in posts])
    n = len(posts)
    tree = cKDTree([v.pos for v in posts])
    labels = r5.grouped(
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
        pieces.append(r5.stiffness(pts, cells, area, mapping).tocoo())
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


def dc(b, s, posts, K, h, rail=CORE):
    F, ft, pads, front = surface(b, "F.Cu", posts, h, rail)
    B, bt, _, back = surface(b, "B.Cu", posts, h, rail)
    inner = K * SIG * b.cu["In8.Cu"] * 0.001
    system = sparse.block_diag([F, inner, inner, B], format="csr")
    n = len(posts)
    nodes = [ft, F.shape[0] + np.arange(n), F.shape[0] + n + np.arange(n), F.shape[0] + 2 * n + bt]
    z = [s.z[k] for k in ("F.Cu", "In8.Cu", "In11.Cu", "B.Cu")]
    if rail != CORE:
        system = sparse.block_diag([F, K * SIG * b.cu["In9.Cu"] * 0.001, B], format="csr")
        nodes = [ft, F.shape[0] + np.arange(n), F.shape[0] + K.shape[0] + bt]
        z = [s.z[k] for k in ("F.Cu", "In9.Cu", "B.Cu")]
    conduct = np.array([1 / r5.barrel(v, dz) for dz in np.diff(z) for v in posts])
    edges = np.arange(len(conduct))
    D = sparse.coo_matrix(
        (np.repeat([1.0, -1.0], len(edges)), (np.tile(edges, 2), np.concatenate([*nodes[:-1], *nodes[1:]]))),
        shape=(len(edges), system.shape[0]),
    ).tocsr()
    system += D.T @ sparse.diags(conduct) @ D
    feed = {r: i for (r, p), i in pads.items() if r.startswith("L")}
    load = {p: i for (r, p), i in pads.items() if r == "U1"}
    amps = 60
    if rail != CORE:
        amps = 8
        feed = {r + "." + p: i for (r, p), i in pads.items() if r == "U9"}
        load = {r + "." + p: i for (r, p), i in pads.items() if r in {"U1", "U2", "U3", "U4", "U5"}}
    assert len(load) == (67 if rail == CORE else 238) and len(feed) == 4
    active = np.ones(system.shape[0], bool)
    active[list(feed.values())] = False
    rhs = np.zeros(len(active))
    np.add.at(rhs, list(load.values()), amps / len(load))
    u = np.zeros_like(rhs)
    u[active] = sparse.linalg.spsolve(system[active][:, active], rhs[active])
    resid = system @ u - rhs
    assert abs(resid[active]).max() < 1e-6 and abs(resid[~active].sum() + amps) < 1e-6
    currents = conduct * (D @ u)
    worst = max(load, key=lambda p: u[load[p]])
    print("DC", worst, u[load[worst]] * 1000, flush=True)
    return dict(
        surface={"F.Cu": front, "B.Cu": back},
        load_A=amps,
        balls=len(load),
        worst_ball=("U1." if rail == CORE else "") + worst,
        worst_mV=u[load[worst]] * 1000,
        mean_mV=np.sum(rhs * u) / amps * 1000,
        loss_W=np.sum(rhs * u),
        barrel_loss_W=np.sum(currents * (D @ u)),
        peak_barrel_A=abs(currents).max(),
        kcl_A=abs(resid[active]).max(),
        sources_A={r: -resid[i] for r, i in feed.items()},
        drop_mV={p: 1000 * u[i] for p, i in load.items()},
        limit_mV=18 if rail == CORE else 8.5,
    )


def vddq(b, s, h=0.30):
    rail = "VDDQ_DDR5_1V1"
    posts = [v for v in b.vias if v.net == rail]
    fill = next(g for n, g, _ in b.zones["In9.Cu"] if n == rail)
    copper = sh.union_all([fill] + [v.copper() for v in posts])
    bores = sh.union_all([sh.Point(v.pos).buffer(v.drill / 2, quad_segs=dfm.QUADS) for v in posts])
    domain = copper.difference(bores)
    assert domain.geom_type == "Polygon", str([p.area for p in sh.get_parts(domain)])
    pts, cells, area = fem.mesh(domain, posts, h)
    tree = cKDTree(pts)
    ids = np.full(len(pts), -1)
    for j, v in enumerate(posts):
        rim = tree.query_ball_point(v.pos, v.drill / 2 + 1e-6)
        assert len(rim) >= 8
        ids[rim] = j
    ids[ids < 0] = np.arange((ids < 0).sum()) + len(posts)
    K = r5.stiffness(pts, cells, area, ids)
    result = dc(b, s, posts, K, 0.065, rail)
    result.update(mesh_nodes=len(pts), mesh_elements=len(cells), via_count=len(posts), area_mm2=domain.area)
    return result


from eval_rev05_compare import grouped, skin, barrel


def pdn(b, s, posts, hits, K, nf=12001, ceff=1.0, esr_scale=1.0, l_scale=1.0, polymer_esr=None):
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
        if polymer_esr and p.value == "220u_polyB":
            esr = polymer_esr
        caps.append((ids[i], C * ceff, esr * esr_scale + R, (esl + L) * l_scale))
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
            limit_mOhm=2.50,
            C_scale=ceff,
            ESR_scale=esr_scale,
            L_scale=l_scale,
            polymer_ESR_override_mOhm=polymer_esr,
        ),
        f,
        mag,
    )


from apply_rev06_fixes import PCB, PREV, SCH, FIG, RELEASE, MECH, MFG, ASSETS, PREV_SHA, digest
from eval_rev05_compare import clean, ipc_verify, verify_si


def drilling(b, s):
    # Entrance-side checks include every foreign signal track, component
    # land, through land and saved plane. Keep absent XY contacts explicit.
    # Visiting signal layers through a defaultdict can materialize empty entries.
    # GEOS returns NaN for a distance to an empty geometry.
    zones = {k: sh.union_all([z[1] for z in zs]) for k, zs in b.zones.items() if zs}
    objects = [(p.layer, p.copper()) for p in b.pads + b.vias]
    objects.extend((k, sh.LineString([a, d]).buffer(w / 2)) for k, ts in b.tracks.items() for a, d, w, n in ts)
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
        gaps = [point.distance(zones[k]) for k in swept if k in zones and not zones[k].is_empty]
        for i in tree.query(point.buffer(0.65)):
            k, g = objects[i]
            if k == "*.Cu" and math.dist(g.centroid.coords[0], v.xy) < 1e-6:
                continue
            if k in swept or k in ("*.Cu", "NPTH"):
                gaps.append(point.distance(g))
        assert gaps and all(math.isfinite(g) for g in gaps), (v.net, v.xy)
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
        hits = sorted([smd[i] for i in pads.query(sh.Point(v.pos), predicate="intersects")], key=lambda x: x[0])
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
        "REV06_BOM_DELTA.csv",
        "reference value side X_mm Y_down_mm",
        [[r, p.value, p.layer, *p.pos] for r, p in b.parts.items() if r in ASSETS or r in ("C114", "U9")],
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
        stream.write(f"! AX16 Rev 0.6 {name}, ports 1 2 connector P N, 3 4 ASIC P N\n")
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
        "NOVA     /     AX16      •      REV 0.6        /        32 GT/s        +        PRBS15",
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
    fig.savefig(FIG / "eye_32gt_rev06.png", dpi=240)
    plt.close(fig)


def serial_sweep(s, rev06):
    timing = s.timing()
    result = {}
    for pair in timing["pcie"] + timing["qsfp28"]:
        name = pair["name"]
        ref = 85 if name.startswith("PCIE") else 100
        tol = 3 if ref == 85 else 5
        data, flight, z, l = transmission(s, pair, RESIDUAL if rev06 else None)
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
            if rev06:
                nodrill = transmission(s, pair, None)[0]
                row["without_backdrill_15p25GHz_dB"] = -si.db(nodrill[610, 1, 0])
        if rev06:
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


def cam(b, tree):
    from pypdf import PdfReader

    reports = {}
    for name in ["drc_raw", "drc_refilled", "drc_parity", "erc"]:
        r = json.loads((MFG / (name + ".json")).read_text())
        assert not r["ignored_checks"] and set(r["included_severities"]) == {"warning", "error", "exclusion"}
        assert r["kicad_version"] == "10.0.6"
        entries = [v for page in r["sheets"] for v in page["violations"]] if name == "erc" else r["violations"]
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
        assert (PCB.parent / "schematics/rev06.pretty" / (fp[1].split(":")[1] + ".kicad_mod")).is_file()
    xml = ET.parse(MFG / "schematic_netlist.xml")
    assert {p.get("ref"): p.findtext("footprint") for p in xml.findall("components/comp")} == components
    assert {p.get("ref"): p.findtext("value") for p in xml.findall("components/comp")} == {
        r: m.value for r, m in b.parts.items()
    }
    expected = {(r, p.number): p for r, m in b.parts.items() for p in m.pads if p.number}
    netlist = {
        (i.get("ref"), i.get("pin")): n.get("name") for n in xml.findall("nets/net") for i in n.findall("node")
    }
    assert netlist == {k: p.net for k, p in expected.items()} and len(netlist) == len(
        xml.findall("nets/net/node")
    )
    gerbers = sorted((MFG / "gerbers").glob("*.gbr"))
    assert len(gerbers) == 27
    job = json.loads(next((MFG / "gerbers").glob("*.gbrjob")).read_text())
    assert job["GeneralSpecs"]["ProjectId"]["Revision"] == "REV 0.6"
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
        compare = Counter(p.pos for p in b.pads + b.vias if p.drill and (p.layer == "NPTH") == (kind == "NPTH"))
        delta, nearest = cKDTree(list(compare)).query(list(coord))
        assert len(coord) == len(compare) == len(set(nearest)) == sum(compare.values()) == sum(coord.values())
        assert delta.max() <= 0.000708  # metric Excellon XY rounded to 1 um per axis
        holes[kind] = sum(coord.values())
    pdf = MFG / (SCH.stem + "_schematics.pdf")
    pages = PdfReader(pdf).pages
    assert len(pages) == 8 and all(len(p.get_contents().get_data()) > 1000 for p in pages)
    model = MECH / "nova_ax16_20l_rev06.step"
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
        rev04_IPC_negative_control=r5.negative_control(),
        gerbers=len(gerbers),
        gerber_outer_pad_matches=len(matched),
        drill_hits=holes,
        pdf_pages=len(pages),
        pdf_sha256=digest(pdf),
        step_bytes=len(content),
        step_sha256=digest(model),
        step_brep_definitions=content.count(b"MANIFOLD_SOLID_BREP"),
    )


def sensitivity(s):
    output = {}
    pairs = s.timing()
    for ratio in (0.95, 1.0, 1.05):
        height = set_corner(s, ratio)
        lanes = {}
        for pair in pairs["pcie"] + pairs["qsfp28"]:
            n = pair["name"]
            ref, lim = (85, 3) if n.startswith("PCIE") else (100, 5)
            data, flight, z, length = transmission(s, pair, RESIDUAL)
            _, _, fixed, route = tdr(data, ref, flight)
            lanes[n] = dict(
                static_ohm=z,
                tdr_fixed_ohm=fixed,
                tdr_route_ohm=route,
                tdr_pass=max(abs(fixed - ref), abs(route - ref)) <= lim,
                static_pass=abs(z - ref) <= lim,
                peak_loss_dB=max(-si.db(data[4:641, 1, 0])),
                skew_ps=pair["skew_ps"],
                IL_15p25GHz_dB=-si.db(data[610, 1, 0]),
            )
        output[str(round(100 * ratio))] = dict(
            thickness_mm=height,
            by_pair=lanes,
            summary=verify_si(s, lanes),
            QSFP_324um_ohm=line_kernel(False, 0.0784, 0.324, True)[2],
        )
        print("Press", ratio, output[str(round(100 * ratio))]["summary"], flush=True)
    set_corner(s, 1.0)
    return output


def serial(b, s):
    set_corner(s, 1.0)
    results = serial_sweep(s, True)
    with (RELEASE / "si/channel_summary.csv").open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        cols = "reference_ohm static_ohm tdr_fixed_ohm tdr_route_ohm skew_ps IL_15p25GHz_dB IL_16GHz_dB peak_loss_dB peak_GHz".split()
        w.writerow(["pair", *cols, "eq_height_mV", "eq_width_UI", "s4p_sha256"])
        for name, r in sorted(results.items()):
            w.writerow(
                [
                    name,
                    *[f"{r[k]:.8f}" for k in cols],
                    r["eye_32GTs"]["height_mv"],
                    r["eye_32GTs"]["width_ui"],
                    r["s4p_sha256"],
                ]
            )
    return dict(serial=results, si_summary=verify_si(s, results), dielectric_sensitivity=sensitivity(s))


def power(b, s):
    out = RELEASE / "pi"
    out.mkdir(exist_ok=True, parents=True)
    posts = [v for v in b.vias if v.net == CORE]
    K, mesh = r5.plane_ports(b, posts, 0.30)
    hits = r5.assoc(b, posts)
    ac = {}
    cases = {
        "nominal": {},
        "redteam_C80_L120": dict(ceff=0.8, l_scale=1.2),
        "polymer_ESR30": dict(polymer_esr=30.0),
        "ESR200": dict(esr_scale=2.0),
        "C80_L120_ESR200": dict(ceff=0.8, l_scale=1.2, esr_scale=2.0),
    }
    curves = []
    for case, kwargs in cases.items():
        ac[case], f, mag = pdn(b, s, posts, hits, K, 12001, **kwargs)
        curves.append(mag)
    np.savetxt(
        out / "pdn_85C.csv",
        np.array([f, *curves]).T,
        fmt="%.10e",
        delimiter=",",
        header="frequency_Hz," + ",".join(k + "_mOhm" for k in cases),
        comments="",
    )
    rails = {"DC": dc(b, s, posts, K, 0.065), "VDDQ": vddq(b, s)}
    for rail, d in rails.items():
        with (out / ("U1_85C.csv" if rail == "DC" else "VDDQ_85C.csv")).open("w", newline="") as file:
            w = csv.writer(file, lineterminator="\n")
            w.writerow(["ball", "load_A", "drop_mV"])
            for name, v in sorted(d["drop_mV"].items()):
                w.writerow([("U1." if rail == "DC" else "") + name, d["load_A"] / d["balls"], f"{v:.9f}"])
    return dict(pi=dict(mesh=mesh, AC=ac["nominal"], stress=ac, **rails))


def study(action):
    b, s, t = load(PCB)
    data = action(b, s)
    output = RELEASE / ("pi" if action == power else "si") / "model.json"
    output.write_text(
        json.dumps(clean(dict(board_sha256=digest(PCB), **data)), indent=2, sort_keys=True, allow_nan=False)
        + "\n"
    )


# Drawing primitives and independent Excellon / IPC-D-356A readback
# adapted from the project's frozen Rev 0.5 drawing generator.
import shutil
from tempfile import TemporaryDirectory
from matplotlib import get_data_path
from reportlab import rl_config
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from generate_fab_assembly_drawings import (
    cli,
    check,
    read_csv,
    Sheet as BaseSheet,
    INK,
    MUTED,
    RULE,
    TEAL,
    PALE,
    SURFACE,
    GOLD,
    AU,
    BLUE,
    ICE,
    RED,
    ROSE,
    WHITE,
    PIN,
    CANDIDATE,
    CONCEPT,
    DNI,
    FEATURE,
    WIDTH,
    HEIGHT,
    dimension,
    hatch,
    legend,
    stackup,
)

BASE = PCB.stem
BOM = MFG / "BOM_REVIEW_rev06.csv"


def electrical_test(board, work):
    """Compare the fixed-column KiCad export to individual pads and vias."""
    fp = work / (BASE + ".d356")
    # Isolate the CLI so its project-local preferences stay in the temp folder.
    shutil.copyfile(PCB, work / PCB.name)
    cli("pcb", "export", "ipcd356", "-o", fp, work / PCB.name)
    raw = fp.read_bytes()
    lines = raw.decode("ascii").splitlines()
    check(
        lines[:3] == ["P  CODE 00", "P  UNITS CUST 0", "P  arrayDim   N"] and lines[-1] == "999",
        "Unexpected KiCad test file control records",
    )
    # KiCad uppercases and keeps the rightmost 14 characters. Fail on aliases.
    aliases = {n.upper()[-14:]: n for n in board.nets.values() if n}
    check(len(aliases) == len(board.nets) - 1 == 292, "Non-unique IPC net names")
    entries = [(ref, p) for ref, part in board.parts.items() for p in part.pads]
    entries.extend(("VIA", v) for v in board.vias)
    expected = {}
    for ref, p in entries:
        code = "367" if p.layer == "NPTH" else "317" if p.drill else "327"
        access = {"F.Cu": "01", "B.Cu": "20"}.get(p.layer, "00")
        # Units are 0.0001 inch, Y positive up. Key by XY to distinguish vias.
        key = (
            code,
            p.net.upper()[-14:] or "N/C",
            ref,
            p.number,
            access,
            round(p.pos[0] / 0.00254),
            round(-p.pos[1] / 0.00254),
        )
        check(key not in expected, f"Duplicate test feature {key}")
        expected[key] = p
    sites = lines[3:-1]
    check(Counter(s[:3] for s in sites) == {"317": 2387, "327": 2423, "367": 4}, "IPC site counts")
    for s in sites:
        key = (
            s[:3],
            s[3:17].strip(),
            s[20:26].strip(),
            s[27:31].strip(),
            s[39:41],
            int(s[42:49]),
            int(s[50:57]),
        )
        check(key in expected, f"Unmatched KiCad test record {key}")
        pad = expected.pop(key)
        if pad.drill:
            check(int(s[33:37]) == round(pad.drill / 0.00254), f"Drill mismatch {key}")
    check(
        not expected and {s[3:17].strip() for s in sites} == set(aliases) | {"N/C"}, "Incomplete test coverage"
    )
    # Preserve every CLI byte. KiCad 10 starts with parameters and omits a title.
    comments = [
        "C  IPC-D-356A  NOVA AX16  REV 0.6  KICAD 10.0.6  ENGINEERING REVIEW",
        "C  292 NETS  2461 NUMBERED PADS  2349 VIAS  4 NPTH  4814 RECORDS",
        "C  NET NAME CROSS-REFERENCE  IPC / CAD",
    ]
    comments.extend(f"C  {key:<14} / {net}" for key, net in sorted(aliases.items()) if key != net)
    fp.write_bytes(("\n".join(comments) + "\n").encode("ascii") + raw)
    check(
        fp.read_bytes().startswith(b"C  IPC-D-356A") and fp.read_bytes().rstrip().endswith(b"999"),
        "IPC framing",
    )
    print(f"IPC-D-356A: {len(aliases)} nets, {len(sites)} checked records")
    return fp


def manufacturing_data(board, tree):
    status = {}
    for row in read_csv(BOM):
        for ref in row["Designator"].split(","):
            check(ref not in status and row["Comment"] == board.parts[ref].value, f"BOM mismatch {ref}")
            status[ref] = row["Status"]
    check(
        status.keys() == board.parts.keys()
        and Counter(status.values()) == {CANDIDATE: 498, CONCEPT: 13, DNI: 8, FEATURE: 5},
        "Rev 0.6 BOM disposition",
    )
    frames = {child(f, "property")[2]: f for f in children(tree, "footprint")}
    check(frames.keys() == status.keys(), "CAD reference set")
    # Read both Excellon programs independently of IPC-D-356A.
    hits = []
    for kind in ("PTH", "NPTH"):
        tools = {}
        for line in (MFG / "drill" / f"{BASE}-{kind}.drl").read_text().splitlines():
            if line.startswith("T") and "C" in line:
                tool, diameter = line.split("C")
                tools[tool] = float(diameter)
            elif line.startswith("T"):
                diameter = tools[line]
            elif line.startswith("X"):
                x, y = map(float, line[1:].split("Y"))
                hits.append((kind, diameter, x, -y))
    cad = [
        ("NPTH" if p.layer == "NPTH" else "PTH", p.drill, *p.pos) for p in board.vias + board.pads if p.drill
    ]
    # Excellon rounds half-micron ties differently from Python. Check 1:1
    # positions at file resolution rather than re-rounding the input CAD.
    distance, indexes = cKDTree([row[2:] for row in cad]).query([row[2:] for row in hits], p=math.inf)
    check(
        len(hits) == len(cad) == len(set(indexes))
        and max(distance) <= 0.000501
        and all(row[:2] == cad[i][:2] for row, i in zip(hits, indexes)),
        "Excellon drill mismatch",
    )
    via = {(v.net, *v.pos, v.drill) for v in board.vias}

    def sites(table, expected):
        rows = read_csv(MFG / (table + "_TABLE.csv"))
        index = {(r["net"], float(r["X_mm"]), float(r["Y_down_mm"]), float(r["hole_mm"])): r for r in rows}
        check(len(rows) == len(index) == expected and index.keys() <= via, table + " site mismatch")
        return index

    cuts, caps = sites("BACKDRILL", 102), sites("VIPPO", 1616)
    check(
        len(cuts.keys() & caps.keys()) == 56
        and Counter(r["entry_side"] for r in cuts.values()) == {"B": 90, "F": 12},
        "Process overlap",
    )
    return status, frames, hits, cuts, caps


class Sheet(BaseSheet):
    def __init__(self, path, title, large=False):
        self.k = 2 if large else 1
        self.w, self.h = (1189, 841) if large else (594, 420)
        self.c = Canvas(str(path), pagesize=(self.w * mm, self.h * mm), invariant=1, pageCompression=1)
        self.c.setTitle("NOVA AX16 / Rev 0.6 / " + title)
        self.c.setAuthor("NOVA AX16 Engineering")
        self.c.setSubject("Engineering review only / PCB SHA-256 " + digest(PCB))
        self.boxes = []

    def title_block(self, code, title, scale, index):
        k = self.k
        x, y = self.w - 196 * k, self.h - 62 * k
        self.rect(x, y, 188 * k, 54 * k, INK, width=0.4 * k)
        self.rect(x, y, 188 * k, 14 * k, None, INK)
        self.text(x + 4 * k, y + 7 * k, title, 4.2 * k, WHITE, True)
        self.text(x + 184 * k, y + 7 * k, "Rev 0.6", 4.1 * k, WHITE, True, "right")
        for v in (29, 41):
            self.line(x, y + v * k, x + 188 * k, y + v * k, MUTED, 0.24 * k)
        self.text(x + 4 * k, y + 21.5 * k, "NOVA  AX16   /   " + code, 4.15 * k, INK, True)
        self.text(x + 184 * k, y + 21.5 * k, "production_ready=false", 3.8 * k, RED, True, "right")
        for dx, val in [
            (4, "2026-12-16"),
            (42, "mm"),
            (65, "SCALE  " + scale),
            (112, "A0" if k == 2 else "A2"),
            (135, "SHEET  " + index),
        ]:
            self.text(x + dx * k, y + 35 * k, val, 3.45 * k, INK, True)
            if dx > 4:
                self.line(x + (dx - 4) * k, y + 29 * k, x + (dx - 4) * k, y + 41 * k)
        self.text(x + 4 * k, y + 47.5 * k, "PCB   /   SHA-256   " + digest(PCB)[:20], 3.05 * k, MUTED)
        self.text(x + 184 * k, y + 47.5 * k, "DO NOT SCALE", 3.05 * k, INK, True, "right")


def drill_symbol(d, diameter, x, y, r):
    if diameter == 0.20:
        d.circle(x, y, r, None, TEAL)
    elif diameter == 0.25:
        d.circle(x, y, r, None, BLUE)
    elif diameter == 0.30:
        d.circle(x, y, r, INK, WHITE, min(0.34, 0.50 * r))
    elif diameter == 0.56:
        d.rect(x - r, y - r, 2 * r, 2 * r, BLUE, ICE, 0.24)
    elif diameter == 1.05:
        d.polygon([(x - r, y), (x, y - r), (x + r, y), (x, y + r)], TEAL, PALE, 0.26)
    elif diameter == 1.55:
        d.circle(x, y, r, BLUE, ICE, 0.25)
        for i in (-1, 1):
            d.line(x - r * 0.72, y + i * r * 0.72, x + r * 0.72, y - i * r * 0.72, BLUE, 0.22)
    elif diameter == 3.18:
        d.circle(x, y, r, INK, WHITE, 0.32)
        d.line(x - r * 1.4, y, x + r * 1.4, y, MUTED, 0.2)
        d.line(x, y - r * 1.4, x, y + r * 1.4, MUTED, 0.2)
    elif diameter == "BD":
        d.circle(x, y, r, RED, None, max(0.17, 0.20 * r))
    elif diameter == "VIP":
        d.rect(x - r, y - r, 2 * r, 2 * r, None, AU)
    else:
        raise ValueError(diameter)


def drill_map(d, board, hits, cuts, caps):
    d.section(16, 41, 372, "01", "Profile and drill map", "TOP VIEW    /    2:1    /    CAD +X RIGHT, +Y DOWN")
    x, y = 36, 64

    def pos(u, v):
        return x + 2 * u, y + 2 * v

    d.polygon([pos(*p) for p in board.outline.exterior.coords], INK, SURFACE, 0.45)
    dimension(d, x, x + 2 * WIDTH, 54, y - 1, "167.65  +0.00 / -0.10 *")
    dimension(d, y, y + 2 * HEIGHT, 23, x - 1, "68.90  +0.00 / -0.10 *", True)
    d.line(x - 1, y + 2 * HEIGHT, x + 89, y + 2 * HEIGHT, MUTED, 0.18)
    d.line(x + 2 * WIDTH, y - 1, x + 2 * WIDTH, y + 2, MUTED, 0.18)
    for p in board.parts["J1"].pads:
        if p.layer == "F.Cu":
            u, v = pos(*p.pos)
            w, h = p.size
            d.rect(u - w, v - h, 2 * w, 2 * h, GOLD, AU, 0.09)
    for _, u, v, _ in caps:
        drill_symbol(d, "VIP", *pos(u, v), 0.39)
    for _, dia, u, v in hits:
        drill_symbol(d, dia, *pos(u, v), max(0.235, dia))
    for _, u, v, _ in cuts:
        drill_symbol(d, "BD", *pos(u, v), 0.55)
    for left, right in ((45.5, 55.7), (58.6, 128.8)):
        d.line(*pos(left, HEIGHT), *pos(right, HEIGHT), GOLD, 0.9)
    dimension(d, x + 90, x + 258.6, 211, y + 2 * HEIGHT + 1, "84.30  REF   /   J1")
    d.text(36, 211, "KEY  X57.15   /   R0.95", 3.35, MUTED, True)
    d.text(371, 211, "J1   /   SEE 05", 3.35, GOLD, True, "right")
    d.text(
        16,
        221,
        "Profile follows Edge.Cuts centreline. Origin at upper-left bounds. Four Ø3.18 NPTH centres (X, Y) in mm",
        3.45,
        INK,
    )
    holes = [f"{r}   ({p.pos[0]:.2f}, {p.pos[1]:.2f})" for r, p in board.parts.items() if r.startswith("H")]
    d.text(16, 228, "       /       ".join(holes), 3.35, TEAL, True)
    d.text(388, 228, "167.65 × 68.90 × 1.57 mm", 3.4, INK, True, "right")


def fabrication(path, board, tree, hits, cuts, caps):
    d = Sheet(path, "Fabrication drawing")
    d.start("Fabrication drawing", "20L   /   PCIe x16   /   HHHL", "01 / 01")
    drill_map(d, board, hits, cuts, caps)
    stackup(d, board, tree)
    d.section(16, 240, 179, "03", "Drill schedule", "FINISHED Ø    /    mm")
    counts = Counter(row[1] for row in hits)
    rows = [("Key", "Operation", "Qty", "Ø mm", "Control (mm)")]
    specs = [
        (0.20, "PTH via", "±0.025 *"),
        (0.25, "PTH via", "±0.025 *"),
        (0.30, "PTH via", "±0.025 *"),
        (0.56, "PTH / J4", "±0.05 *"),
        (1.05, "PTH / J2, J3", "±0.05 *"),
        (1.55, "PTH / J5", "±0.05 *"),
        (3.18, "NPTH / H1-H4", "±0.05 *"),
    ]
    for dia, op, tol in specs:
        rows.append(("", op, str(counts[dia]), f"{dia:.3f}", tol))
    rows.extend(
        [
            ("", "Backdrill", len(cuts), "0.400 tool", "Stub 0.10 ±0.05"),
            ("", "VIPPO", len(caps), "Per via", "Relief ≤0.010"),
        ]
    )
    d.table(16, 249, [15, 49, 24, 32, 59], rows, 7.32, 3.32)
    for i, key in enumerate([s[0] for s in specs] + ["BD", "VIP"]):
        drill_symbol(d, key, 23.7, 249 + (i + 1.5) * 7.32, 1.63)
    d.text(16, 329, "2387 PTH  /  4 NPTH     ·     102 backdrills  /  1616 VIPPO", 3.65, TEAL, True, limit=179)
    lines = [
        "* Proposed profile and bore tolerances only. Obtain sign-off",
        "on finished bores, plating allowance, slot fit and registration.",
        "Backdrill and VIPPO are operations on existing vias. Follow",
        "BACKDRILL_TABLE.csv and VIPPO_TABLE.csv by coordinate.",
        "90 cuts from B and 12 from F. Maximum radial offset 0.03 mm.",
        "Protect retained pads at all 56 sites shared by both processes.",
        "IPC-4761 Type VII intent. Nonconductive fill, planarize and",
        "copper cap. Verify ≥20 µm bore wall and ≥15 µm cap by section.",
        "Check resin fill by X-ray. Reject pad openings or cap cracks.",
        "Use Excellon for drilling. Map symbols are enlarged for clarity.",
    ]
    for i, item in enumerate(lines):
        d.text(16, 339 + 6.9 * i, item, 3.43, RED if i < 2 else INK, i in (0, 3, 6), limit=179)

    d.section(204, 240, 185, "04", "Differential coupons", "W / GAP IN µm")
    d.table(
        204,
        249,
        [54, 36, 21, 25, 49],
        [
            ("Family", "Layers", "W", "Gap", "Target (Ω)"),
            ("PCIe + REFCLK", "F / B", "150", "274", "85 ±3"),
            ("PCIe Gen5", "Inner", "101.68", "322.32", "85 ±3"),
            ("QSFP28", "F", "118", "306", "100 ±5"),
            ("QSFP28", "Inner", "78.4", "345.6", "100 ±5"),
        ],
        8.1,
        3.42,
    )
    for i, item in enumerate(
        [
            "424 µm samples only. Test each trim width and 324 µm necks.",
            "Match foil and mask. Report 15 ps TDR, extrema and IL to 16 GHz.",
            "DDR5 trial references 40 Ω SE / 80 Ω differential, pending review.",
            "Use IMPEDANCE_COUPON_TABLE.md for launch and layer details.",
        ]
    ):
        d.text(204, 296 + 6.5 * i, item, 3.4, limit=185)

    d.section(204, 326, 185, "05", "J1 contact edge", "SECTION    /    20:1")
    # 20 degrees from the card faces, both sides. Nominal 0.95 mm land.
    x, y = 213, 340
    run = 20 * (1.57 - 0.95) / 2 / math.tan(math.radians(20))
    end = x + 66
    d.polygon(
        [(x, y), (end - run, y), (end, y + 6.2), (end, y + 25.2), (end - run, y + 31.4), (x, y + 31.4)],
        INK,
        PALE,
        0.36,
    )
    d.line(x, y, end - run - 3, y, GOLD, 0.95)
    d.line(x, y + 31.4, end - run - 3, y + 31.4, GOLD, 0.95)
    d.line(x - 2, y + 15.7, end + 5, y + 15.7, MUTED, 0.2, [3, 1, 0.5, 1])
    for off in [0, 31.4]:
        d.line(end - run, y + off, end + 2, y + off, MUTED, 0.18, [1.5, 0.85])
    d.text(218, 348, "20° ±1°", 3.7, GOLD, True)
    d.text(218, 364, "20° ±1°", 3.7, GOLD, True)
    dimension(d, y + 6.2, y + 25.2, 289, end + 1, "0.95 ±0.04", True)
    for i, item in enumerate(
        [
            "Selective electrolytic hard gold",
            "Au ≥0.76 µm over Ni 3 to 6 µm.",
            "A1-A82 and B1-B82 only.",
            "Bevel both sides from board face.",
            "Keep the residual flat centred.",
            "Exclude key notch. Remove burrs.",
        ]
    ):
        d.text(298, 340 + i * 6.3, item, 3.45, GOLD if not i else INK, not i, limit=91)
    for i, item in enumerate(
        [
            "Tongue X45.00 to 129.30 at Y68.90. Verify engagement and",
            "finger clearance against the controlled connector drawing.",
            "Keep contact wipe free of mask, paste, solder and plating bus.",
        ]
    ):
        d.text(204, 387 + i * 7, item, 3.45, limit=185)

    d.section(398, 240, 180, "06", "Fabrication notes", "REVIEW ONLY")
    notes = [
        (
            "IPC-6012 Class 2 quotation basis. Agree revision and class",
            "before order. Obtain RoHS material declarations for the lot.",
        ),
        (
            "ENIG except J1. Confirm resin flow and registration at five",
            "38 µm gaps around four 70 µm planes. Submit microsections.",
        ),
        (
            "CAD minima are 76.2 µm line, 100 µm gap and 75 µm ring.",
            "Preserve 78.4 µm lines. Obtain approval for any restack.",
        ),
        (
            "Check opens and shorts against IPC-D-356A. Compare CAM",
            "nets and drill data before test. Submit results with coupons.",
        ),
        (
            "Hold pending written approval of profile, J1 finish, VIPPO,",
            "backdrill, impedance and the supplier qualification panel.",
        ),
    ]
    for i, pair in enumerate(notes):
        y = 255 + i * 19.5
        d.text(398, y, f"{i + 1:02}", 3.5, TEAL, True)
        for j, line in enumerate(pair):
            d.text(409, y + 6.55 * j, line, 3.5, limit=169)
    d.title_block("FAB-06", "BARE BOARD    /    FABRICATION", "2:1", "1 / 1")
    d.end()
    d.c.save()


class AssemblyView:
    """A bottom view mirrors the board's X once. Reference text remains upright."""

    def __init__(self, d, back, scale, origin, status, frames):
        self.d, self.back, self.s = d, back, scale
        self.origin, self.status, self.frames = origin, status, frames
        self.layer = "B.Cu" if back else "F.Cu"

    def pos(self, x, y):
        return self.origin[0] + (-x if self.back else x) * self.s, self.origin[1] + y * self.s

    def land(self, p, edge, fill):
        d, s = self.d, self.s
        x, y = self.pos(*p.pos)
        w, h = (n * s for n in p.size)
        if p.shape == "circle":
            d.circle(x, y, w / 2, edge, fill, 0.027 * s)
        else:
            d.rect(x - w / 2, y - h / 2, w, h, edge, fill, 0.027 * s, p.ratio * min(w, h))
        if p.drill:
            d.circle(x, y, p.drill * s / 2, edge, WHITE, 0.035 * s)

    def body(self, ref, part):
        d, s = self.d, self.s
        status = self.status[ref]
        edge, fill, pad = {
            CANDIDATE: (TEAL, PALE, "#A2D4CB"),
            CONCEPT: (BLUE, ICE, "#A4BEE7"),
            DNI: (RED, ROSE, "#F1AE8B"),
        }[status]
        source = self.frames[ref]
        boxes = [g for g in children(source, "fp_rect") if prop(g, "layer").endswith(".Fab")]
        fallback = not boxes
        if fallback:
            boxes = [g for g in children(source, "fp_rect") if prop(g, "layer").endswith(".CrtYd")]
        anchor = self.pos(*part.pos)

        def local(obj, tag):
            return self.pos(*(a + b for a, b in zip(part.pos, xy(obj, tag))))

        for box in boxes:
            u, v = local(box, "start")
            a, b = local(box, "end")
            x, y, w, h = min(u, a), min(v, b), abs(a - u), abs(b - v)
            d.rect(x, y, w, h, None, fill)
            if status == DNI:
                hatch(d, x, y, w, h, s * 0.98)
        passive = ref[0] in "CR" and "poly" not in part.value
        for p in part.pads:
            self.land(p, None if passive else edge, pad)
        for box in boxes:
            u, v = local(box, "start")
            a, b = local(box, "end")
            x, y, w, h = min(u, a), min(v, b), abs(a - u), abs(b - v)
            if fallback or status == CONCEPT:
                d.c.setDash([0.32 * s, 0.13 * s])
            d.rect(x, y, w, h, edge, fill if passive else None, (0.042 if passive else 0.065) * s)
            d.c.setDash([])
        # J2/J3 have separate cage and contact envelopes.
        for line in children(source, "fp_line"):
            if prop(line, "layer").endswith(".Fab"):
                d.line(*local(line, "start"), *local(line, "end"), edge, 0.065 * s)
        first = next(p for p in part.pads if p.number in {"1", "A1"})
        fx, fy = self.pos(*first.pos)
        cx, cy = anchor
        if passive:
            # A bar on the outer edge of land 1 leaves the body readable.
            pw, ph = (s * n for n in first.size)
            if abs(fx - cx) > abs(fy - cy):
                d.rect(
                    fx + math.copysign(pw * 0.41, fx - cx) - pw * 0.09, fy - ph / 2, pw * 0.18, ph, None, TEAL
                )
            else:
                d.rect(
                    fx - pw / 2, fy + math.copysign(ph * 0.41, fy - cy) - ph * 0.09, pw, ph * 0.18, None, TEAL
                )
            if "0201" in part.value:
                # Use the open row alongside each miniature body. In-body
                # labels would have to be reduced below normal text size.
                offset = 1.26 if h > w else (-0.97 if part.pos[1] > 35 else 0.97)
                sign = 1 if offset > 0 else -1
                d.line(
                    cx,
                    cy + sign * (max(h, ph) / 2 + 0.04 * s),
                    cx,
                    cy + (offset - sign * 0.34) * s,
                    MUTED,
                    0.03 * s,
                )
                d.text(cx, cy + offset * s, ref, 0.57 * s, INK, True, "center")
                return
            length, depth = max(w, h), min(w, h)
            font = min(0.90 * depth, 0.94 * length / (0.74 * pdfmetrics.stringWidth(ref, "NVB", 1)), 0.69 * s)
            d.text(cx, cy, ref, font, INK, True, "center", limit=0.94 * length, vertical=h > w)
        else:
            radius = s * min(0.42, max(0.20, 0.39 * min(first.size)))
            d.circle(fx, fy, radius, WHITE, PIN, 0.064 * s)
            if ref == "J4":
                lx = self.pos(112.35, 9)[0]
                d.line(lx + 1.43 * s, cy, x, cy, TEAL, 0.05 * s)
                d.text(lx, cy, ref, 1.12 * s, TEAL, True, "center")
            elif ref == "U1":
                lx, ly = self.pos(65, 33)
                d.line(lx + 3.35 * s, ly, *self.pos(75.55, 33), BLUE, 0.065 * s)
                d.text(lx, ly, ref, 2.45 * s, edge, True, "center")
                d.text(lx, ly + 2.5 * s, "BGA-400", 1.16 * s, edge, True, "center")
                d.text(lx, ly + 4.15 * s, "0.80 mm pitch", 0.82 * s, MUTED, False, "center")
            elif ref in ("U2", "U3", "U4", "U5"):
                d.line(cx, y + h, cx, self.pos(0, 16.9)[1], BLUE, 0.06 * s)
                d.text(cx, self.pos(0, 18.1)[1], ref, 1.6 * s, BLUE, True, "center")
            else:
                if ref in ("J2", "J3"):
                    cx, cy = self.pos(18, part.pos[1])
                    w, h = 30 * s, 12 * s
                size = min(2.15 * s, 0.35 * h, 0.68 * w / pdfmetrics.stringWidth(ref, "NVB", 1))
                if ref.startswith("D"):
                    cx += 0.10 * s
                    size = (0.34 if ref in ASSETS else 0.47) * s
                if ref == "J5":
                    size = 1.05 * s
                if ref.startswith("L"):
                    size = 1.45 * s
                if "poly" in part.value:
                    size = 0.65 * s
                d.text(cx, cy, ref, size, edge, True, "center", bg=WHITE)
                if ref in ("J2", "J3"):
                    d.text(cx, cy + 3 * s, "DNI   /   QSFP28", 1.16 * s, RED, True, "center", bg=ROSE)

    def main(self, board):
        d, s = self.d, self.s
        left, top = (d.w - s * WIDTH) / 2, self.origin[1]
        d.polygon([self.pos(*p) for p in board.outline.exterior.coords], INK, SURFACE, 0.84)
        for k in range(0, 168):
            x, _ = self.pos(k, 0)
            length = 4.8 if k % 10 == 0 else 3 if k % 5 == 0 else 1.45
            d.line(x, top - 2, x, top - 2 - length, MUTED, 0.34)
            if k % 10 == 0:
                d.text(x, top - 11.2, k, 4.55, MUTED, True, "center")
        for k in range(0, 69):
            _, y = self.pos(0, k)
            length = 4.8 if k % 10 == 0 else 3 if k % 5 == 0 else 1.45
            for sign, x in [(-1, left), (1, left + s * WIDTH)]:
                d.line(x + sign * 2, y, x + sign * (2 + length), y, MUTED, 0.34)
                if k % 10 == 0:
                    d.text(x + sign * 13, y, k, 4.55, MUTED, True, "center")
        if self.back:
            # Show through-hole solder tails only. Do not mirror the top bodies.
            for p in board.pads:
                if p.layer == "*.Cu":
                    self.land(p, MUTED, "#D9E0E7")
        for ref, part in board.parts.items():
            if ref.startswith("H"):
                x, y = self.pos(*part.pos)
                d.c.setDash([2, 1.8])
                d.circle(x, y, 3.5 * s, GOLD, None, 0.5)
                d.c.setDash([])
                d.circle(x, y, part.pads[0].drill * s / 2, GOLD, WHITE, 0.65)
                d.text(x, y, ref, 1.06 * s, GOLD, True, "center")
            elif ref == "J1":
                for p in part.pads:
                    if p.layer == self.layer:
                        self.land(p, GOLD, AU)
                        if p.number in ("A1", "B1"):
                            d.circle(*self.pos(*p.pos), 0.255 * s, WHITE, PIN, 0.065 * s)
            elif part.layer == self.layer:
                self.body(ref, part)
        row = "A" if self.back else "B"
        d.text(
            self.pos(93, 0)[0],
            573,
            f"J1   /   {row}1 - {row}82     ·     HARD GOLD     ·     NO PASTE",
            6.3,
            GOLD,
            True,
            "center",
        )
        d.text(34, 573, "BOTTOM   /   MIRRORED X" if self.back else "TOP   /   UNMIRRORED", 6.1, INK, True)
        d.text(1157, 573, "524 REFERENCES   /   BOTH SIDES", 6.1, MUTED, True, "right")


def detail(d, board, frames, status, back, x, width, num, title, scale, bounds):
    a, b, u, v = bounds
    d.section(x, 595, width, num, title, f"{scale}:1")
    d.rect(x, 615, width, 181, RULE, SURFACE, 0.38)
    origin = x + width / 2 - (-1 if back else 1) * scale * (a + u) / 2, 705.5 - scale * (b + v) / 2
    view = AssemblyView(d, back, scale, origin, status, frames)
    for ref, p in board.parts.items():
        if p.layer == view.layer and a <= p.pos[0] <= u and b <= p.pos[1] <= v:
            for pad in p.pads:
                px, py = view.pos(*pad.pos)
                dx, dy = (scale * n / 2 for n in pad.size)
                check(
                    x < px - dx and px + dx < x + width and 615 < py - dy and py + dy < 796,
                    f"Detail cropped at {ref}",
                )
            view.body(ref, p)
    d.text(x, 809, f"CAD X {a:g} to {u:g}    /    Y {b:g} to {v:g} mm", 5.45, MUTED, True)
    d.text(x + width, 809, "COURTYARDS DASHED" if num == "01" else "LOCAL PARTS", 5.45, TEAL, True, "right")


def assembly(path, board, status, frames):
    d = Sheet(path, "Assembly drawing", large=True)
    for back in (False, True):
        side = "BOTTOM" if back else "TOP"
        layer = "B.Cu" if back else "F.Cu"
        counts = Counter(status[r] for r, p in board.parts.items() if p.layer == layer)
        number = sum(counts.values())
        check(number == (314 if back else 210), "Side count")
        d.start(
            f"Assembly drawing   /   {side}",
            f"{number} REFERENCES   /   {layer}",
            "02 / 02" if back else "01 / 02",
        )
        legend(d, counts, back)
        origin = (d.w + (1 if back else -1) * 6.5 * WIDTH) / 2, 112
        AssemblyView(d, back, 6.5, origin, status, frames).main(board)
        if back:
            detail(d, board, frames, status, back, 32, 296, "01", "Auxiliary input", 22, (138, 10, 150, 17))
            detail(d, board, frames, status, back, 350, 421, "02", "U1 bypass array", 10, (71, 29.4, 99, 42.4))
            notes = [
                "View from below. Keep CAD coordinates for placement files.",
                "H1-H4 and J1 repeat for orientation. Grey rings are top-side tails.",
                "C448-C451 positive terminal at pad 1. Verify case polarity.",
                "C114 is 0402. Check other reverse 0306 land orientations.",
                "Keep Q2 drain stencil apertures separate. Verify U16 pin 1.",
                "D5-D17 cathode at pad 1. Reserve Ø7.0 on both sides.",
                "IPC-A-610 inspection class and revision require approval.",
            ]
        else:
            detail(d, board, frames, status, back, 32, 296, "01", "Slot input", 20, (40.8, 50.5, 55, 58))
            detail(
                d,
                board,
                frames,
                status,
                back,
                350,
                421,
                "02",
                "Clock, status and PWM",
                11,
                (97, 26.1, 127, 42.1),
            )
            notes = [
                "DNI means do not install. Omit J2, J3, J5, L1-L4 and U7.",
                "Hold all concept devices. Confirm supplier drawings before fit.",
                "D1-D4 anode at pad 1. Check BGA A1 and J4 key orientation.",
                "Keep Q1 drain stencil apertures separate. Verify U15 pin 1.",
                "Qualify both reflow passes. Inspect hidden joints by X-ray.",
                "U18 and U19 monitor OR and VDDQ. Keep fingers free of solder.",
                "IPC-A-610 inspection class and revision require approval.",
            ]
        d.section(797, 595, 360, "03", "Assembly controls", "BOM   /   REV 0.6")
        for i, line in enumerate(notes):
            d.text(797, 620 + i * 12.6, f"{i + 1:02}", 6.3, TEAL, True)
            d.text(
                815,
                620 + i * 12.6,
                line,
                6.2,
                RED if not back and not i else INK,
                not back and not i,
                limit=342,
            )
        d.title_block("ASSY-06", f"PLACEMENT    /    {side}", "6.5:1", "2 / 2" if back else "1 / 2")
        d.end()
    d.c.save()


def review_bom(b, tree):
    # Individual records preserve all reference/land-pattern combinations.
    old = {}
    for row in read_csv(ROOT / "bom/bom_jlcpcb_rev05.csv"):
        for ref in row["Designator"].split(","):
            old[ref] = row
    frames = {child(f, "property")[2]: f[1] for f in children(tree, "footprint")}
    with BOM.open("w", newline="") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow("Designator Comment Footprint Side X_mm Y_down_mm Status Candidate_MPN".split())
        for ref, p in sorted(b.parts.items(), key=lambda q: (q[0][0], int(q[0][1:]))):
            if ref in ASSETS or ref == "C114":
                status = CANDIDATE
                if ref[0] in "UD":
                    mpn = p.value
                else:
                    mpn = next((v["MPN"] for v in old.values() if v["Comment"] == p.value), "")
                    if not mpn:
                        mpn = {
                            "255K_0402": "RC0402FR-07255KL",
                            "16K2_0402": "RC0402FR-0716K2L",
                            "470p_0402": "GRM1555C1H471JA01D",
                            "47K_0402": "RC0402FR-0747KL",
                        }.get(p.value, "")
            else:
                status, mpn = old[ref]["Status"], old[ref]["MPN"]
            w.writerow([ref, p.value, frames[ref], p.layer, *p.pos, status, mpn])


def drawings(b, tree):
    review_bom(b, tree)
    status, frames, hits, cuts, caps = manufacturing_data(b, tree)
    rl_config.useA85 = 0
    for face, name in (("NVR", "DejaVuSans"), ("NVB", "DejaVuSans-Bold")):
        pdfmetrics.registerFont(TTFont(face, str(Path(get_data_path()) / "fonts/ttf" / (name + ".ttf"))))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        ipc = electrical_test(b, work)
        fab = work / "FAB_DRAWING_rev06.pdf"
        asm = work / "ASSEMBLY_DRAWING_rev06.pdf"
        fabrication(fab, b, tree, hits, cuts, caps)
        assembly(asm, b, status, frames)
        for p in (ipc, fab, asm):
            shutil.copyfile(p, MFG / p.name)


def copper_graph(b):
    """Compute connectivity before consulting labels. Solid PTH lands link all 20 layers."""
    parent, labels, pins, layers = [], [], {}, defaultdict(list)

    def add(g, layer, n):
        i = len(parent)
        parent.append(i)
        labels.append(n)
        for k in b.layers if layer == "*.Cu" else [layer]:
            layers[k].append((i, g))
        return i

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for ref, part in b.parts.items():
        for p in part.pads:
            if p.net:
                pins[ref + "." + p.number] = add(p.copper(), p.layer, p.net)
    for v in b.vias:
        add(v.copper(), v.layer, v.net)
    for k in b.layers:
        for a, c, w, n in b.tracks[k]:
            add(sh.LineString([a, c]).buffer(w / 2, quad_segs=24), k, n)
        for n, fill, _ in b.zones.get(k, ()):
            for shape in sh.get_parts(fill):
                add(shape, k, n)
    for row in layers.values():
        ids, objects = zip(*row)
        for a, c in sh.STRtree(objects).query(objects, predicate="intersects").T:
            if a < c:
                parent[root(ids[a])] = root(ids[c])
    domains, names = defaultdict(set), defaultdict(set)
    for i, n in enumerate(labels):
        names[root(i)].add(n)
    for pin, i in pins.items():
        domains[labels[i]].add(root(i))
    assert all(len(x) == 1 for x in domains.values()) and len(domains) == len(b.nets) - 1
    assert all(len(x) == 1 for x in names.values())
    assert len({root(pins[k]) for k in ("J1.A2", "J5.1", "Q1.9", "U18.2")}) == 4
    assert root(pins["Q1.9"]) == root(pins["Q2.9"])
    from eval_rev02_compare import connectivity

    isolation = connectivity(b)
    isolation["output_plane"] = next(
        k for k in b.layers if k.startswith("In") and any(n == "+12V" for n, _, _ in b.zones.get(k, ()))
    )
    return dict(
        nodes=len(parent),
        pin_networks=len(domains),
        numbered_pads=len(pins),
        multi_net_components=0,
        split_pin_nets=0,
        oring=isolation,
        copper_islands_without_terminal=len(set(names) - {root(i) for i in pins.values()}),
        method="Layerwise intersection of copper, pads, vias and cached fill islands, shared IDs at PTH. Net labels used only after union. Before backdrill.",
    )


def topology(b):
    pins = {r: {p.number: p.net for p in m.pads} for r, m in b.parts.items()}
    for r, (value, nets) in ASSETS.items():
        assert b.parts[r].value == value and pins[r] == {str(i + 1): n for i, n in enumerate(nets)}
    for r, expected in {
        "J1": {"A11": "HOST_PERST_N", "B10": "3V3_AUX"},
        "J4": {"10": "HOST_PERST_N"},
        "J2": {"11": "QSFP1_SCL", "12": "QSFP1_SDA"},
        "J3": {"11": "QSFP2_SCL", "12": "QSFP2_SDA"},
        "U1": {"H1": "QSFP_SCL", "K1": "QSFP_SDA", "L15": "PCIE_PERST_N", "N17": "VCORE_PGOOD"},
        "U9": {"5": "VDDQ_EN", "14": "+3V3"},
        "U10": {"7": "VCORE_EN", "27": "VCORE_EN", "4": "VCORE_PGOOD"},
        "R20": {"1": "VCORE_EN", "2": GND},
        "R21": {"1": "VCORE_PGOOD", "2": "+3V3"},
        "R10": {"1": "PWR_READY"},
    }.items():
        assert expected.items() <= pins[r].items(), (r, pins[r])
    from itertools import product

    # Logic-level exercise after both programmable supervisor delay intervals.
    table = []
    for aux, bus, dq, core, host in product([0, 1], repeat=5):
        dq_en = aux & bus
        dq_good = dq_en & dq
        core_en = dq_en & dq_good
        ready = core_en & core
        reset_n = ready & host
        table.append([aux, bus, dq, core, host, dq_en, dq_good, core_en, ready, reset_n])
    assert sum(x[-1] for x in table) == 1
    with (MFG / "SEQUENCE_TRUTH_TABLE.csv").open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            "AUX_VALID OR_VALID VDDQ_VALID VCORE_PGOOD HOST_PERST_N VDDQ_EN VDDQ_PGOOD VCORE_EN PWR_READY PCIE_PERST_N".split()
        )
        writer.writerows(table)
    assert len({pins["U17"][str(i)] for i in (1, 2, 4, 5, 7, 8)}) == 6
    capsets = [tuple(sorted(pins[r].values())) for r in pins if r.startswith("C")]
    assert all(len(x) == 2 and x[0] != x[1] for x in capsets)
    return dict(
        mux={
            "U17": "PCA9540BDP,118",
            "address": "0x70",
            "reset": "neither",
            "0x04": "J2 / 0x50",
            "0x05": "J3 / 0x50",
        },
        interlock={r: pins[r] for r in ["U17", "U18", "U19", "U20", "U21", "U22"]},
        tvs={r: pins[r]["1"] for r in pins if r.startswith("D") and int(r[1:]) >= 5},
        capacitors=len(capsets),
        core_caps=capsets.count(tuple(sorted([CORE, GND]))),
        threshold_nominal_V={"OR": 0.405 * (1 + 255 / 10), "DQ": 0.405 * (1 + 16.2 / 10)},
        logic_rows=len(table),
        release_rows=sum(x[-1] for x in table),
        scope="Expected pin and static logic checks. Main 3V3 and clock assumed valid. Supervisor dynamics, host timing and unpowered I/O need bench verification.",
    )


def mechanical_clearances(b, tree):
    from shapely.affinity import translate

    yards = {}
    margins = []
    for fp in children(tree, "footprint"):
        r = next(v[2] for v in children(fp, "property") if v[1] == "Reference")
        assert len(child(fp, "at")) == 3
        for item in fp[2:]:
            if (
                not isinstance(item, list)
                or not item[0].startswith("fp_")
                or not prop(item, "layer", "").endswith("CrtYd")
            ):
                continue
            if item[0] == "fp_rect":
                shape = sh.box(*xy(item, "start"), *xy(item, "end"))
            elif item[0] == "fp_poly":
                shape = sh.Polygon(child(item, "pts")[1:])
            else:
                assert item[0] == "fp_circle"
                shape = sh.Point(xy(item, "center")).buffer(
                    math.dist(xy(item, "center"), xy(item, "end")), quad_segs=512
                )
            key = (r, prop(item, "layer")[0])
            assert key not in yards and shape.area > 0 and shape.is_valid
            yards[key] = translate(shape, *xy(fp))
            for p in b.parts[r].pads:
                if p.layer == key[1] + ".Cu" or p.layer == "*.Cu":
                    assert yards[key].covers(p.copper()), (r, p.number)
                    margins.append(yards[key].boundary.distance(p.copper()))
        assert (r, b.parts[r].layer[0]) in yards
    by_side = {}
    gaps = defaultdict(list)
    for side in "FB":
        keys = [r for r, k in yards if k == side]
        from itertools import combinations

        for r, q in combinations(keys, 2):
            a, c = yards[r, side], yards[q, side]
            d = round(a.distance(c), 7)
            gaps[r, side].append((d, q))
            gaps[q, side].append((d, r))
        d, r, q = min((v, r, q) for r in keys for v, q in gaps[r, side])
        assert d >= 0.2, (r, q, side, d)
        by_side[side] = dict(count=len(keys), pairs=len(keys) * (len(keys) - 1) // 2, minimum_mm=d, pair=[r, q])
    mounts = {}
    for r in ("H1", "H2", "H3", "H4"):
        h = sh.Point(b.parts[r].pos)
        values = dict(
            track=min(
                h.distance(sh.LineString([a, c])) - w / 2 for row in b.tracks.values() for a, c, w, n in row
            ),
            via=min(math.dist(b.parts[r].pos, v.pos) - v.size[0] / 2 for v in b.vias),
            pour=min(h.distance(g) for row in b.zones.values() for n, g, w in row if not g.is_empty),
            pad=min(h.distance(p.copper()) for p in b.pads if p.net),
        )
        assert min(values.values()) >= 3.5, (r, values)
        mounts[r] = dict(
            center_mm=b.parts[r].pos,
            nearest_copper_radius_mm=values,
            front=min(gaps[r, "F"]),
            back=min(gaps[r, "B"]),
        )
    cages = {}
    for r in ("J2", "J3"):
        holes = [p for p in b.parts[r].pads if p.drill]
        ys = sorted(set(p.pos[1] for p in holes))
        assert len(holes) == 10 and len(ys) == 2 and abs(ys[1] - ys[0] - 19.0) < 1e-6
        assert all(p.net == GND and p.drill == 1.05 for p in holes)
        cages[r] = dict(
            shield_PTH=10, diameter_mm=1.05, rows_y_mm=ys, row_pitch_mm=19.0, nearest=min(gaps[r, "F"])
        )
    assert len(margins) == sum(bool(p.number) for p in b.pads)
    return dict(
        footprints=len(b.parts),
        outlines=len(yards),
        sides=by_side,
        numbered_pads_inside=len(margins),
        minimum_pad_margin_mm=min(margins),
        minimum_mm=min(v["minimum_mm"] for v in by_side.values()),
        violations_below_0p2_mm=0,
        reference="Same-face closed courtyard centerlines, including both sides of J1 and H1-H4",
        mounts=mounts,
        cages=cages,
        inductors={
            r: dict(center_mm=b.parts[r].pos, nearest=min(gaps[r, "F"]), courtyard_mm=yards[r, "F"].bounds)
            for r in ("L1", "L2", "L3", "L4")
        },
    )


def inspect_ipc(b):
    src = MFG / "ipc2581" / (PCB.stem + ".xml")
    root = ET.parse(src).getroot()
    ns = "{http://webstds.ipc.org/2581}"
    cad = {i.get("refDes"): i.get("packageRef") for i in root.iter(ns + "Component")}
    packages = {i.get("name") for i in root.iter(ns + "Package")}
    refs = {}
    for group in root.iter(ns + "BomItem"):
        pieces = group.findall(ns + "RefDes")
        assert len(pieces) == int(group.get("quantity"))
        for piece in pieces:
            name = piece.get("name")
            assert name not in refs
            refs[name] = piece.get("packageRef")
    assert refs == cad and cad.keys() == b.parts.keys() and set(cad.values()) <= packages
    with (MFG / "IPC_PACKAGE_CHECK.csv").open("w", newline="") as out:
        w = csv.writer(out, lineterminator="\n")
        w.writerow(["Reference", "BOM_packageRef", "CAD_packageRef", "NumberedPins"])
        for r in sorted(cad):
            w.writerow([r, refs[r], cad[r], sum(bool(p.number) for p in b.parts[r].pads)])
    return dict(
        bom_refs=len(refs),
        cad_packages=len(set(cad.values())),
        package_mismatches=0,
        method="Exact per-reference equality after name synchronization. Physical PinRef checks use the independent CAD transform.",
    )


def read_models():
    import struct, subprocess

    glb = MECH / "nova_ax16_20l_rev06.glb"
    data = glb.read_bytes()
    magic, version, n, length, tag = struct.unpack_from("<4sIII4s", data)
    assert (magic, version, n, tag) == (b"glTF", 2, len(data), b"JSON")
    d = json.loads(data[20 : 20 + length])
    size, tag = struct.unpack_from("<I4s", data, 20 + length)
    assert tag == b"BIN\0" and size + 28 + length == n and d["buffers"] == [{"byteLength": size}]

    def read(index):
        a = d["accessors"][index]
        v = d["bufferViews"][a["bufferView"]]
        dtype = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
        dim = {"SCALAR": 1, "VEC3": 3}[a["type"]]
        offset = a.get("byteOffset", 0)
        stride = dim * np.dtype(dtype).itemsize
        assert v.get("byteStride", stride) == stride and offset + a["count"] * stride <= v["byteLength"]
        return np.frombuffer(
            data, dtype, dim * a["count"], length + 28 + v.get("byteOffset", 0) + offset
        ).reshape(-1, dim)

    triangles = 0
    for mesh in d["meshes"]:
        for piece in mesh["primitives"]:
            points = read(piece["attributes"]["POSITION"])
            norm = read(piece["attributes"]["NORMAL"])
            ids = read(piece["indices"])
            assert np.isfinite(points).all() and np.isfinite(norm).all() and norm.shape == points.shape
            assert piece["mode"] == 4 and len(ids) % 3 == 0 and ids.max() < len(points)
            triangles += len(ids) // 3
    assert triangles > 0 and all(0 <= i["mesh"] < len(d["meshes"]) for i in d["nodes"] if "mesh" in i)
    gltf = dict(
        sha256=digest(glb),
        checked_triangles_in_meshes=triangles,
        meshes=len(d["meshes"]),
        nodes=len(d["nodes"]),
        accessors=len(d["accessors"]),
        bytes=n,
        version=version,
    )
    step = glb.with_suffix(".step")
    # Run FreeCAD in its bundled environment to avoid linking incompatible Python libraries.
    source = """
import FreeCAD,Part,sys,json
shape=Part.read(sys.argv[1])
box=shape.BoundBox
print(json.dumps(dict(valid=shape.isValid(),solids=len(shape.Solids),faces=len(shape.Faces),
    bbox_mm=[box.XLength,box.YLength,box.ZLength],volume_mm3=shape.Volume)))
"""
    python = Path(os.environ.get("FREECAD_PYTHON", "/Applications/FreeCAD.app/Contents/Resources/bin/python"))
    env = dict(os.environ, PYTHONPATH=str(python.parent.parent / "lib"))
    status = subprocess.check_output([str(python), "-c", source, str(step)], env=env, text=True)
    cad = json.loads(status.strip().splitlines()[-1])
    assert cad["valid"] and cad["solids"] > 2000 and np.allclose(cad["bbox_mm"][:2], [167.65, 68.90])
    cad.update(
        sha256=digest(step), method="Open CASCADE via FreeCAD Part.read and isValid on the STEP compound"
    )
    return dict(STEP_validation=cad, GLB_validation=gltf)


def check_docs():
    from pypdf import PdfReader
    from PIL import Image

    pages = {}
    for name, total in [(BASE + "_schematics", 8), ("FAB_DRAWING_rev06", 1), ("ASSEMBLY_DRAWING_rev06", 2)]:
        reader = PdfReader(MFG / (name + ".pdf"), strict=True)
        assert len(reader.pages) == total
        pages[name] = []
        for page in reader.pages:
            stream = page.get_contents().get_data()
            assert len(stream) > 1000 and len(page.images) == 0
            pages[name].append(
                dict(
                    vector_bytes=len(stream),
                    width_mm=round(float(page.mediabox.width) * 25.4 / 72, 2),
                    height_mm=round(float(page.mediabox.height) * 25.4 / 72, 2),
                )
            )
    plots = {}
    for name in ["render_top_3d_rev06", "render_bottom_3d_rev06", "eye_32gt_rev06", "rev01_to_rev06_evolution"]:
        fn = FIG / (name + ".png")
        with Image.open(fn) as img:
            plots[name] = img.size
            img.verify()
        assert plots[name] == (
            (4064, 2016)
            if name.startswith("render")
            else (3840, 2160)
            if name.startswith("rev01")
            else (3840, 1920)
        )
    return dict(plots_px=plots, pdfs=pages)


def coupons(b, s, si_data):
    """Record actual center-to-center pitches with parallel overlap on each P conductor."""
    registry = defaultdict(set)
    necks = []
    for n, traces in s.tracks.items():
        if not n.startswith(("PCIE", "QSFP")) or not n.endswith("_P"):
            continue
        family = "PCIe" if n.startswith("PCIE") else "QSFP28"
        for tr in traces:
            registry[family, tr.layer].add(round(1000 * tr.w, 3))
            for length, pitch in intervals(tr, s.tracks[n[:-1] + "N"]):
                if family == "QSFP28":
                    assert abs(pitch - 0.214) > 1e-6
                    if pitch == 0.324:
                        necks.append(dict(pair=n[:-2], layer=tr.layer, length_mm=length))
    assert len(necks) == len(set(r["pair"] for r in necks)) == 8
    total = sum(t["length_mm"] for t in necks)
    assert abs(total - 43.36) < 0.0001
    table = [
        "# NOVA AX16 · Rev 0.6 · 阻抗测试条 / Impedance coupons",
        "",
        "**工程评审件，暂缓制造。Engineering hold.** Confirm finished conductor profiles, material lots, launch geometry, press data and reference-plane continuity with the fabricator before artwork compensation.",
        "",
        "## 截面和量测 / Cross-sections and measurement",
        "",
        "Use the actual 20-layer layup in the [fabrication drawing](FAB_DRAWING_rev06.pdf). All dimensions below are finished µm. For identical parallel lines the gap is pitch minus width. Each family’s target applies to the routed channel medians. Individual trim sections may differ. Include both a uniform reference line and a stepped replica of the routing on the same panel.",
        "",
        "| Family | Layer | Adjacent return | Cu | Press gap | Actual widths on P legs | Pitch for reference sample | Channel target |",
        "|---|---|---|---:|---:|---|---:|---|",
    ]
    for (fam, k), ws in sorted(registry.items(), key=lambda x: (x[0][0], b.layers.index(x[0][1]))):
        widths = ", ".join(f"{x:g}" for x in sorted(ws))
        table.append(
            f"| {fam} | {k} | {s.ref[k]} | {1000 * b.cu[k]:g} | {65 if k in ('F.Cu', 'B.Cu') else 54} | {widths} | 424 | {'85 ± 3 Ω' if fam == 'PCIe' else '100 ± 5 Ω'} |"
        )
    table.extend(
        [
            "",
            "Apply the 10 µm solder mask on both faces. Use the production copper treatment and weave orientation. Record the finished widths at top and base, spacings, copper and dielectric thicknesses, Dk and profile from cross-sections. Mirror coupons at both panel ends. Provide a two-launch thru plus two matched line lengths for de-embedding, and adjacent ground vias at both launches. Capture differential TDR with a 15 ps 10–90% step. For uniform lines report the middle 60% and all extrema. Use the channel replica for the 200–700 ps and 20–80% round-trip medians. Return calibrated four-port files through 16 GHz with launch definitions and loss at 15.25 and 16 GHz.",
            "",
            "PCB 外层阻焊厚 10 µm。保留参考面、同批铜箔、玻纤方向及压合工艺。测试条应包括直段、实际变宽路径和两种长度的去嵌结构。记录切片实测与 TDR 全波形，禁止只以中值代替局部检查。DDR5 另做 40 Ω 单端及 80 Ω 差分试条，限值待内存拓扑签核。",
            "",
            "## QSFP28 局部复刻 / Local replicas",
            "",
            "Add the following eight buried segments at 78.4 µm width, 324 µm pitch and 245.6 µm gap. Reproduce their original 45° entry and exit transitions. The nominal local estimate is 95.799 Ω. Thin dielectric can push these below 95 Ω. Require process adjustment, coupon measurement and engineering review before release.",
            "",
            "| Channel | Layer | Parallel length (mm) |",
            "|---|---|---:|",
            *[
                f"| {r['pair']} | {r['layer']} | {r['length_mm']:.3f} |"
                for r in sorted(necks, key=lambda x: x["pair"])
            ],
            "",
            "## 压合敏感性 / Press sensitivity",
            "",
            "| All 19 gaps | Board (mm) | PCIe static Ω | PCIe dual-window misses | QSFP static Ω | QSFP dual-window misses | QSFP neck Ω |",
            "|---|---:|---|---:|---|---:|---:|",
        ]
    )
    for key in ("95", "100", "105"):
        r = si_data["dielectric_sensitivity"][key]
        a, c = r["summary"]["PCIE"], r["summary"]["QSFP"]
        span = lambda k: "–".join(f"{x:.3f}" for x in k["static_ohm"])
        table.append(
            f"| {key}% | {r['thickness_mm']:.5f} | {span(a)} | {a['failures']}/33 | {span(c)} | {c['failures']}/16 | {r['QSFP_324um_ohm']:.3f} |"
        )
    table += [
        "",
        "依实压层位重定背钻深度。Recalculate backdrill depths from the pressed stack. Keep the 100 µm nominal residual and verify the 50 µm depth tolerance against the cut layer by microsection. Coupon measurements, supplier tolerances and calibrated three-dimensional via models remain open.",
        "",
    ]
    (MFG / "IMPEDANCE_COUPON_TABLE.md").write_text("\n".join(table))
    return dict(
        removed_pitch_um=214,
        remaining_214um=0,
        new_pitch_um=324,
        width_um=78.4,
        edge_gap_um=245.6,
        total_mm=total,
        instances=necks,
        nominal_ohm=si_data["dielectric_sensitivity"]["100"]["QSFP_324um_ohm"],
    )


def evolution(summary):
    """Compare the six released ray traces with one consistent copper-balance definition."""
    from PIL import Image
    from matplotlib.lines import Line2D

    bg, ink, muted, cyan, amber = "#071522", "#f5f9fd", "#aac0d2", "#5ee2d0", "#ffc979"
    fig = plt.figure(figsize=(19.2, 10.8), dpi=200, facecolor=bg)

    def label(x, y, s, size, color=ink, weight="normal", ha="left", mono=False):
        fig.text(
            x,
            y,
            s,
            ha=ha,
            va="center",
            fontsize=size,
            weight=weight,
            color=color,
            family="DejaVu Sans Mono" if mono else "DejaVu Sans",
        )

    def rule(x, t, y, color="#375164", lw=0.6):
        fig.add_artist(Line2D([x, t], [y, y], transform=fig.transFigure, color=color, lw=lw))

    label(
        0.048,
        0.951,
        "NOVA   /   AX16       +       PCIe GEN5  ×16       /       20 COPPER LAYERS",
        11,
        cyan,
        mono=True,
    )
    label(0.952, 0.951, "DESIGN REVIEW      •      16 DEC 2026", 10, muted, ha="right", mono=True)
    label(0.047, 0.895, "Six revisions of the AX16 accelerator", 27, ink, "bold")
    label(0.951, 0.892, "Rev 0.6    /    167.65 × 68.90 mm    /    Top view", 11, muted, ha="right")
    titles = [
        "Initial routing",
        "Ground returns",
        "Power planes",
        "Schematic parity",
        "Backdrill and bypass",
        "Power interlocks",
    ]
    descriptions = [
        "139 distant returns",
        "All 332 within 1.2 mm",
        "No tracks below 3 mil",
        "Eight schematic sheets",
        "102 backdrill sites",
        "Two isolated QSFP buses",
    ]
    for i in range(6):
        x = 0.048 + 0.31 * (i % 3)
        y = 0.848 - 0.321 * (i // 3)
        tint = amber if i == 5 else cyan
        rule(x, x + 0.283, y, tint if i == 5 else "#355467", 1.5 if i == 5 else 0.7)
        label(x, y - 0.027, f"0.{i + 1}", 13, tint, "bold", mono=True)
        label(x + 0.037, y - 0.027, titles[i], 14, ink, "bold")
        ax = fig.add_axes([x, y - 0.261, 0.283, 0.217], frameon=False)
        with Image.open(FIG / ("render_top_3d" + ("" if not i else f"_rev0{i + 1}") + ".png")) as im:
            ax.imshow(np.asarray(im), interpolation="lanczos")
        ax.set_axis_off()
        label(x, y - 0.274, descriptions[i], 10.3, ink)
        label(
            x + 0.283,
            y - 0.274,
            f"{summary['via_count'][f'rev0{i + 1}']:,} vias",
            9.6,
            tint,
            ha="right",
            mono=True,
        )
    rule(0.048, 0.951, 0.204)
    label(0.048, 0.167, "Copper balance", 15, ink, "bold")
    label(0.048, 0.127, "Largest copper-area difference", 10.5, muted)
    label(0.048, 0.102, "between mirrored layers", 10.5, muted)
    label(0.048, 0.060, "Percentage points   /   lower is better", 9.6, cyan)
    ax = fig.add_axes([0.315, 0.045, 0.630, 0.135], frameon=False)
    vals = [summary["max_mirror_delta_pp"][f"rev0{i}"] for i in range(1, 7)]
    ax.set(xlim=(-0.3, 5.3), ylim=(-0.21, 1.57))
    ax.set_axis_off()
    ax.axhline(0.6, ls=(0, (4, 4)), color=amber, lw=0.75, alpha=0.8)
    ax.plot(range(6), vals, color=cyan, lw=1.8)
    ax.fill_between(range(6), vals, 0, color=cyan, alpha=0.055)
    for i, v in enumerate(vals):
        ax.scatter([i], [v], s=50, facecolor=amber if i == 5 else cyan, edgecolor=bg, linewidth=1.3, zorder=10)
        ax.text(
            i,
            v + (0.29 if v < 0.56 else 0.145),
            f"{v:.3f}",
            ha="center",
            fontsize=10.5,
            weight="bold",
            color=ink,
        )
        ax.text(i, -0.18, f"REV 0.{i + 1}", ha="center", fontsize=9, color=muted, family="DejaVu Sans Mono")
    ax.text(-0.29, 0.72, "0.60 target", color=amber, fontsize=9)
    fig.savefig(FIG / "rev01_to_rev06_evolution.png", facecolor=bg, dpi=200)
    plt.close(fig)


def write_json(file, report):
    data = json.dumps(clean(report), sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    assert str(Path.home()) not in data
    file.write_text(data)


def release_files():
    return sorted(p for p in RELEASE.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS", ".DS_Store"))


def project_files():
    return sorted(
        p
        for p in PCB.parent.rglob("*")
        if p.is_file()
        and p.suffix != ".kicad_prl"
        and p.name != ".DS_Store"
        and not p.name.startswith(("~", "#"))
    )


def manifest():
    files = (
        release_files()
        + project_files()
        + [
            OUT,
            Path(__file__).resolve(),
            ROOT / "sim/apply_rev06_fixes.py",
            ROOT / "docs/REV06_CHANGELOG.md",
            *FIG.glob("*rev06*.png"),
        ]
    )
    assert len(set(files)) == len(files)
    lines = [f"{digest(p)}  {p.relative_to(ROOT)}" for p in sorted(files)]
    (RELEASE / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    print(len(lines), "verified assets in root-relative SHA256SUMS")


def compare_rebuild(elsewhere):
    """Compare independent exports. Ray tracing is stochastic and excluded from this comparison."""
    fields = defaultdict(int)
    paths = project_files() + [FIG / "eye_32gt_rev06.png"]
    for file in release_files():
        sub = file.relative_to(RELEASE)
        if sub.parts[0] not in ("pi", "si", "mechanical", "manufacturing"):
            continue
        paths.append(file)
    hashes = {}
    for path in paths:
        rel = path.relative_to(ROOT)
        rebuilt = elsewhere / rel
        assert rebuilt.is_file() and not rebuilt.samefile(path), rel
        hashes[str(rel)] = digest(path)
        assert hashes[str(rel)] == digest(rebuilt), str(rel)
        fields[rel.parts[2] if rel.parts[0] == "releases" else rel.parts[0]] += 1
    return dict(
        files=len(paths),
        identical=fields,
        sha256=hashes,
        excluded="Stochastic KiCad renders, derived montage, review text and self-referential checksums.",
    )


def verify_channel_files(report):
    listed = {p.stem: p for p in (RELEASE / "si/touchstone").glob("*.s4p")}
    assert listed.keys() == report.keys() and len(listed) == 49
    for name, path in listed.items():
        info = report[name]
        assert digest(path) == info["s4p_sha256"]
        rows = np.loadtxt(path, skiprows=3, max_rows=1)
        assert len(rows) == 9 and rows[0] == F[0]
    return dict(
        files=len(listed),
        points_per_file=len(F),
        min_Hz=F[0],
        max_Hz=F[-1],
        format="RI, connector P/N to ASIC P/N. Port impedances are 42.5 ohm for PCIe and 50 ohm for QSFP.",
        verification="Generation checks passivity by SVD and reimports every element and frequency in scikit-rf. Reuse checks file hashes.",
    )


def compare(reuse=False, rebuilt=None):
    assert digest(PREV) == PREV_SHA
    prior = json.loads((AUDIT / "rev05_comparison.json").read_text())
    before = prior["rev05"]
    assert before["board_sha256"] == PREV_SHA
    adversarial = json.loads((AUDIT / "redteam_si_rev05.json").read_text())["independent_metrics"]
    prior_pi = json.loads((AUDIT / "redteam_pi_rev05.json").read_text())
    prior_dfm = json.loads((AUDIT / "redteam_dfm_sch_rev05.json").read_text())
    assert prior_dfm["board_sha256"] == prior_pi["board_sha256"] == PREV_SHA
    if not reuse:
        study(serial)
        study(power)
    data = {}
    for family in ("pi", "si"):
        obj = json.loads((RELEASE / family / "model.json").read_text())
        assert obj["board_sha256"] == digest(PCB)
        data.update(obj)
    b, s, tree = load(PCB)
    geometry = mechanical_clearances(b, tree)
    graph = copper_graph(b)
    cir = topology(b)
    plan = drilling(b, s)
    drawings(b, tree)
    check = cam(b, tree)
    check["IPC2581"].update(inspect_ipc(b))
    check["IPC_D356A"] = dict(nets=len(b.nets) - 1, records=len(b.pads) + len(b.vias), unmatched=0)
    check["s4p"] = verify_channel_files(data["serial"])
    check["drill_plan"] = plan
    check["courtyard_audit"] = geometry
    check["copper_graph"] = graph
    check["circuits"] = cir
    check["disposition"] = Counter(r["Status"] for r in read_csv(BOM))
    check.update(read_models())
    data["QSFP_necks"] = coupons(b, s, data)
    widths = [w for group in b.tracks.values() for a, c, w, n in group]
    data.update(
        board=str(PCB.relative_to(ROOT)),
        counts=dict(
            s.counts,
            footprints=len(b.parts),
            nets=len(b.nets) - 1,
            numbered_pads=check["netlist_numbered_pads"],
        ),
        dfm=dfm.audit(b),
        min_width_mm=min(widths),
        stackup=dict(center_z_mm=s.z, copper_mm=s.t, dielectric_mm=s.gaps, thickness_mm=b.thickness),
    )
    stats = prior["summary"]
    si6 = data["si_summary"]
    updates = dict(
        drill_hits=sum(check["drill_hits"].values()),
        max_mirror_delta_pp=data["dfm"]["max_symmetric_delta_pp"],
        max_return_mm=si6["return_vias"]["max_mm"],
        min_track_width_mm=min(widths),
        missing_return_vias=si6["return_vias"]["over_1p2_mm"],
        nominal_mm=b.thickness,
        sub_3mil=sum(w < 0.0762 - 1e-9 for w in widths),
        via_count=len(b.vias),
    )
    for name, v in updates.items():
        stats[name]["rev06"] = v
    evolution(stats)
    check.update(check_docs())
    photos = RELEASE / "figures"
    photos.mkdir(exist_ok=True)
    for name in check["plots_px"]:
        src = FIG / (name + ".png")
        shutil.copyfile(src, photos / src.name)
    signs = data["dielectric_sensitivity"]
    metric_names = ("static_ohm", "tdr_fixed_ohm", "tdr_route_ohm")
    si6["PCIE"]["nominal_means"] = {
        k: np.mean([r[k] for n, r in data["serial"].items() if n.startswith("PCIE")]) for k in metric_names
    }
    p = data["pi"]
    a = p["AC"]
    peak = data["serial"]["QSFP2_RX1"]
    package = check["IPC2581"]
    gates = {
        f"pcie_{key}pct": (
            row["summary"]["PCIE"]["count"] == 33
            and row["summary"]["PCIE"]["failures"] == row["summary"]["PCIE"]["static_failures"] == 0
        )
        for key, row in signs.items()
    }
    gates.update(
        pcie_center=abs(si6["PCIE"]["nominal_means"]["tdr_route_ohm"] - 85) < 0.2
        and abs(si6["PCIE"]["nominal_means"]["static_ohm"] - 85) < 0.30,
        qsfp_masked_nominal=si6["QSFP"]["count"] == 16
        and si6["QSFP"]["failures"] == si6["QSFP"]["static_failures"] == 0,
        qsfp_neck=data["QSFP_necks"]["remaining_214um"] == 0 and data["QSFP_necks"]["nominal_ohm"] >= 95,
        qsfp2_rx1_15p25GHz=peak["IL_15p25GHz_dB"] <= 2.4,
        return_vias=si6["return_vias"]["total"] == 332 and si6["return_vias"]["over_1p2_mm"] == 0,
        core=p["DC"]["worst_mV"] <= 18 and p["DC"]["balls"] == 67 and p["DC"]["load_A"] == 60,
        VDDQ=p["VDDQ"]["worst_mV"] <= 8.5 and p["VDDQ"]["balls"] == 238 and p["VDDQ"]["load_A"] == 8,
        PDN_nominal=a["peak_mOhm"] < 2.5,
        PDN_stress=all(t["peak_mOhm"] < 2.5 for t in p["stress"].values()),
        dc_current=all(
            q["kcl_A"] < 1e-6 and abs(sum(q["sources_A"].values()) - q["load_A"]) < 1e-6
            for q in (p["DC"], p["VDDQ"])
        ),
        real_capacitors=cir["core_caps"] == a["capacitors"] == 173,
        copper_balance=updates["max_mirror_delta_pp"] <= 0.60,
        bare_copper=graph["split_pin_nets"]
        == graph["multi_net_components"]
        == graph["copper_islands_without_terminal"]
        == 0,
        ORing=not graph["oring"]["shared_input_copper"],
        mux=cir["mux"]["0x04"] != cir["mux"]["0x05"],
        sequence=cir["release_rows"] == 1 and cir["logic_rows"] == 32,
        tvs=len(cir["tvs"]) == 13,
        courtyard=geometry["minimum_mm"] >= 0.20
        and geometry["numbered_pads_inside"] == check["netlist_numbered_pads"],
        mounting_and_cages=len(geometry["mounts"]) == 4 and len(geometry["cages"]) == 2,
        zero_waiver=len(check["reports"]) == 4 and check["pad_net_differences"] == 0,
        IPC_2581C=package["mismatches"] == package["package_mismatches"] == 0,
        IPC_D_356A=check["IPC_D356A"]["unmatched"] == 0,
        gerbers=check["gerbers"] == 27,
        mechanical=check["STEP_validation"]["valid"] and check["GLB_validation"]["meshes"] > 0,
        vector_PDF=sum(map(len, check["pdfs"].values())) == 11,
        s4p=check["s4p"]["files"] == 49,
    )
    assert all(gates.values()), [k for k, v in gates.items() if not v]
    print(f"{len(gates)} design and file checks passed")
    controls = adversarial["dielectric_sensitivity"]["results"]["baseline"]
    old_checks = dict(
        PCB_sha256=PREV_SHA,
        PCIE_TDR_misses={key: row["summary"]["PCIE"]["failures"] for key, row in controls.items()},
        QSFP_214um_ohm=adversarial["QSFP_214um"]["uniform_ohm"],
        courtyard_um=prior_dfm["courtyard"]["F"]["min_gap_um"],
        C80_L120_mOhm=prior_pi["AC_controls"]["Ceff_x0p8_totalL_x1p2"]["peak_mOhm"],
        **prior_pi["nominal_rev05"],
    )
    models = prior["models"]
    models.update(
        SI="Quasi-TEM finite differences, 0.32 um minimum grid. Smooth copper, 10 um conformal mask Dk 3.5, Dk 3.34 Df 0.0037 at 13 GHz. Symmetric modal approximation.",
        corners="All 19 dielectric gaps move together. Mask and copper thicknesses fixed. Via lengths recomputed with 100 um cut residual at each pressed stack.",
        backdrill="102 eligible serial stubs of at least 300 um. Recalculate depth from measured layer positions. Entry tool 400 um.",
        DC="85 C, 46.2 MS/m, 20 um barrel walls. Positive paths F/In8/In11/B, 60 A distributed over 67 U1 balls and F/In9/B, 8 A over 238 U1-U5 balls. Four independent source pads per rail.",
        PDN_stress="Core impedance from 10 kHz through 30 MHz over 12001 logarithmic points. C80/L120 changes effective part C and total local L. ESR200 doubles device ESR, excluding via copper resistance.",
    )
    # Keep verified build evidence across repeat runs only if every bound artifact is unchanged.
    proof = RELEASE / "verification/rebuild.json"
    if rebuilt:
        proof.parent.mkdir(exist_ok=True)
        write_json(proof, compare_rebuild(rebuilt))
    if proof.exists():
        replay = json.loads(proof.read_text())
        assert all(digest(ROOT / rel) == value for rel, value in replay["sha256"].items())
        check["rebuild"] = {k: v for k, v in replay.items() if k != "sha256"}
    report = dict(
        project="NOVA AX16",
        revision="0.6",
        status="PASS / engineering review",
        production_ready=False,
        board=data["board"],
        board_sha256=data["board_sha256"],
        frozen_board_sha256=PREV_SHA,
        audit_inputs={q.name: digest(q) for q in sorted(AUDIT.glob("redteam_*_rev05.json"))},
        gates=gates,
        summary=stats,
        red_team_rev05=old_checks,
        rev05={
            k: before[k]
            for k in ("board", "board_sha256", "counts", "si_summary", "min_width_mm", "stackup", "dfm", "pi")
        },
        rev06=data,
        models=models,
        verification=check,
        limitations=[
            "At -5% press all 16 QSFP static weighted values are below 95 ohm. Both TDR windows pass. Thin-stack local neck is below target. A separate qualification is required.",
            "Idealized channels omit connectors, packages and calibrated via fields. TDR window medians do not constrain every section. Eyes are synthetic and cannot establish BER or PCI-SIG compliance.",
            "DC excludes ground return, package and contact drops. AC is a core-rail reduced model. Power, DDR5 and transients need supplier models, samples, thermal qualification and bench validation.",
            "Main 3V3 assumed present, AUX gates MR. U9 and U10 enable/PGOOD functions are design assumptions. Confirm reference clock, logic thresholds, one-hot I2C selection and ESD discharge paths in hardware.",
            "Concept assembly has 8 DNI, 13 concept placeholders and simplified STEP bodies. Inductors, cage posts and separate locating holes require selected vendor drawings. No authorization to fabricate or power up.",
        ],
    )
    write_json(OUT, report)
    assert digest(PREV) == PREV_SHA
    manifest()


def main():
    import argparse

    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument(
        "--reuse-studies", action="store_true", help="Require matching PCB hash and existing SI/PI results"
    )
    arg.add_argument(
        "--compare-root",
        type=Path,
        help="Second independently built project, including simulations and drawings",
    )
    arg.add_argument(
        "--manifest-only", action="store_true", help="Refresh the inventory after editing engineering notes"
    )
    args = arg.parse_args()
    if args.manifest_only:
        manifest()
    else:
        compare(args.reuse_studies, args.compare_root)


if __name__ == "__main__":
    main()
