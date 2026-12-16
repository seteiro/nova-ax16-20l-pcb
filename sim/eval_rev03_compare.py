#!/usr/bin/env python3
"""Audit the physical Rev 0.3 board using the Rev 0.1/0.2 numerical kernels.
Read-only on earlier revisions. Run apply_rev03_fixes.py --export first.
"""
from collections import Counter, defaultdict
import copy
import json
import math
import re
from contextlib import contextmanager
from xml.etree import ElementTree as ET
import numpy as np
from scipy.constants import epsilon_0, mu_0
from scipy.spatial import cKDTree
from scipy.optimize import minimize_scalar
from scipy.signal import find_peaks
import shapely as sh
from matplotlib import pyplot as plt
from matplotlib.patches import FancyBboxPatch
from matplotlib.colors import LinearSegmentedColormap, LogNorm

import dfm_copper_balance as dfm
from dfm_copper_balance import children, child, prop, xy, CORE
import pi_ac_pdn as pdn
import pi_ir_drop_fem as fem
import si_channel_audit as si
import eval_rev02_compare as prev
from eval_rev02_compare import Geometry, digest, FIG, AUDIT, A0, GND
from apply_rev03_fixes import PCB, PREV, PREV_SHA, ROOT, MFG

OUT = AUDIT / "rev03_comparison.json"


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
        assert len(self.high_tracks) == 6692 and all(len(v.contacts) == 2 for v in self.high_vias)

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


def load_board():
    t = dfm.parse(PCB.read_text())
    b = Geometry(t)
    s = SignalBoard(b, t)
    assert all(
        prop(x, "material") == "Megtron 6 R-5775(N)"
        for x in children(child(child(t, "setup"), "stackup"), "layer")
        if x[1].startswith("dielectric")
    )
    assert not list(children(t, "arc")), "Include copper arcs in width and coverage extraction"
    return b, s


CORE_PAIRS = [("In8.Cu", "In7.Cu"), ("In11.Cu", "In12.Cu")]


@contextmanager
def rail_definitions(layers):
    """Temporarily provide the physical rail names to the frozen P1 solver."""
    original = fem.RAILS
    fem.RAILS = {**original, **layers}
    try:
        yield
    finally:
        fem.RAILS = original


def dc_solve(b):
    """Symmetry reduction is exact for coincident equal sheets, ideal common via posts.
    Verify the condition on the actual polygons, contacts and full solved fields.
    """
    upper, lower = [p for p, g in CORE_PAIRS]
    assert b.cu[upper] == b.cu[lower] == 0.070
    assert b.plane(upper).equals(b.plane(lower))
    for k, g in CORE_PAIRS:
        assert b.zones[k][0][0] == CORE and b.zones[g][0][0] == GND
    ddr = copy.copy(b)
    ddr.zones = b.zones.copy()
    ddr.zones["In9.Cu"] = [z for z in b.zones["In9.Cu"] if z[0] == dfm.DDR]
    layers = {upper: (CORE, 0.85, 30.0), lower: (CORE, 0.85, 30.0), "In9.Cu": (dfm.DDR, 1.1, 8.0)}
    results = {}
    with rail_definitions(layers):
        for layer, (net, v, a) in layers.items():
            board = b if net == CORE else ddr
            coarse, _ = fem.solve(board, layer, 0.48)
            # A finer DDR grid resolves the split polygon constraints at the U9 neck.
            fine, fields = fem.solve(board, layer, 0.30 if net == CORE else 0.28)
            if layer == upper:
                first = fields[:3]
            if layer == lower:
                for a1, a2 in zip(first, fields[:3]):
                    np.testing.assert_allclose(a1, a2, rtol=1e-9, atol=1e-9)
                assert fine["terminals"] == results[upper]["terminals"]
            case = f'{fine["board_copper_um"]}um_85C'
            a0, a1 = [r["cases"][case]["worst_load_drop_mV"] for r in (coarse, fine)]
            results[layer] = dict(
                **fine,
                mesh_check=dict(
                    coarse_grid_mm=0.48,
                    coarse_elements=coarse["elements"],
                    coarse_drop_mV=a0,
                    fine_drop_mV=a1,
                    delta_pct=100 * (a0 - a1) / a1,
                ),
            )
    cases = [results[k]["cases"]["70um_85C"] for k in (upper, lower)]
    return dict(
        rails=results,
        core_current_A=sum(results[k]["assumed_current_A"] for k in (upper, lower)),
        core_drop_85C_mV=max(r["worst_load_drop_mV"] for r in cases),
        core_loss_85C_W=sum(r["plane_loss_W"] for r in cases),
        ddr_drop_85C_mV=results["In9.Cu"]["cases"]["35um_85C"]["worst_load_drop_mV"],
        method="Two identical sheets and ideal plated posts. Independent 30 A P1 FEM solves with equal terminal potentials verified node by node. Same solver and mesh steps as Rev 0.2. Positive planes only. No ground, VRM, package, contact or barrel drop.",
    )


# Additional effective C (uF), ESR (mOhm), component ESL (nH).
# MLCC values and polymer ESL are explicit modelling assumptions.
# Polymer C/ESR are nominal and specified 100 kHz max respectively.
EXTRA = {
    "220u_polyB": (220.0, 15.0, 1.2),
    "4.7u_0402": (3.0, 9.0, 0.45),
    "2.2u_0402": (1.76, 13.0, 0.45),
    "1u_0306": (0.85, 10.0, 0.18),
    "470n_0306": (0.41, 18.0, 0.18),
    "100n_0201": (0.084, 24.0, 0.30),
    "47n_0201": (0.042, 23.0, 0.30),
    "10n_0201": (0.0095, 30.0, 0.30),
}
RLC = {k: v[2:] for k, v in pdn.PARTS.items()}
RLC.update(EXTRA)
POLY = "https://search.kemet.com/component-documentation/download/specsheet/T520B227M2R5ATE015"


def ac_model(b, s):
    """Re-extract installed branches and plane overlap. Reuse A0 mounting equations."""
    pairs = {}
    for p, g in CORE_PAIRS:
        assert abs(b.layers.index(p) - b.layers.index(g)) == 1
        gap, er, loss = b.dielectric[min(b.layers.index(p), b.layers.index(g))]
        overlap = b.plane(p).intersection(b.plane(g)).area
        pairs[p] = dict(
            ground=g,
            gap_mm=gap,
            area_mm2=overlap,
            capacitance_pF=epsilon_0 * er * overlap * 1e-6 / (gap * 1e-3) * 1e12,
        )
    xmin, _, xmax, _ = b.plane(CORE_PAIRS[0][0]).bounds
    width = np.mean([p["area_mm2"] for p in pairs.values()]) / (xmax - xmin)
    squares = (xmax - xmin) / width
    cu = [sum(b.cu[k] for k in layers) for layers in zip(*CORE_PAIRS)]
    plane_r = sum(1 / t for t in cu) * 1e3 / 5.8e7 * squares
    plane_l = mu_0 * squares * 1e-3 / sum(1 / p["gap_mm"] for p in pairs.values())
    posts = [v for v in b.vias if v.net in (CORE, GND)]
    ix = sh.STRtree([sh.Point(v.pos) for v in posts])
    mounted = {}
    counts = Counter()
    direct = Counter()
    bank = defaultdict(list)
    for ref, part in b.parts.items():
        if not ref.startswith("C") or {p.net for p in part.pads} != {CORE, GND}:
            continue
        vias = {}
        for pad in part.pads:
            vias[pad.net] = [posts[i] for i in ix.query(pad.copper(), predicate="covers")]
            assert vias[pad.net] and all(v.net == pad.net for v in vias[pad.net])
        # Use one complete loop even on dual-post pads. No unverified
        # reduction in mounted ESL due to parallel barrels.
        pitch = min(math.dist(a.pos, c.pos) for a in vias[CORE] for c in vias[GND])
        (bore,) = {v.drill for vs in vias.values() for v in vs}
        p, g = CORE_PAIRS[0 if part.layer == "F.Cu" else 1]
        length = np.mean([abs(s.z[part.layer] - s.z[k]) for k in (p, g)])
        vl = mu_0 / np.pi * length * 1e-3 * np.arccosh(pitch / bore)
        vr = 2 * length * 1e-3 / (5.8e7 * np.pi * bore * pdn.PLATING * 1e-6)
        distance = b.u1_box.distance(sh.Point(part.pos))
        node = "U1" if distance < 15 else "VRM"
        kind = part.value
        counts[kind] += 1
        if distance == 0:
            direct[kind] += 1
        assert (node == "VRM") == (kind in pdn.BULK + ["220u_polyB"])
        bank[node].append(part.pos[0])
        mounted[ref] = dict(
            value=kind,
            node=node,
            side=part.layer,
            xy_mm=part.pos,
            bga_box_distance_mm=distance,
            posts_mm={n: sorted(v.pos for v in vs) for n, vs in vias.items()},
            pitch_mm=pitch,
            bore_mm=bore,
            loop_depth_mm=length,
            via_pair_nH=vl * 1e9,
            via_pair_mohm=vr * 1e3,
        )
    assert set(counts) == set(RLC)
    return dict(
        mounted=mounted,
        counts=counts,
        under_ball_field=direct,
        overlap=pairs,
        RLC_uF_mohm_nH=RLC,
        assumptions=list(EXTRA),
        GRM_source=pdn.LIBRARY,
        polymer_source=POLY,
        plane_C_pF=sum(p["capacitance_pF"] for p in pairs.values()),
        plane_R_mohm=plane_r * 1e3,
        plane_L_nH=plane_l * 1e9,
        plane_thickness_mm=b.cu[CORE_PAIRS[0][0]],
        tan_delta=loss,
        span_mm=xmax - xmin,
        bounds_mm=[xmin, xmax],
        effective_width_mm=width,
        plating_mm=pdn.PLATING,
        reg_R_mohm=pdn.REG_R_MOHM,
        reg_L_nH=pdn.REG_L_NH,
        centroid_x_mm={k: np.mean(xs) for k, xs in bank.items()},
        u1_x_mm=b.parts["U1"].pos[0],
        vrm_x_mm=np.mean(
            [p.pos[0] for r, p in b.parts.items() if r.startswith("L") and any(a.net == CORE for a in p.pads)]
        ),
    )


def impedance(f, m, distributed=False, omit=(), c_scale=1.0, l_scale=1.0):
    """A0 lossy line recursion, with optional separate x coordinates for every via pair."""
    w = 2 * np.pi * np.asarray(f)
    jw = 1j * w
    shunt = (jw + w * m["tan_delta"]) * m["plane_C_pF"] * 1e-12
    skin = (1 + 1j) * m["plane_thickness_mm"] * 1e-3 * np.sqrt(w * mu_0 * 5.8e7 / 2)
    series = m["plane_R_mohm"] * 1e-3 * (skin / np.tanh(skin)).real + jw * m["plane_L_nH"] * 1e-9
    y0 = np.sqrt(shunt / series)
    gamma = np.sqrt(series * shunt) / m["span_mm"]

    def transform(y, dx):
        t = np.tanh(gamma * dx)
        return y0 * (y + y0 * t) / (y0 + y * t)

    banks = m["centroid_x_mm"]
    load, source = (m["u1_x_mm"], m["vrm_x_mm"]) if distributed else (banks["U1"], banks["VRM"])
    admittance = defaultdict(float)
    admittance[source] += 1 / (m["reg_R_mohm"] * 1e-3 + jw * m["reg_L_nH"] * 1e-9)
    for a in m["mounted"].values():
        if a["value"] in omit:
            continue
        u, r, l = m["RLC_uF_mohm_nH"][a["value"]]
        pos = a["xy_mm"][0] if distributed else banks[a["node"]]
        admittance[pos] += 1 / (
            (r + a["via_pair_mohm"]) * 1e-3
            + jw * (l + a["via_pair_nH"]) * 1e-9 * l_scale
            + 1 / (jw * u * 1e-6 * c_scale)
        )
    total = admittance[load]
    for end in m["bounds_mm"]:
        y = 0.0
        last = end
        points = [x for x in admittance if (x - load) * (end - load) > 0]
        for x in sorted(points, reverse=bool(end > load)):
            y = transform(y, abs(x - last)) + admittance[x]
            last = x
        total += transform(y, abs(load - last))
    return 1000 / abs(total)


def band(m, **options):
    # Explicitly include both endpoints and refine every internal maximum.
    f = np.geomspace(1e4, 30e6, 30001)
    z = impedance(f, m, **options)
    assert np.isfinite(z).all()
    peaks = [(f[i], z[i]) for i in (0, -1)]
    for i in find_peaks(z)[0]:
        opt = minimize_scalar(
            lambda a: -impedance(np.exp(a), m, **options),
            bounds=np.log(f[[i - 1, i + 1]]),
            method="bounded",
            options={"xatol": 1e-12},
        )
        assert opt.success
        peaks.append((np.exp(opt.x), -opt.fun))
    freq, high = max(peaks, key=lambda p: p[1])
    return dict(
        peak_10k_30M_mohm=high,
        peak_frequency_Hz=freq,
        peaks_and_endpoints_Hz_mohm=sorted(peaks),
        grid_3001_max_mohm=z[::10].max(),
        samples=len(f),
    )


VIEW = np.unique(np.r_[np.geomspace(1e4, 1e8, 2001), 30e6])


def ac_solve(b, s):
    m = ac_model(b, s)
    z = impedance(VIEW, m)
    result = dict(
        model=m,
        target_mohm=pdn.ZT,
        step_A=pdn.STEP_A,
        **band(m),
        by_site_x=band(m, distributed=True),
        sensitivity_minus20pct_C_plus20pct_L=band(m, distributed=True, c_scale=0.8, l_scale=1.2),
        without_polymer=band(m, omit=("220u_polyB",)),
        at_100MHz_mohm=z[-1],
        method="As fitted, A0 lossy two-bank line, one RLC per physical site including VIPPO loop. Additional distributed-x check referenced to U1 and the four output inductors. No Y spreading, package, die or mutual ESL. Polymer ESR at 100 kHz. Added MLCC parameters and polymer ESL are assumed.",
    )
    return result, z


def cam_audit(board):
    reports = {}
    old = json.loads((AUDIT / "drc_summary.json").read_text())
    for name in ("raw", "refilled"):
        path = MFG / f"drc_{name}.json"
        report = json.loads(path.read_text())
        assert report["source"] == PCB.name
        counts = Counter(v["severity"] for v in report["violations"])
        assert sum(counts.values()) == sum(counts[x] for x in ("error", "warning", "exclusion"))
        assert set(report["included_severities"]) == {"error", "warning", "exclusion"}
        assert [r["key"] for r in report["ignored_checks"]] == old["drc"]["ignored_checks"]
        reports[name] = dict(
            path=str(path.relative_to(ROOT)),
            errors=counts["error"],
            warnings=counts["warning"],
            unconnected=len(report["unconnected_items"]),
            exclusions=counts["exclusion"],
            kicad=report["kicad_version"],
            sha256=digest(path),
        )
    gerbers = list((MFG / "gerbers").glob("*.gbr"))
    (job,) = (MFG / "gerbers").glob("*.gbrjob")
    spec = json.loads(job.read_text())
    assert (
        spec["GeneralSpecs"]["LayerNumber"] == 20
        and spec["GeneralSpecs"]["BoardThickness"] == board.thickness
    )
    assert spec["GeneralSpecs"]["ProjectId"]["Revision"] == "REV 0.3"
    for row in spec["DesignRules"]:
        assert row["MinLineWidth"] == min(
            w
            for k, traces in board.tracks.items()
            for a, c, w, n in traces
            if k.startswith("In") == (row["Layers"] == "Inner")
        )
    assert len(gerbers) == 27 and all(p.stat().st_size > 100 for p in gerbers)
    drill = {}
    for key in ("PTH", "NPTH"):
        path = MFG / "drill" / f"{PCB.stem}-{key}.drl"
        drill[key] = len(re.findall(r"^X", path.read_text(), re.M))
    holes = Counter()
    cu, parts = [], []
    gauge = {}
    thickness = None
    xml = MFG / "ipc2581" / (PCB.stem + ".xml")
    for _, node in ET.iterparse(xml, events=["end"]):
        tag = node.tag.split("}")[-1]
        if tag == "Stackup":
            thickness = float(node.get("overallThickness"))
        if tag == "StackupLayer" and node.get("layerOrGroupRef") in board.cu:
            gauge[node.get("layerOrGroupRef")] = float(node.get("thickness"))
        if tag == "Hole":
            holes[node.get("platingStatus")] += 1
        if tag == "Component":
            parts.append(node.get("refDes"))
        if tag == "Layer" and node.get("layerFunction") == "CONDUCTOR":
            cu.append(node.get("name"))
        node.clear()
    assert thickness == board.thickness and gauge == board.cu
    assert holes["VIA"] == len(board.vias) and holes["NONPLATED"] == drill["NPTH"]
    assert holes["PLATED"] + holes["VIA"] == drill["PTH"]
    assert set(parts) == set(board.parts) and set(cu) == set(board.layers)
    return dict(
        artifacts={
            str(p.relative_to(ROOT)): dict(bytes=p.stat().st_size, sha256=digest(p))
            for p in sorted(MFG.rglob("*"))
            if p.is_file()
        },
        drc=reports,
        ignored_checks=old["drc"]["ignored_checks"],
        schematic_parity_checked=False,
        gerbers=len(gerbers),
        excellon=drill,
        ipc2581=dict(
            sha256=digest(xml),
            holes=holes,
            component_count=len(parts),
            thickness_mm=thickness,
            cu_mm=gauge,
            copper_layers=cu,
            well_formed=True,
            eda_import_tested=False,
        ),
    )


def broadside(s):
    """Projected parallel runs between adjacent routing layers. No field attenuation inferred."""
    screened = []
    for left, right in zip(s.stack, s.stack[1:]):
        if left not in s.ref or right not in s.ref:
            continue
        one = [t for t in s.high_tracks if t.layer == left]
        two = [t for t in s.high_tracks if t.layer == right]
        ix = sh.STRtree([t.line for t in two])
        for tr in one:
            for j in ix.query(tr.line, predicate="dwithin", distance=0.24):
                other = two[j]
                hit = si.overlap(tr, other)
                if not hit or tr.net == other.net or hit[1] >= 0.24:
                    continue
                screened.append(
                    dict(
                        layers=[left, right],
                        nets=[tr.net, other.net],
                        distance_xy_mm=hit[1],
                        parallel_mm=hit[0].length,
                        segment=list(hit[0].coords),
                    )
                )
    screened.sort(key=lambda p: -p["parallel_mm"])
    return dict(
        windows=len(screened),
        largest=screened[:10],
        sum_parallel_mm=sum(x["parallel_mm"] for x in screened),
        rx14=[x for x in screened if any("PCIE_RX14" in a for a in x["nets"])],
        limits="Parallel projections within 0.24 mm across consecutive unshielded layers. Not a coupled EM simulation.",
    )


def spacing(b):
    rows = {}
    for layer in b.layers:
        traces = b.tracks[layer]
        if not traces:
            continue
        paths = [sh.LineString([a, c]) for a, c, w, n in traces]
        ix = sh.STRtree(paths)
        pairs = ix.query(paths, predicate="dwithin", distance=3.0).T
        gaps = []
        for i, j in pairs:
            if i >= j or traces[i][3] == traces[j][3]:
                continue
            d = paths[i].distance(paths[j]) - (traces[i][2] + traces[j][2]) / 2
            gaps.append((d, traces[i][3], traces[j][3]))
        rows[layer] = dict(
            min_width_mm=min(x[2] for x in traces),
            different_net_trace_gap_mm=min(gaps)[0],
            closest_trace_nets=min(gaps)[1:],
        )
    return rows


def widths(path):
    data = path.read_text()
    lines = re.findall(r"\(segment[^\n]+?\(width ([\d.]+)\)", data)
    assert len(lines) == data.count("(segment ") and lines
    return dict(
        min_track_width_mm=min(map(float, lines)),
        count=len(lines),
        segments_by_width_mm=Counter(lines),
        sub_3mil=sum(float(w) < 0.0762 for w in lines),
    )


def legacy_eyes(s, metrics):
    pair = next(p for p in s.timing()["pcie"] if p["name"] == "PCIE_RX14")
    route = si.topology(s, pair)
    data, _ = prev.channel(s, route, pair, metrics["parameters"], si.F)
    t, z = si.tdr(data)
    eq, wave, _ = si.eye(data, True)
    np.testing.assert_allclose(
        [np.median(z[(t > 200) & (t < 700)]), eq["height_mv"], eq["width_ui"]],
        [
            metrics["tdr_median_ohm"],
            metrics["equalized_eye"]["height_mv"],
            metrics["equalized_eye"]["width_ui"],
        ],
        atol=1e-7,
    )
    return (t, z), wave


def baseline(old, prior, pi):
    t = dfm.parse(PREV.read_text())
    b = Geometry(t)
    s = prev.SignalBoard(b, t)
    eyes = [
        legacy_eyes(si.Board(), prior["channel"]["board_nominal"]),
        legacy_eyes(s, old["rev02"]["channel"]),
    ]
    curves = []
    for ac, key, rev in [(pi["ac_pdn"], "before", "rev01"), (old["rev02"]["ac_pdn"], "installed", "rev02")]:
        mix = ac[key]["local_0402_mix"]
        _, band_z = prev.pdn_curve(ac["model"], mix)
        np.testing.assert_allclose(band_z.max(), old["summary"]["pdn_peak_10k_30M_mohm"][rev], rtol=2e-6)
        curves.append(pdn.impedance(pdn.branches(VIEW, ac["model"]), [mix[k] for k in pdn.LOCAL]))
    return eyes, curves


REVS = ["rev01", "rev02", "rev03"]
GATES = {
    "min_track_width_mm": (">= 0.0762 mm", lambda x: x >= 0.0762),
    "tdr_median_ohm": ("82 to 88 ohm inclusive", lambda x: 82 <= x <= 88),
    "il_16ghz_db": ("< 5 dB", lambda x: x < 5),
    "worst_lane_il_db": ("< 5 dB", lambda x: x < 5),
    "equalized_eye_height_mv": ("> 500 mV", lambda x: x > 500),
    "equalized_eye_width_ui": ("> 0.85 UI", lambda x: x > 0.85),
    "missing_return_vias": ("0 out of 332 above 1.2 mm", lambda x: x == 0),
    "core_drop_85C_mV": ("<= 25.5 mV", lambda x: x <= 25.5),
    "pdn_peak_10k_30M_mohm": ("<= 2.55 mOhm", lambda x: x <= 2.55),
    "max_mirror_delta_pp": ("< 1.5 pp", lambda x: x < 1.5),
    "shared_input_copper": ("J1 and J5 isolated", lambda x: not x),
    "drc_raw_total": ("0 issues", lambda x: x == 0),
    "drc_refilled_total": ("0 issues", lambda x: x == 0),
}


def judge(values):
    return {
        k: dict(requirement=label, **{rev: "PASS" if fn(values[k][rev]) else "FAIL" for rev in REVS})
        for k, (label, fn) in GATES.items()
    }


def compare():
    assert digest(A0) == dfm.DIGEST and digest(PREV) == PREV_SHA
    old = json.loads(prev.OUT.read_text())
    source = json.loads((AUDIT / "audit_report.json").read_text())["sources"]
    for name, ref in source.items():
        assert ref == json.loads((AUDIT / (name + ".json")).read_text())
    prior, pi = source["si_metrics"], source["pi_dfm_metrics"]
    for name, path in zip(REVS, (A0, PREV)):
        assert old[name]["board_sha256"] == digest(path)
    eyes, curves = baseline(old, prior, pi)
    b, s = load_board()
    cam = cam_audit(b)
    graph = prev.connectivity(b)
    (graph["output_plane"],) = [
        k for k, zones in b.zones.items() if k.startswith("In") and any(z[0] == "+12V" for z in zones)
    ]
    ret = prev.return_metrics(s, b, prior)
    assert len(ret["all_vias"]) == 332
    channel, timing, _ = prev.signals(s, b, prior)
    eyes.append(legacy_eyes(s, channel))
    ac, z = ac_solve(b, s)
    curves.append(z)
    balance = dfm.audit(b)
    v = b.bga_vias
    pairs = cKDTree([a.pos for a in v]).query_pairs(1.1)
    balance["u1"]["min_via_land_gap_mm"] = min(
        math.dist(v[i].pos, v[j].pos) - (v[i].size[0] + v[j].size[0]) / 2 for i, j in pairs
    )
    balance["tracks_by_layer"] = spacing(b)
    dc = dc_solve(b)
    info = {name: widths(path) for name, path in zip(REVS, [A0, PREV, PCB])}
    assert sum(len(k) for k in b.tracks.values()) == info["rev03"]["count"]
    pro = PCB.with_suffix(".kicad_pro")
    settings = json.loads(pro.read_text())["board"]["design_settings"]
    assert settings["rules"]["min_track_width"] >= 0.0762 and not settings["drc_exclusions"]
    assert not PCB.with_suffix(".kicad_dru").exists()
    stack = dict(
        layers=b.layers,
        thickness_mm=b.thickness,
        cu_mm=b.cu,
        dielectrics_mm=list(s.gaps.values()),
        dk=s.dk,
        df=s.df,
        material="Megtron 6 R-5775(N)",
        planes=s.refs,
        hs_segments_by_width_mm=Counter(f"{t.w:g}" for t in s.high_tracks),
        line_sections_copper_upper_lower_mm={k: s.sections(k) for k in s.ref},
    )
    assert b.thickness == 1.70 and len(b.cu) == 20 and len(s.gnd) == 6
    summary = {k: {rev: r[rev] for rev in REVS[:2]} for k, r in old["summary"].items()}
    latest = {
        k: channel[k]
        for k in ("tdr_median_ohm", "tdr_min_ohm", "tdr_max_ohm", "il_16ghz_db", "sdd11_16ghz_db")
    }
    for key in ("raw_eye", "equalized_eye"):
        for metric in ("height_mv", "width_ui"):
            latest[key + "_" + metric] = channel[key][metric]
        latest[key + "_worst_pattern_mv"] = channel[key]["worst_pattern"]["height_mv"]
    latest.update(
        worst_lane_il_db=max(channel["lanes_16ghz_db"].values()),
        missing_return_vias=ret["beyond_limit"],
        max_return_mm=ret["worst_via"]["distance_mm"],
        core_drop_85C_mV=dc["core_drop_85C_mV"],
        ddr_drop_85C_mV=dc["ddr_drop_85C_mV"],
        pdn_peak_10k_30M_mohm=ac["peak_10k_30M_mohm"],
        max_mirror_delta_pp=balance["max_symmetric_delta_pp"],
        aspect_ratio=balance["aspect_ratio_at_min_drill"],
        drill_hits=sum(cam["excellon"].values()),
        via_count=len(b.vias),
    )
    assert latest.keys() == summary.keys()
    for k, val in latest.items():
        summary[k]["rev03"] = val
    for k in ("min_track_width_mm", "sub_3mil"):
        summary[k] = {r: info[r][k] for r in REVS}
    summary["shared_input_copper"] = dict(
        zip(
            REVS,
            [
                old["rev01"]["shared_input_copper"],
                old["rev02"]["oring"]["shared_input_copper"],
                graph["shared_input_copper"],
            ],
        )
    )
    for case in ("raw", "refilled"):
        runs = [
            source["drc_summary"]["drc"][case],
            old["rev02"]["manufacturing"]["drc"][case],
            cam["drc"][case],
        ]
        summary["drc_" + case + "_total"] = dict(
            zip(REVS, [sum(r[k] for k in ("errors", "warnings", "unconnected", "exclusions")) for r in runs])
        )
    checks = judge(summary)
    extra = {
        k: ("PASS" if ac[k]["peak_10k_30M_mohm"] <= pdn.ZT else "FAIL")
        for k in ("by_site_x", "sensitivity_minus20pct_C_plus20pct_L")
    }
    status = {rev: ("PASS" if all(k[rev] == "PASS" for k in checks.values()) else "FAIL") for rev in REVS}
    if "FAIL" in extra.values():
        status["rev03"] = "FAIL"
    new = dict(
        board=str(PCB.relative_to(ROOT)),
        board_sha256=digest(PCB),
        project_sha256=digest(pro),
        rules=settings,
        stackup=stack,
        channel=channel,
        timing=timing,
        return_path=ret,
        broadside=broadside(s),
        ir_drop=dc,
        ac_pdn=ac,
        dfm=balance,
        oring=graph,
        manufacturing=cam,
    )
    # Capture the repeatable comparisons alongside the original audit detail.
    assert not any(p.name.endswith(".lck") for p in MFG.rglob("*"))
    assert len(b.vias) == cam["ipc2581"]["holes"]["VIA"]
    report = dict(
        basis="Frozen A0 / Rev 0.2 audit values, reconstructed RX14 eyes and fitted AC sweeps. Rev 0.3 results from the generated board. Model thresholds only.",
        production_ready=False,
        previous_audits={
            path.name: digest(path)
            for path in [
                prev.OUT,
                AUDIT / "audit_report.json",
                AUDIT / "pi_dfm_metrics.json",
                AUDIT / "si_metrics.json",
                AUDIT / "drc_summary.json",
            ]
        },
        previous_audit_sha256=digest(prev.OUT),
        summary=summary,
        checks=checks,
        rev03_additional_pdn_checks=extra,
        status=status,
        widths=info,
        rev01=old["rev01"],
        rev02=old["rev02"],
        rev03=new,
        ac_sweep_10k_100M=dict(
            frequency_Hz=VIEW.tolist(), impedance_mohm={r: c.tolist() for r, c in zip(REVS, curves)}
        ),
        limitations="Uncoupled quasi-static line cuts omit broadside aggressors. No package, connector or mask in SI. DC includes only positive planes with ideal via posts. AC includes lumped mounting loops. No physical measurements, compliance certification or schematic parity.",
    )
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(json.dumps(si.rounded(summary), indent=2))
    print(status, extra)
    return report, eyes, curves


POSTER = FIG / "rev01_02_03_evolution.png"


def poster(report, eyes, curves):
    """4K, true PRBS density plots and all three complete response curves."""
    from matplotlib.ticker import NullLocator
    from matplotlib.lines import Line2D
    from matplotlib.colors import to_rgb
    from scipy.ndimage import gaussian_filter

    bg, panel, edge = "#060d18", "#0d192a", "#23364b"
    white, muted, faint = "#f2f7ff", "#a2bad1", "#7694b3"
    mint = "#52f1ca"
    colors = ["#ffae68", "#98a5ff", mint]
    mono = "DejaVu Sans Mono"
    m = report["summary"]
    vals = lambda key: [m[key][r] for r in REVS]
    fig = plt.figure(figsize=(24, 13.5), dpi=160, facecolor=bg)

    def txt(x, y, val, size=13, col=white, weight="normal", ha="left", face="DejaVu Sans", **kw):
        return fig.text(
            x, y, val, fontsize=size, color=col, weight=weight, ha=ha, va="center", family=face, **kw
        )

    def line(x, y, X, Y, c=edge, lw=0.8):
        fig.add_artist(Line2D([x, X], [y, Y], color=c, linewidth=lw, transform=fig.transFigure))

    def box(x, y, w, h):
        fig.add_artist(
            FancyBboxPatch(
                (x, y),
                w,
                h,
                boxstyle="round,pad=0,rounding_size=.011",
                transform=fig.transFigure,
                ec=edge,
                lw=0.8,
                fc=panel,
                zorder=-3,
            )
        )

    def axes(pos):
        a = fig.add_axes(pos, facecolor="none")
        a.tick_params(length=0, pad=6, labelsize=11, colors=muted)
        a.grid(True, color=edge, lw=0.7, alpha=0.9)
        a.set_axisbelow(True)
        for sp in a.spines.values():
            sp.set_visible(False)
        return a

    def triplet(x, y, values, fmt, step):
        for i, (c, v) in enumerate(zip(colors, values)):
            txt(x + i * step, y, fmt.format(v), 15, c, "bold", ha="center", face=mono)

    def traces(ax, x, vs):
        for j, (y, c) in enumerate(zip(vs, colors)):
            ax.plot(x, y, lw=5.8 if j == 2 else 4.7, color=c, alpha=0.08, solid_capstyle="round")
            ax.plot(x, y, lw=2.65 if j == 2 else 1.9, color=c, solid_capstyle="round")

    for x, y, w in [
        (0.031, 0.512, 0.478),
        (0.521, 0.512, 0.448),
        (0.031, 0.157, 0.478),
        (0.521, 0.157, 0.448),
    ]:
        box(x, y, w, 0.341)
    # Header and revision key
    for i in range(4):
        line(0.036 + i * 0.005, 0.946, 0.043 + i * 0.005, 0.972, mint, 4.4)
    txt(0.068, 0.959, "NOVA   /   AX16", 18, white, "bold", face=mono)
    txt(
        0.207,
        0.959,
        "20-LAYER ACCELERATOR    /    PCIe GEN5 ×16    /    DDR5    /    2 × 100G",
        12,
        muted,
        face=mono,
    )
    txt(0.031, 0.904, "Three generations of board design", 30, white, "bold")
    for i, c in enumerate(colors):
        x = 0.666 + 0.108 * i
        line(x, 0.904, x + 0.022, 0.904, c, 3.1)
        txt(x + 0.029, 0.904, f"Rev 0.{i+1}", 15, c, "bold")
    count = sum(x["rev03"] == "PASS" for x in report["checks"].values())
    txt(
        0.967,
        0.959,
        f"REV 0.3     {count} / {len(report['checks'])} CHECKS    {report['status']['rev03']}",
        13,
        mint,
        "bold",
        "right",
        mono,
    )
    # TDR
    txt(0.048, 0.816, "01", 14, mint, "bold", face=mono)
    txt(0.074, 0.816, "RX14 differential TDR", 18, white, "bold")
    txt(0.49, 0.816, "85 ± 3 Ω", 15, mint, "bold", "right", mono)
    txt(0.048, 0.777, "Median from 200 to 700 ps", 12, muted)
    triplet(0.273, 0.777, vals("tdr_median_ohm"), "{:.2f} Ω", 0.089)
    ax = axes([0.068, 0.565, 0.419, 0.18])
    ax.set(xlim=(0, 1100), ylim=(38, 104), yticks=[40, 55, 70, 85, 100])
    ax.set_xticks([0, 200, 400, 600, 800, 1000], ["0", "200", "400", "600", "800", "1,000 ps"])
    ax.axhspan(82, 88, color=mint, alpha=0.14, lw=0)
    for i in [200, 700]:
        ax.axvline(i, color=faint, ls=(0, (3, 4)), lw=0.8)
    t = eyes[0][0][0]
    traces(ax, t, [a[0][1] for a in eyes])
    # Eye plots, same voltage and time scale, using the raw simulation samples.
    txt(0.539, 0.816, "02", 14, mint, "bold", face=mono)
    txt(0.565, 0.816, "32 GT/s equalized eyes", 18, white, "bold")
    txt(0.952, 0.816, "PRBS15   /   RX14", 12, muted, "normal", "right", mono)
    for i, ((_, wave), c) in enumerate(zip(eyes, colors)):
        x = 0.54 + i * 0.14
        cx = x + 0.066
        txt(cx, 0.775, f"REV 0.{i+1}", 12, c, "bold", "center", mono)
        ax = fig.add_axes([x, 0.598, 0.132, 0.152], facecolor=bg)
        for sp in ax.spines.values():
            sp.set_visible(False)
        # Periodic phase interpolation across neighbour UIs for a smooth raster.
        bins = np.linspace(-475, 475, 331)
        up = 4
        cols = []
        for j in range(si.SPS):
            left = wave[:, j]
            right = wave[:, j + 1] if j + 1 < si.SPS else np.roll(wave[:, 0], -1)
            for d in np.arange(up) / up:
                cols.append(np.histogram(left + (right - left) * d, bins=bins)[0])
        density = gaussian_filter(np.array(cols, dtype=float).T, (1.15, 1.2), mode=["constant", "wrap"])
        density = np.tile(density, (1, 3))[:, si.SPS * up // 2 : si.SPS * up * 5 // 2]
        shade = tuple(0.32 * z for z in to_rgb(c))
        cmap = LinearSegmentedColormap.from_list("phosphor", [bg, shade, c, "#ffffff"])
        ax.imshow(
            density + 1,
            extent=[-1, 1, -475, 475],
            origin="lower",
            aspect="auto",
            cmap=cmap,
            norm=LogNorm(1, 1800),
            interpolation="bilinear",
        )
        ax.axhline(0, lw=0.45, color=muted, alpha=0.55, ls="--")
        ax.axvline(0, lw=0.5, color=muted, alpha=0.55, ls="--")
        ax.set(xticks=[], yticks=[])
        txt(cx, 0.573, f"{vals('equalized_eye_height_mv')[i]:.1f} mV", 17, c, "bold", "center", mono)
        txt(cx, 0.541, f"{vals('equalized_eye_width_ui')[i]:.3f} UI", 13, muted, "normal", "center", mono)
    # PDN. The test band ends at 30 MHz. Keep the extension visible.
    txt(0.048, 0.461, "03", 14, mint, "bold", face=mono)
    txt(0.074, 0.461, "Core PDN impedance", 18, white, "bold")
    txt(0.49, 0.461, "≤ 2.55 mΩ", 15, mint, "bold", "right", mono)
    txt(0.048, 0.422, "Peak from 10 kHz to 30 MHz", 12, muted)
    triplet(0.273, 0.422, vals("pdn_peak_10k_30M_mohm"), "{:.2f} mΩ", 0.089)
    ax = axes([0.068, 0.209, 0.419, 0.184])
    ax.set(xscale="log", yscale="log", xlim=(1e4, 1e8), ylim=(0.45, 36))
    ax.set_yticks([0.5, 1, 2.55, 5, 10, 25], ["0.5", "1", "2.55", "5", "10", "25"])
    ax.set_xticks([1e4, 1e5, 1e6, 1e7, 3e7, 1e8], ["10 kHz", "100 kHz", "1 MHz", "10 MHz", "30", "100 MHz"])
    ax.yaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_minor_locator(NullLocator())
    ax.axvspan(3e7, 1e8, color=faint, alpha=0.1, lw=0)
    ax.fill_between([1e4, 3e7], [0.45, 0.45], [2.55, 2.55], color=mint, alpha=0.07)
    ax.plot([1e4, 3e7], [2.55] * 2, lw=1.1, color=mint, ls="--")
    ax.axvline(3e7, color=faint, lw=0.8, ls=(0, (3, 4)))
    traces(ax, VIEW, curves)
    for c, curve in zip(colors, curves):
        k = np.argmax(curve[VIEW <= 3e7])
        ax.scatter(VIEW[k], curve[k], s=37, color=c, zorder=4, edgecolor=bg, lw=1)
    ax.text(5.6e7, 0.68, "EXT.", color=muted, fontsize=10, ha="center", family=mono)
    # Positive-plane IR drop at 85 C.
    txt(0.539, 0.461, "04", 14, mint, "bold", face=mono)
    txt(0.565, 0.461, "Core voltage drop", 18, white, "bold")
    txt(0.952, 0.461, "≤ 25.5 mV", 15, mint, "bold", "right", mono)
    txt(0.539, 0.421, "60 A at 85°C    /    0.85 V rail    /    Positive planes only", 12, muted)
    ax = axes([0.606, 0.204, 0.334, 0.181])
    ax.set(xlim=(0, 164), ylim=(-0.58, 2.58), yticks=[], xticks=[0, 25.5, 50, 75, 100, 125, 150])
    ax.set_xticklabels(["0", "25.5", "50", "75", "100", "125", "150 mV"])
    ax.axvspan(0, 25.5, color=mint, alpha=0.075)
    ax.axvline(25.5, color=mint, ls="--", lw=1.3)
    for i, (drop, c) in enumerate(zip(vals("core_drop_85C_mV"), colors)):
        y = 2 - i
        ax.barh(y, drop, color=c, height=0.42, zorder=3)
        ax.text(-5, y, f"Rev 0.{i+1}", color=white, fontsize=13, va="center", ha="right", weight="bold")
        ax.text(drop + 3, y, f"{drop:.2f}", color=c, fontsize=14, family=mono, va="center", weight="bold")
    # Bottom summary
    for i, (label, value) in enumerate(
        [
            (
                "MINIMUM TRACK",
                f"{vals('min_track_width_mm')[-1]*1000:.1f} µm   /   {vals('min_track_width_mm')[-1]/.0254:.2f} mil",
            ),
            ("RX14 LOSS AT 16 GHz", f"{vals('il_16ghz_db')[-1]:.2f} dB"),
            ("RETURNS OVER 1.2 mm", f"{vals('missing_return_vias')[-1]} / 332"),
            ("MAX. COPPER IMBALANCE", f"{vals('max_mirror_delta_pp')[-1]:.3f} pp"),
            (
                "DRC ISSUES",
                f"{vals('drc_raw_total')[-1]} raw   /   {vals('drc_refilled_total')[-1]} refilled",
            ),
        ]
    ):
        x = 0.04 + 0.19 * i
        if i:
            line(x - 0.018, 0.076, x - 0.018, 0.13)
        txt(x, 0.119, label, 11.6, muted, "bold", face=mono)
        txt(x, 0.085, value, 17, mint, "bold")
    line(0.031, 0.054, 0.969, 0.054)
    txt(
        0.033,
        0.029,
        "CAD AND SIMULATION    /    Isolated channel model   •   Fitted capacitor values   •   No bench measurements",
        11,
        muted,
    )
    txt(
        0.967,
        0.029,
        "AX16    /    " + report["rev03"]["board_sha256"][:16],
        11,
        muted,
        "normal",
        "right",
        mono,
    )
    fig.savefig(POSTER, dpi=160, facecolor=bg)
    plt.close(fig)


CHANGELOG = ROOT / "docs/REV03_CHANGELOG.md"


def changelog(r):
    m, a = r["summary"], r["rev03"]
    ac, dc, si3 = a["ac_pdn"], a["ir_drop"], a["channel"]
    model = ac["model"]
    rail = dc["rails"]["In8.Cu"]
    cam = a["manufacturing"]
    bside = a["broadside"]
    steps = [
        ("min_track_width_mm", "最小线宽 / Minimum track, mm", 4),
        ("tdr_median_ohm", "RX14 TDR 中位数 / Median, Ω", 3),
        ("il_16ghz_db", "RX14 插损 / Loss at 16 GHz, dB", 3),
        ("worst_lane_il_db", "32 条 PCIe 通道最差插损 / Worst loss, dB", 3),
        ("equalized_eye_height_mv", "均衡眼高 / EQ height, mV", 2),
        ("equalized_eye_width_ui", "均衡眼宽 / EQ width, UI", 6),
        ("missing_return_vias", "超距回流 / Returns beyond 1.2 mm", 0),
        ("core_drop_85C_mV", "核心压降 / Core drop at 85°C, mV", 3),
        ("pdn_peak_10k_30M_mohm", "10 kHz – 30 MHz 峰值 / Peak, mΩ", 3),
        ("max_mirror_delta_pp", "镜像残铜最大差 / Max. imbalance, pp", 5),
        ("shared_input_copper", "J1 与 J5 直接共铜 / Shared input", 0),
        ("drc_raw_total", "原始 DRC / Raw issues", 0),
        ("drc_refilled_total", "重铺 DRC / Refilled issues", 0),
    ]

    def row(key, label, places):
        cells = []
        for rev in REVS:
            value = m[key][rev]
            cell = ("Yes" if value else "No") if isinstance(value, bool) else f"{value:.{places}f}"
            cells.append(f"{cell} · {r['checks'][key][rev]}")
        return "| " + " | ".join([label, *cells]) + " |"

    table = "\n".join(row(*x) for x in steps)
    counts = model["counts"]

    def model_row(k):
        c, esr, esl = model["RLC_uF_mohm_nH"][k]
        return (
            f"| {k} | {counts[k]} | {model['under_ball_field'].get(k,0)} | {c:.5g} | {esr:.5g} | {esl:.5g} |"
        )

    bank = "\n".join(map(model_row, sorted(counts, key=lambda k: -RLC[k][0])))
    closest = min(t["different_net_trace_gap_mm"] for t in a["dfm"]["tracks_by_layer"].values())
    first = ac["peaks_and_endpoints_Hz_mohm"][1]
    undamped = ac["without_polymer"]["peaks_and_endpoints_Hz_mohm"][1]
    pct = lambda key: 100 * (1 - m[key]["rev03"] / m[key]["rev02"])
    profile = " / ".join(str(round(g * 1000)) for g in a["stackup"]["dielectrics_mm"])
    msg = f"""# NOVA AX16 · Rev 0.3 工程改版记录 / Engineering change record

**{r['status']['rev03']} · {len(steps)} 项板级设计检查。** Rev 0.3 在标称模型下达到四项改版目标。相比 Rev 0.2，核心正电源平面压降下降 {pct('core_drop_85C_mV'):.1f}%，带内阻抗峰值下降 {pct('pdn_peak_10k_30M_mohm'):.1f}%。仍需板厂复核、样板测试和系统签核。

**{r['status']['rev03']} · {len(steps)} CAD and model checks.** The four requested design changes meet the specified nominal thresholds. Geometry and DRC come from KiCad. Electrical values are simulations. Fabrication, assembly and power-up still require engineering approval.

[PCB](../hardware/{PCB.name}) · [Project](../hardware/{PCB.stem}.kicad_pro) · [Audit JSON](../audit/{OUT.name}) · [Manufacturing](../releases/rev03/manufacturing/) · [Top view](figures/render_top_3d_rev03.png) · [Bottom view](figures/render_bottom_3d_rev03.png)

![Three revisions of the NOVA AX16 board](figures/{POSTER.name})

## 三代对照 / Comparison

| 项目 / Metric | Rev 0.1 | Rev 0.2 | Rev 0.3 |
| --- | ---: | ---: | ---: |
{table}

电气门槛取 RX14 在 200–700 ps 内的 TDR 中位数 82–88 Ω，16 GHz 插损 < 5 dB，均衡眼高 > 500 mV、眼宽 > 0.85 UI。332 个高速换层过孔中，距最近 GND 孔超过 1.2 mm 的数量必须为零。另核对 32 条 PCIe 路径中的最差插损。

The trace floor is 3.000 mil or 76.2 µm. The largest mirrored copper difference must stay below 1.5 percentage points. The 60 A positive-plane limit is 25.5 mV at 85°C. The AC budget uses a separate 10 A step and 25.5 mV of ripple, giving 2.55 mΩ from 10 kHz through 30 MHz. Allocating the full 3% to each separate test leaves a combined transient budget to verify.

## 01 · 叠层、线宽与信号完整性 / Stack and signal integrity

20 层总厚 1.700 mm，含双面各 10 µm 阻焊。19 层介质由顶到底的厚度为 **{profile} µm**。按 [Megtron 6 R-5775(N)]({si3['parameters']['source']}) 标称材料建模，13 GHz 取 Dk 3.34、Df 0.0037，铜面 Rq 假设为 0.4 µm。外铜 35 µm，内层信号铜 12 µm，六张 GND 为 18 µm。

| 用途 / Function | KiCad layers | 说明 / Geometry |
| --- | --- | --- |
| Microstrip | F.Cu, B.Cu | 72 µm to ground |
| Ground | In1, In4, In7, In12, In15, In18 | Adjacent to every routing layer |
| Dual stripline | In2/3, In5/6, In13/14, In16/17 | 55 µm to the nearer ground, 93 µm between signal layers |
| Core 0.85 V | In8, In11 | 70 µm each, 48 µm to In7 and In12 respectively |
| Other rails | In9, In10 | 35 µm each, In9 split between VDDQ and +12 V, In10 dedicated to +3V3 |

原 In3 与地之间夹着信号层，直接把一层介质减到 48 µm 无法形成相邻电源地对。本次重排了铜层，内层高速走线到两张参考地的面间距离为 55 µm 与 160 µm。远侧距离包含 93 µm 介质和相邻信号层的 12 µm 高度。线宽依次为内层 / 表层，PCIe 111.6 / 183 µm，QSFP 与辅助时钟 76.2 / 137 µm，DDR5 115 / 200 µm。全板 {r['widths']['rev03']['count']:,} 段走线中，低于 3 mil 的数量由 {m['sub_3mil']['rev02']:,} 降至零。异网走线间实测最小边距为 {closest*1000:.1f} µm，此数仅统计线与线。

RX14 uses a 0.750 mm dominant surface pitch and 0.424 mm on In13. The isolated quasi-static sections are {si3['sections'][0]['z_diff_ohm']:.2f} Ω and {si3['sections'][1]['z_diff_ohm']:.2f} Ω. The cascaded response includes skin loss, dispersion and open stubs. With a 15 ps step the median is {si3['tdr_median_ohm']:.3f} Ω. The full 0–1100 ps range is {si3['tdr_min_ohm']:.2f}–{si3['tdr_max_ohm']:.2f} Ω, including launches. The 82–88 Ω gate applies to the median only. The worst PCIe loss occurs on {si3['worst_lane']}. A seeded 32 GT/s PRBS15 simulation uses one 32,767-bit period, 64 samples/UI, FFE, CTLE and five DFE taps. Eye height uses the 1st and 99th percentiles. A single period cannot establish BER.

所有 87 个原有小回流地孔均接入六层地，最远的高速孔到地孔距离为 {m['max_return_mm']['rev03']:.4f} mm。相邻信号层存在宽边耦合风险，按投影间距 < 0.24 mm 筛出 {bside['windows']} 段异网平行重叠，其中 RX14 有 {len(bside['rx14'])} 段。最长 {bside['largest'][0]['parallel_mm']:.3f} mm，涉及 {bside['largest'][0]['nets'][0]} 与 {bside['largest'][0]['nets'][1]}。需重点做 QSFP 多导体场求解。每段孤立线截面均按相邻信号铜缺席处建模，不能由过孔距离推断串扰达标。

All 87 small return stitches contact all six ground fills. The nearest-ground test covers every high-speed transition. Adjacent signal layers have {bside['windows']} close parallel projections. The longest is {bside['largest'][0]['parallel_mm']:.3f} mm on QSFP. The isolated RX14 model omits aggressors, mask, connectors, package parasitics and plane detours. Full-wave extraction and coupon measurements remain necessary.

## 02 · 并联供电 / Parallel power delivery

两张核心层的实际敷铜、钻孔、厚度及源负载位置一致。四相输出共用 {rail['source_vias']} 个电源孔，U1 区域共用 {rail['sink_vias']} 个负载孔。把共用孔柱视为等电位连接后，可通过对称性把 60 A 分成两层各 30 A。分别在两张实际铜面求解，并逐节点核对电位。每层细网格有 {rail['nodes']:,} 个节点和 {rail['elements']:,} 个三角形，电流守恒误差 {rail['current_balance_error_A']:.2e} A。

The same P1 triangular FEM solver gives {rail['mesh_check']['coarse_drop_mV']:.3f} mV at 0.48 mm mesh spacing and {dc['core_drop_85C_mV']:.3f} mV at 0.30 mm. The two layers dissipate {dc['core_loss_85C_W']:.3f} W together. Ideal shared posts and equal fields justify parallel reduction. The result covers the positive planes only. Add barrel, ground, contact, regulator and package losses to estimate ball voltage.

**代价 / Trade-off.** VDDQ 移到 In9 分区并减至 35 µm 后，8 A、85°C 的压降从 {m['ddr_drop_85C_mV']['rev02']:.3f} mV 升至 {dc['ddr_drop_85C_mV']:.3f} mV。DDR 网格步长从 0.48 mm 细化到 0.28 mm，避免分区轮廓的边界网格缺口。The shared In9 layer increases DDR drop. Review VDDQ margin and the +12 V feed near U9 before release. Copper connectivity still separates J1 and J5 and joins the two MOSFET drains on +12 V. Reverse-current and hot-plug behavior require powered testing.

## 03 · 去耦与阻尼 / Decoupling and damping

共 {sum(counts.values())} 颗核心去耦，其中 {sum(model['under_ball_field'].values())} 颗中心位于 U1 球阵范围内。80 颗 0805 保留在稳压器端。C110 与 C114 改用反几何 0306，每端各接两孔。六个既有位置改为 0201，新增 C417–C462，含四颗 220 µF 聚合物钽及沿球阵边缘布置的 100 nF 去耦电容。对每颗电容按网络查找焊盘内的实际孔，使用板图提取的孔距、孔径、叠层深度和假设 20 µm 镀铜估计安装回路。双孔焊盘仍按单回路保守估算。

The target-impedance approach follows the design principles discussed by [Larry Smith and Eric Bogatin](https://www.pearson.com/en-us/subject-catalog/p/bogatin-signal-and-power-integrity-simplified-3rd-edition/P200000000140?view=educator). Short current loops reduce mounting inductance. Controlled ESR damps the low-frequency mode. Smaller power-to-ground separation increases capacitance and reduces external loop inductance. See [AMD UG583 on mounting inductance](https://docs.amd.com/r/en-US/ug583-ultrascale-pcb-design/Capacitor-Mounting-Inductance) and [placement](https://docs.amd.com/r/en-US/ug583-ultrascale-pcb-design/Capacitor-Placement-Background). Capacitance steps and package counts are design choices for this board.

| 板上标称 / CAD value | 数量 / Qty | U1 下方 / Under U1 | Effective µF | ESR mΩ | ESL nH |
| --- | ---: | ---: | ---: | ---: | ---: |
{bank}

原有五种电容沿用仓库的 [Murata GRM 等效参数]({pdn.LIBRARY})。聚合物器件采用 [KEMET T520B227M2R5ATE015]({POLY}) 的 220 µF、2.5 V 与 100 kHz 下 15 mΩ 规格。新增 MLCC 的有效容值、ESR、ESL 及聚合物 ESL 都是假设，需用偏压、温度和封装对应的供应商曲线替换。0306 的三维外形采用缩放的 0603 模型。板上部分概念器件只有焊盘和丝印。

The original five GRM equivalents retain their frozen parameters. Added MLCC values and polymer ESL are engineering assumptions. The table excludes the via-pair parasitics, which are added per site in the calculation. A scaled 0603 STEP envelope represents the 0306 body. Some inherited concept footprints have no solid model.

- 两对平面经反焊盘和钻孔扣除后总计约 {model['plane_C_pF']/1000:.3f} nF，Rev 0.2 为 {r['rev02']['ac_pdn']['model']['plane_C_pF']/1000:.3f} nF。使用原审计的有损传输线与两个电容组模型，扫描 30,001 个对数频点，包含端点并局部细化全部峰值。最大值 {ac['peak_10k_30M_mohm']:.4f} mΩ 位于 {ac['peak_frequency_Hz']/1e6:.3f} MHz。移除聚合物支路后，约 {first[0]/1000:.1f} kHz 的峰从 {first[1]:.3f} 升至 {undamped[1]:.3f} mΩ。
- The two-bank sweep peaks at {ac['peak_10k_30M_mohm']:.4f} mΩ. Resolving individual X positions yields {ac['by_site_x']['peak_10k_30M_mohm']:.4f} mΩ. With effective capacitance down 20% and mounted branch inductance up 20% together, that model reaches {ac['sensitivity_minus20pct_C_plus20pct_L']['peak_10k_30M_mohm']:.4f} mΩ. Neither variant resolves lateral current spreading in Y, mutual inductance or silicon and package resonances.
- 100 MHz 扩展视图为 {ac['at_100MHz_mohm']:.3f} mΩ。The extended plot reaches {ac['at_100MHz_mohm']:.3f} mΩ at 100 MHz. The 2.55 mΩ test stops at 30 MHz.

## 04 · 制造复核 / Fabrication review

[原始 DRC](../{cam['drc']['raw']['path']}) 和 [重铺 DRC](../{cam['drc']['refilled']['path']}) 均为零错误、零警告、零排除、零未连接。独立项目统一铜间距 0.10 mm、孔到铜 0.17 mm、孔到孔 0.25 mm，电源内层覆铜间距 0.15 mm，未设置 .kicad_dru 例外或项目级排除。沿用 KiCad 的五个默认忽略项，详见 JSON。没有原理图一致性验证。

Both KiCad {cam['drc']['raw']['kicad']} reports use all severities with the same default ignored checks as Rev 0.1. The {cam['gerbers']} Gerbers, Excellon files ({cam['excellon']['PTH']:,} PTH and {cam['excellon']['NPTH']} NPTH) and [IPC-2581C](../releases/rev03/manufacturing/ipc2581/{PCB.stem}.xml) agree on the relevant layer, drill and component counts. The XML contains {cam['ipc2581']['component_count']} components and the 20 copper gauges match the CAD stack. Re-import into the fabricator's CAM system remains pending.

1.70 mm 是本任务给出的板厚上限，正公差余量为零。板厂需回签压合、玻纤含胶量、阻抗试条、双面 20° 斜边切深与硬金窗口。最小孔径 0.20 mm，厚径比 8.5 比 1，最小标称孔环 75 µm。必须评估填孔盖铜、套准、2 oz 蚀刻和局部翘曲。镜像残铜差最大的一对是 In2 与 In17。

At the requested upper thickness limit there is no room for positive fabrication tolerance. Confirm the connector drawing, press targets, 20° bevel, hard gold, 8.5-to-1 via plating, planar filled and capped vias, registration and physical pin maps. Copper symmetry screens global coverage only. SI/PI simulation and zero DRC cannot certify compliance or authorize power-up.

## 复现 / Reproduction

在仓库根目录执行。Use Python 3.9+, the repository simulation dependencies and KiCad 10 with the STEP libraries installed.

```sh
python3 sim/apply_rev03_fixes.py --export
python3 sim/eval_rev03_compare.py
python3 -m pytest -v
shasum -a 256 hardware/pcie_accel_20l*.kicad_pcb
```

脚本只读取旧版电路板与审计记录。旧版 SI 波形和装配后的 PDN 曲线会重新计算并校验。Legacy DC, DFM and DRC values come from the frozen audit snapshots. Rev 0.3 uses the generated PCB, saved fills, DRC and exported files. Export timestamps may change.

| PCB | SHA-256 |
| --- | --- |
| Rev 0.1 | `{r['rev01']['board_sha256']}` |
| Rev 0.2 | `{r['rev02']['board_sha256']}` |
| Rev 0.3 | `{r['rev03']['board_sha256']}` |
"""
    CHANGELOG.write_text(msg)


if __name__ == "__main__":
    report, eyes, curves = compare()
    poster(report, eyes, curves)
    changelog(report)
    if report["status"]["rev03"] != "PASS":
        raise SystemExit("Review the failed Rev 0.3 checks in audit/rev03_comparison.json")
