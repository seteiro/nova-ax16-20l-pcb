#!/usr/bin/env python3
"""Audit the physical Rev 0.4 board using the Rev 0.1/0.2 numerical kernels.
Read-only on earlier revisions. Run apply_rev04_fixes.py --export first.
"""
from collections import Counter, defaultdict
import copy
import json
import math
import re
from contextlib import contextmanager
from xml.etree import ElementTree as ET
import numpy as np
from scipy.spatial import cKDTree
import shapely as sh
from matplotlib import pyplot as plt
from matplotlib.patches import FancyBboxPatch
from matplotlib.colors import LinearSegmentedColormap

import dfm_copper_balance as dfm
from dfm_copper_balance import children, child, prop, xy, CORE
import pi_ir_drop_fem as fem
import si_channel_audit as si
import eval_rev02_compare as prev
from eval_rev02_compare import Geometry, digest, FIG, AUDIT, A0, GND
import eval_rev03_compare as r3
from apply_rev04_fixes import SCH, PCB, PREV, PREV_SHA, ROOT, MFG

OUT = AUDIT / "rev04_comparison.json"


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
        assert len(self.high_tracks) == 6780 and all(len(v.contacts) == 2 for v in self.high_vias)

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
        ddr_drop_85C_mV=results["In9.Cu"]["cases"]["70um_85C"]["worst_load_drop_mV"],
        method="Two identical sheets and ideal plated posts. Independent 30 A P1 FEM solves with equal terminal potentials verified node by node. Same solver and mesh steps as Rev 0.2. Positive planes only. No ground, VRM, package, contact or barrel drop.",
    )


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
    assert spec["GeneralSpecs"]["ProjectId"]["Revision"] == "REV 0.4"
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
        schematic_parity_checked=True,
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


# Same launch, PRBS15, receiver noise, sampling jitter, seed and DFE as A0.
# Also retain every lane at the original equalization for comparison.
PRESET = dict(ffe=[0.0, 1.0, 0.0], ctle_zero_ghz=9.0)
OPTICAL_PRESET = dict(ffe=[0.0, 1.0, 0.0], ctle_zero_ghz=1.2, ctle_poles_ghz=[1.62, 35.0])
ORIGINAL = copy.deepcopy(si.EYE)


def mate_pitch(s, n, k):
    if n == lane(n):
        return 1.5  # isolated single-ended proxy
    lengths = Counter()
    for a in s.tracks[n]:
        if a.layer != k:
            continue
        for other in s.tracks[n[:-1] + ("N" if n.endswith("_P") else "P")]:
            if other.layer != k:
                continue
            op = si.overlap(a, other)
            if op:
                lengths[round(op[1], 4)] += op[0].length
    return lengths.most_common(1)[0][0] if lengths else 0.424


def events(s, leg):
    """Follow connector-to-ASIC or memory-to-ASIC segment order, including entry posts.
    Fly-by CA and CK proceed from the controller to the last memory. Intermediate
    memory barrel taps are open shunts. No receiver capacitance is invented.
    """
    for i, n in enumerate(leg["nets"]):
        if i:
            yield ("ac",)
        tracks = s.tracks[n]
        assert all(a.b == b.a for a, b in zip(tracks, tracks[1:]))
        vias = {v.xy: v for v in s.vias[n]}
        if tracks[0].a in vias:
            yield ("via", vias.pop(tracks[0].a), True)
        pitches = {k: mate_pitch(s, n, k) for k in {t.layer for t in tracks}}
        current = None
        length = 0
        for j, t in enumerate(tracks):
            pitch = pitches[t.layer]
            if n.startswith("QSFP") and t.layer.startswith("In"):
                # 0.424 mm main trunk. The final parallel run is staggered
                # symmetrically about the original U1 fan-in center.
                center = 31.8 if n.startswith("QSFP1") else 34.2
                pitch = 0.424
                if t.a[0] >= 72.9 and t.a[1] == t.b[1] and t.mm > 2:
                    pitch = round(2 * abs(t.a[1] - center), 6)
                    assert any(
                        abs(q.a[1] + t.a[1] - 2 * center) < 1e-8 and q.a[0] == t.a[0] and q.b[0] == t.b[0]
                        for q in s.tracks[n[:-1] + ("N" if n.endswith("_P") else "P")]
                    )
            key = t.layer, t.w, pitch
            if current and current != key:
                yield ("line", *current, length)
                length = 0
            current = key
            length += t.mm
            if t.b in vias:
                yield ("line", *current, length)
                current = None
                length = 0
                via = vias.pop(t.b)
                if j + 1 < len(tracks) and tracks[j + 1].layer == t.layer:
                    yield ("tap", via)
                else:
                    yield ("via", via, t.layer in ("F.Cu", "B.Cu"))
        if current:
            yield ("line", *current, length)
        assert not vias, n


def channel(s, leg, params, ref, single=False):
    parts = []
    f = si.F
    abcd = (1.0, 0.0, 0.0, 1.0)
    for event in events(s, leg):
        kind = event[0]
        if kind == "line":
            k, w, p, d = event[1:]
            block, z = si.line_model(s, k, p, d, dict(params, width_mm=w), 1, f)
            parts.append(
                dict(
                    layer=k,
                    width_mm=w,
                    pitch_mm=None if single else p,
                    length_mm=d,
                    z_ohm=z / (2 if single else 1),
                )
            )
        elif kind == "ac":
            # A 100 nF DC block has no steady-state transmission. Its
            # charging time exceeds the 40 ns IFFT period. Approximate the
            # unresolved positive half bin [0,12.5 MHz] at its midpoint.
            fv = f.copy()
            fv[0] = f[1] / 4
            jw = 2j * np.pi * fv
            block = (1.0, 0.05 + 2e-10 * jw + 1 / (100e-9 * jw), 0.0, 1.0)
        else:
            via = event[1]
            if kind == "via":
                block = si.via_model(s, via, params, f, event[2])
            else:
                eps = np.sqrt(si.djordjevic(f, params))
                z = 60 * np.log(params["antipad_mm"] / via.drill) / eps
                beta = 2j * np.pi * f * eps * 1e-12 / si.C
                block = (1.0, 0.0, np.tanh(beta * (s.z["B.Cu"] - s.z["F.Cu"])) / z, 1.0)
        abcd = si.cascade(abcd, block)
    refl, thru, back = si.scattering(abcd, ref if single else ref / 2)
    data = np.empty((len(f), 2, 2), complex)
    data[:, 0, 0], data[:, 1, 1] = refl, back
    data[:, 1, 0] = data[:, 0, 1] = thru
    assert np.isfinite(data).all()
    return data, parts


def differential(s, pair, params, ref):
    # Both solved legs use the odd mode of the corresponding section.
    # Combine their complex responses, retaining phase from each leg.
    p, left = channel(s, pair["p"], params, ref)
    n, right = channel(s, pair["n"], params, ref)
    return 0.5 * (p + n), left, right


def waveform_metrics(data, ref, flight, nyq):
    t, z = si.tdr(data)
    z = z * (ref / (2 * si.ZREF))
    il = -si.db(data[:, 1, 0])

    def values(lo, hi):
        v = z[(t >= lo) & (t <= hi)] if lo == 0 else z[(t > lo) & (t < hi)]
        return dict(min_ohm=v.min(), median_ohm=np.median(v), max_ohm=v.max())

    def loss(ghz):
        return np.interp(ghz * 1e9, si.F, il)

    visible = (si.F >= 0.1e9) & (si.F <= nyq * 1e9)
    j = int(np.argmax(np.where(visible, il, -np.inf)))
    full = int(np.argmax(np.where((si.F >= 0.1e9) & (si.F <= 16e9), il, -np.inf)))
    return dict(
        tdr_median_ohm=values(200, 700)["median_ohm"],
        tdr_200_700ps=values(200, 700),
        tdr_route=values(0.4 * flight, 1.6 * flight),
        tdr_0_1100ps=values(0, 1100),
        il_16ghz_db=loss(16),
        il_nyquist_db=loss(nyq),
        nyquist_ghz=nyq,
        max_band_loss_db=il[j],
        max_band_loss_ghz=si.F[j] * 1e-9,
        peak_loss_to_16ghz_db=il[full],
        peak_loss_freq_ghz=si.F[full] * 1e-9,
        sdd11_at_nyquist_db=np.interp(nyq * 1e9, si.F, si.db(data[:, 0, 0])),
        sample_ghz=[0.1, 1, 3.2, 5, 8, 10, 12.890625, 16, 20, 24, 32],
        loss_db=[loss(v) for v in (0.1, 1, 3.2, 5, 8, 10, 12.890625, 16, 20, 24, 32)],
    )


def equalized(data, preset):
    old = si.EYE
    try:
        si.EYE = dict(ORIGINAL, **preset)
        return si.eye(data, True)[0]
    finally:
        si.EYE = old


def material(b, s):
    (pad,) = {v.pad for v in s.high_vias}
    dia = {k: pad + 2 * b.zones[k][0][2] for k in s.refs}
    return dict(
        dk=s.dk,
        df=s.df,
        ref_ghz=13.0,
        rq_um=0.4,
        antipad_by_plane_mm=dia,
        antipad_mm=float(np.exp(np.mean(np.log(list(dia.values()))))),
        backdrill_residual_mm=None,
        source=si.M6_SOURCE,
    )


def memory_leg(s, n):
    leg = s.leg(n)
    if len(s.vias[n]) != 5:
        return leg
    via = {v.xy: s.span(v) for v in s.vias[n]}
    start = via[s.tracks[n][0].a]
    delay = length = 0.0
    taps = []
    for t in s.tracks[n]:
        delay += math.sqrt(s.material(t.layer, t.w)) * t.mm / si.C
        length += t.mm
        if t.b in via:
            barrel = start + via[t.b]
            taps.append(
                dict(
                    x=t.b[0],
                    y=t.b[1],
                    path_mm=length + barrel,
                    flight_ps=delay + barrel * math.sqrt(s.dk) / si.C,
                )
            )
    assert len(taps) == 4
    leg.update(path_mm=taps[-1]["path_mm"], flight_ps=taps[-1]["flight_ps"], taps=taps)
    return leg


def channels(b, s, eye=True):
    timing = s.timing()
    serial = {}
    ddr = {}
    params = material(b, s)
    for p in timing["pcie"] + timing["qsfp28"]:
        name = p["name"]
        ref, nyq = (85, 16.0) if name.startswith("PCIE") else (100, 12.890625)
        data, parts, other = differential(s, p, params, ref)
        row = dict(
            name=name,
            reference_ohm=ref,
            skew_ps=p["skew_ps"],
            flight_ps=p["flight_ps"],
            length_mm=p["mean_mm"],
            sections=parts,
            n_sections=other,
            **waveform_metrics(data, ref, p["flight_ps"], nyq),
        )
        if eye:
            row["equalized_eye"] = equalized(data, PRESET if ref == 85 else OPTICAL_PRESET)
            row["legacy_eye"] = equalized(data, {})
            if name == "PCIE_RX14":
                row["raw_eye"] = si.eye(data, False)[0]
        serial[name] = row
        print(
            name,
            round(row["tdr_median_ohm"], 2),
            round(row["tdr_route"]["median_ohm"], 2),
            round(row["il_16ghz_db"], 2),
            round(row.get("equalized_eye", {}).get("height_mv", 0), 2),
            row.get("equalized_eye", {}).get("width_ui", 0),
            flush=True,
        )
    assert len(serial) == 49
    for n in sorted(s.hs):
        if not n.startswith("DDR5_") or re.fullmatch(r"DDR5_(DQS\d|CK)_N", n):
            continue
        single = not n.endswith("_P")
        p = memory_leg(s, n)
        name = n if single else n[:-2]
        ref = 40 if single else 80
        if single:
            data, parts = channel(s, p, params, ref, True)
        else:
            data, parts, other = differential(s, s.pair(name), params, ref)
        row = dict(
            name=name,
            reference_ohm=ref,
            flight_ps=p["flight_ps"],
            length_mm=p["path_mm"],
            sections=parts,
            **waveform_metrics(data, ref, p["flight_ps"], 3.2),
        )
        if not single:
            row.update(skew_ps=s.pair(name)["skew_ps"], n_sections=other)
        if re.fullmatch(r"DDR5_DQ\d+", n):
            i = int(n[7:])
            row.update(byte=i // 8, skew_to_dqs_ps=timing["ddr5"]["dq"][i]["dq_minus_dqs_ps"])
        if p.get("taps"):
            row["taps"] = p["taps"]
        ddr[name] = row
    assert len(ddr) == 55, len(ddr)
    return serial, ddr, timing


def lane(n):
    return (
        re.sub(r"(_AC)?_[PN]$", "", n)
        if (n.startswith(("PCIE", "QSFP", "REF", "DDR5_DQS", "DDR5_CK")))
        else n
    )


def launch_delays(s):
    """Trace start times in native segment order. Fly-by tap barrels are shunts."""
    before, after = {}, {}
    for n in sorted(s.hs):
        if "_AC_" in n:
            continue
        duration = 0.0
        parts = []
        for name in s.leg(n)["nets"]:
            tr = s.tracks[name]
            via = {v.xy: s.span(v) * math.sqrt(s.dk) / si.C for v in s.vias[name]}
            duration += via.get(tr[0].a, 0)
            for j, t in enumerate(tr):
                before[id(t)] = duration
                duration += t.mm * math.sqrt(s.material(t.layer, t.w)) / si.C
                parts.append((t, duration))
                if j + 1 == len(tr) or tr[j + 1].layer != t.layer:
                    duration += via.get(t.b, 0)
        for t, end in parts:
            after[id(t)] = duration - end
    assert len(before) == len(s.high_tracks)
    return before, after


def parallel(a, b):
    """Full parallel projection with a 2.5 mm transverse search radius."""
    ux, uy = (a.b[0] - a.a[0]) / a.mm, (a.b[1] - a.a[1]) / a.mm
    if abs(uy * (b.b[0] - b.a[0]) - ux * (b.b[1] - b.a[1])) > 1e-6 * b.mm:
        return
    side = ux * (b.a[1] - a.a[1]) - uy * (b.a[0] - a.a[0])
    if abs(side) > 2.5:
        return
    p, q = sorted((x - a.a[0]) * ux + (y - a.a[1]) * uy for x, y in (b.a, b.b))
    lo, hi = max(0.0, p), min(a.mm, q)
    if hi - lo > 1e-5:
        return sh.LineString(
            [(a.a[0] + d * ux - side * uy / 2, a.a[1] + d * uy + side * ux / 2) for d in (lo, hi)]
        ), abs(side)


def coupling(s):
    """First-order, mixed-mode, coherent, 2-D parallel-run screen.
    A single aggressor is active at a time. Track order sets port 1.
    Include all HS nets in the spatial index, including auxiliary clocks.
    """
    before, after = launch_delays(s)
    f = np.arange(1, 161, dtype=float) * 0.1
    jw = 2j * np.pi * f * 1e9
    traces = s.high_tracks
    tree = sh.STRtree([t.line for t in traces])
    pairs = {}
    projected = defaultdict(list)
    windows = Counter()

    def terminal(t, m):
        scale = math.sqrt(s.material(t.layer, t.w)) / si.C
        d = t.line.project(m.centroid) - m.length / 2
        return (before[id(t)] + scale * d) * 1e-12, (after[id(t)] + scale * (t.mm - d - m.length)) * 1e-12

    def port(t):
        if t.net == lane(t.net):
            return 40.0, 1.0
        z = 42.5 if t.net.startswith("PCIE") else 40.0 if t.net.startswith("DDR5") else 50.0
        return z, (1.0 if t.net.endswith("_P") else -1.0) / math.sqrt(2)

    for i, a in enumerate(traces):
        na = lane(a.net)
        for j in sorted(tree.query(a.line, predicate="dwithin", distance=2.50001)):
            if j <= i:
                continue
            b = traces[j]
            nb = lane(b.net)
            if na == nb:
                continue
            projection = parallel(a, b)
            if projection is None:
                continue
            m, pitch = projection
            top, bot = sorted([a.layer, b.layer], key=s.stack.index)
            if s.stack.index(bot) - s.stack.index(top) > 1:
                windows["screened_by_planes"] += 1
                continue
            broad = bool(top != bot)
            tag = "broadside" if broad else "coplanar"
            windows[tag] += 1
            if broad and pitch < 0.24:
                rec = dict(
                    layers=[top, bot],
                    nets=[a.net, b.net],
                    pitch_mm=pitch,
                    parallel_mm=m.length,
                    xy_mm=list(m.coords),
                )
                projected["all"].append(rec)
                for family in ("QSFP", "DDR5", "PCIE"):
                    if na.startswith(family) or nb.startswith(family):
                        projected[family].append(rec)
            # Quantization is confined to the transverse field solve.
            step = 0.01 if pitch < 0.4 else 0.025 if pitch < 1 else 0.05
            p = round(round(pitch / step) * step, 6)
            w = round((a.w + b.w) / 2, 6)
            vals = si.modes(s, top, bot, p, w, s.dk)
            za, sa = port(a)
            zb, sb = port(b)
            r = math.sqrt(za * zb)
            even, odd = [
                si.scattering(si.through(jw * math.sqrt(l * c) * m.length * 1e-3, math.sqrt(l / c)), r)
                for l, _, c in vals
            ]
            near, far = [sa * sb * (even[k] - odd[k]) / 2 for k in (0, 1)]
            if (a.b[0] - a.a[0]) * (b.b[0] - b.a[0]) + (a.b[1] - a.a[1]) * (b.b[1] - b.a[1]) < 0:
                near, far = far, near
            u, v = terminal(a, m)
            x, y = terminal(b, m)
            for aggressor, victim, start, finish in ((na, nb, u, y), (nb, na, x, v)):
                acc = pairs.setdefault(
                    (victim, aggressor), dict(near=0j, far=0j, length=0.0, bnear=0j, bfar=0j)
                )
                local = near * np.exp(-jw * (u + x)), far * np.exp(-jw * (start + finish))
                acc["near"] += local[0]
                acc["far"] += local[1]
                acc["length"] += m.length
                if broad:
                    acc["bnear"] += local[0]
                    acc["bfar"] += local[1]

    def stats(rows):
        return dict(
            count=len(rows),
            sum_mm=sum(t["parallel_mm"] for t in rows),
            longest=sorted(rows, key=lambda t: -t["parallel_mm"])[:8],
        )

    results = {}
    for name in sorted(set(map(lane, s.hs))):
        candidates = {k[1]: v for k, v in pairs.items() if k[0] == name}
        limit = 32 if name.startswith("DDR5") else len(f)
        result = dict(aggressor_count=len(candidates), band_GHz=[f[0], f[limit - 1]])
        for field, k in [
            ("next", "near"),
            ("fext", "far"),
            ("broadside_next", "bnear"),
            ("broadside_fext", "bfar"),
        ]:
            best = None
            for offender, value in candidates.items():
                y = abs(value[k])
                if np.isscalar(y) or not np.any(y):
                    continue
                j = int(np.argmax(y[:limit]))
                if not best or y[j] > best[0]:
                    best = (y[j], offender, j)
            if best:
                gain, offender, j = best
                result[field] = dict(
                    db=si.db(gain), aggressor=offender, ghz=f[j], parallel_mm=candidates[offender]["length"]
                )
            else:
                result[field] = None
        results[name] = result
    return dict(
        windows=windows,
        projected_lt_0p24mm={k: stats(projected[k]) for k in ("all", "QSFP", "DDR5", "PCIE")},
        channels=results,
        method="Single aggressor, coherent mixed-mode first-order sum by pair. Port 1 is the first routed end, including TX AC side. All parallel runs within 2.5 mm on the same or adjacent signal layer. 100 MHz bins to 16 GHz (DDR 3.2 GHz). 2-D even/odd FVM at mean width, 10 um pitch bins below 0.4 mm, 25 um below 1 mm, 50 um elsewhere. Perfect plane screening, no via or aperture coupling, nonlinear loads, crossing fields, multiple scattering or simultaneous aggressors. Null means no contributing parallel run.",
    )


REVS = r3.REVS + ["rev04"]
POSTER = FIG / "rev01_to_rev04_evolution.png"
DOC = ROOT / "docs/REV04_CHANGELOG.md"


def schematic_audit(b):
    erc = json.loads((MFG / "erc.json").read_text())
    parity = json.loads((MFG / "drc_parity.json").read_text())
    assert erc["source"] == SCH.name and parity["source"] == PCB.name
    assert set(erc["included_severities"]) == {"error", "warning", "exclusion"}
    assert len(erc["sheets"]) == 8
    issues = Counter(v["severity"] for page in erc["sheets"] for v in page["violations"])
    xml = ET.parse(MFG / "schematic_netlist.xml")
    components = xml.findall("components/comp")
    comp = {p.get("ref"): p.findtext("value") for p in components}
    assert len(comp) == len(components) and comp == {ref: p.value for ref, p in b.parts.items()}
    fps = {p.get("ref"): p.findtext("footprint") for p in components}
    board = PCB.read_text()
    lands = {
        ref: name
        for name, ref in re.findall(
            r'\(footprint "([^"]+)"[^\n]*\n\s*\(property "Reference" "([^"]+)"', board
        )
    }
    assert lands == fps
    for key in set(fps.values()):
        assert (
            key.startswith("NOVA04:")
            and (SCH.parent / "schematics/NOVA04.pretty" / (key.split(":")[1] + ".kicad_mod")).is_file()
        )
    pins = {(r, p.number): p.net for r, m in b.parts.items() for p in m.pads if p.number}
    nodes = xml.findall("nets/net")
    netlist = {(i.get("ref"), i.get("pin")): n.get("name") for n in nodes for i in n.findall("node")}
    assert len(pins) == sum(bool(p.number) for p in b.pads) == len(xml.findall("nets/net/node"))
    assert netlist == pins
    nc = [n for n in nodes if n.get("name").startswith("unconnected-(")]
    assert len(nc) == 16 and all(
        len(n.findall("node")) == 1 and n.find("node").get("pintype").endswith("+no_connect") for n in nc
    )
    assert pins["R24", "1"] == "DDR5_ALERT_N" and pins["R24", "2"] == dfm.DDR
    return dict(
        source=str(SCH.relative_to(ROOT)),
        sha256=digest(SCH),
        sheets=[p["path"] for p in erc["sheets"]],
        references=len(comp),
        footprints=len(set(fps.values())),
        numbered_pads=len(pins),
        signal_and_power_nets=len(nodes) - len(nc),
        isolated_nc_pads=len(nc),
        pad_net_differences=len(netlist.items() ^ pins.items()),
        erc=dict(
            errors=issues["error"],
            warnings=issues["warning"],
            exclusions=issues["exclusion"],
            default_ignored=[k["key"] for k in erc["ignored_checks"]],
        ),
        parity_issues=sum(len(parity[k]) for k in ("schematic_parity", "violations", "unconnected_items")),
        libraries={
            str(p.relative_to(ROOT)): digest(p)
            for p in sorted(SCH.parent.glob("schematics/**/*"))
            if p.suffix in (".kicad_sym", ".kicad_mod", ".kicad_sch")
            and (p.name.startswith(("NOVA04", "rev04_")) or p.parent.name == "NOVA04.pretty")
        },
        assumptions="Board-derived conceptual pinout and electrical types. Power flags at common MOSFET drains and core inductor outputs. Supplied PCIe and auxiliary pins drive rails. No vendor verification.",
    )


def extreme(rows, field, high=True):
    r = (max if high else min)(rows, key=lambda r: r[field])
    return dict(lane=r["name"], value=r[field])


def spread(values):
    return dict(min=min(values), median=float(np.median(values)), max=max(values))


def worst_xt(rows, k):
    eligible = [(n, x[k]) for n, x in rows.items() if x[k] is not None]
    if not eligible:
        return None
    n, val = max(eligible, key=lambda u: u[1]["db"])
    return dict(victim=n, **val)


def xt_limits(rows):
    return {k: worst_xt(rows, k) for k in ("next", "fext", "broadside_next", "broadside_fext")}


def corners(items):
    rows = list(items.values())
    ans = dict(
        count=len(rows),
        tdr_medians_ohm=spread([r["tdr_median_ohm"] for r in rows]),
        tdr_route_medians_ohm=spread([r["tdr_route"]["median_ohm"] for r in rows]),
        min_tdr=extreme(rows, "tdr_median_ohm", False),
        max_tdr=extreme(rows, "tdr_median_ohm"),
        worst_il_16ghz_db=extreme(rows, "il_16ghz_db"),
        worst_il_nyquist_db=extreme(rows, "il_nyquist_db"),
        max_band_loss_db=extreme(rows, "max_band_loss_db"),
        peak_loss_to_16ghz_db=extreme(rows, "peak_loss_to_16ghz_db"),
        crosstalk=xt_limits({r["name"]: r["crosstalk"] for r in rows}),
    )
    for key in ("tdr_0_1100ps", "tdr_200_700ps", "tdr_route"):
        ans[key] = {
            tag: extreme([dict(name=r["name"], **r[key]) for r in rows], tag, tag == "max_ohm")
            for tag in ("min_ohm", "max_ohm")
        }
    for key in ("skew_ps", "skew_to_dqs_ps"):
        valid = [dict(name=r["name"], abs_ps=abs(r[key])) for r in rows if key in r]
        if valid:
            ans["max_abs_" + key] = extreme(valid, "abs_ps")
    if "equalized_eye" in rows[0]:
        for kind in ("equalized_eye", "legacy_eye"):
            eyes = [dict(name=r["name"], **r[kind]) for r in rows]
            ans[kind] = dict(
                min_height_mv=extreme(eyes, "height_mv", False),
                min_width_ui=extreme(eyes, "width_ui", False),
                below_spec=[r["name"] for r in eyes if r["height_mv"] <= 500 or r["width_ui"] <= 0.85],
            )
    return ans


def sweep(b, s, s3):
    serial, ddr, timing = channels(b, s)
    c = coupling(s)
    prev_c = coupling(s3)
    for n, r in {**serial, **ddr}.items():
        x = c["channels"][n]
        assert x["next"] and x["fext"]
        r["crosstalk"] = x
        if n in serial:
            window = 3 if n.startswith("PCIE") else 5
            r["checks"] = {
                "tdr_200_700ps": result(abs(r["tdr_median_ohm"] - r["reference_ohm"]) <= window),
                "tdr_route": result(abs(r["tdr_route"]["median_ohm"] - r["reference_ohm"]) <= window),
                "il_16ghz": result(r["il_16ghz_db"] < 5),
                "eye_32GTs": result(
                    r["equalized_eye"]["height_mv"] > 500 and r["equalized_eye"]["width_ui"] > 0.85
                ),
            }
    groups = dict(
        all49=serial,
        pcie={k: r for k, r in serial.items() if k.startswith("PCIE")},
        qsfp28={k: r for k, r in serial.items() if k.startswith("QSFP")},
        ddr5=ddr,
    )
    bounds = {k: corners(v) for k, v in groups.items()}
    for key, diff in [("ddr_differential", True), ("ddr_single", False)]:
        bounds[key] = corners({n: r for n, r in ddr.items() if ("skew_ps" in r) == diff})
    bytes_ = {}
    for i in range(4):
        members = [f"DDR5_DQ{n}" for n in range(i * 8, i * 8 + 8)] + [f"DDR5_DQS{i}"]
        bytes_[str(i)] = dict(
            members=members,
            dq=corners({k: ddr[k] for k in members[:-1]}),
            dqs=ddr[members[-1]],
            crosstalk=xt_limits({k: ddr[k]["crosstalk"] for k in members}),
        )
    for label, scope in groups.items():
        bounds[label]["rev03_crosstalk"] = xt_limits({k: prev_c["channels"][k] for k in scope})
    for rev in (prev_c, c):
        rev["auxiliary_clocks"] = {k: v for k, v in rev.pop("channels").items() if k.startswith("REF")}
    return dict(
        serial=serial,
        ddr5=ddr,
        byte_groups=bytes_,
        worst_case=bounds,
        timing=timing,
        coupling={"rev03": prev_c, "rev04": c},
        material=material(b, s),
        eq_settings=dict(
            legacy=ORIGINAL, pcie=dict(ORIGINAL, **PRESET), qsfp_stress=dict(ORIGINAL, **OPTICAL_PRESET)
        ),
        method="Complex average of both odd-mode legs. Dispersion and roughness kernels from A0. 0–96 GHz at 25 MHz. 15 ps TDR, median over 200–700 ps plus 20–80% of each round trip, extrema retained. 100 nF PCIe TX DC block midpoint quadrature at 6.25 MHz for unresolved DC bin. Report 16 GHz for comparison, 12.890625 GHz optical Nyquist, DDR5 3.2 GHz. All 49 tested at 32 GT/s, including stress-only REFCLK and optics. DDR fly-by endpoint with open intermediate barrel shunts. Single-ended DQ/CA proxy at 1.5 mm pitch, 40 ohm ports. No simultaneous crosstalk in through or eye calculation.",
    )


def result(ok):
    return "PASS" if ok else "FAIL"


def compare():
    old = json.loads(r3.OUT.read_text())
    files = [A0, r3.PREV, PREV, PCB]
    for rev, path in zip(REVS, files):
        if rev != "rev04":
            assert old[rev]["board_sha256"] == digest(path)
    assert digest(PREV) == PREV_SHA and digest(A0) == dfm.DIGEST
    pro = PCB.with_suffix(".kicad_pro")
    settings = json.loads(pro.read_text())["board"]["design_settings"]
    assert not settings["drc_exclusions"] and "rule_severities" not in settings
    assert not PCB.with_suffix(".kicad_dru").exists()
    b, s = load_board()
    sch = schematic_audit(b)
    cam = cam_audit(b)
    cam["schematic_parity_checked"] = sch["parity_issues"] == 0
    graph = prev.connectivity(b)
    (graph["output_plane"],) = [
        k for k, zz in b.zones.items() if k.startswith("In") and any(z[0] == "+12V" for z in zz)
    ]
    ret = prev.return_metrics(s, b, json.loads((AUDIT / "si_metrics.json").read_text()))
    moved = [
        v.pos
        for v in b.vias
        if v.net == GND and v.pos[1] in (26.55, 39.45) and 49 <= v.pos[0] <= 70 and v.size[0] == 0.5
    ]
    ret["relocated_fence_mm"] = moved
    assert len(moved) == 13 and all(
        b.zones[k][0][1].covers(sh.Point(p).buffer(0.20)) for k in s.gnd for p in moved
    )
    assert len(ret["all_vias"]) == 332
    balance = dfm.audit(b)
    v = b.bga_vias
    pairs = cKDTree([a.pos for a in v]).query_pairs(1.1)
    balance["u1"]["min_via_land_gap_mm"] = min(
        math.dist(v[i].pos, v[j].pos) - (v[i].size[0] + v[j].size[0]) / 2 for i, j in pairs
    )
    balance["tracks_by_layer"] = r3.spacing(b)
    info = {r: r3.widths(p) for r, p in zip(REVS, files)}
    assert s.counts["segments"] == info["rev04"]["count"]
    b3, s3 = r3.load_board()
    scan = sweep(b, s, s3)
    rx = scan["serial"]["PCIE_RX14"]
    bounds = scan["worst_case"]
    dc = dc_solve(b)
    ac, z = r3.ac_solve(b, s)
    stack = dict(
        layers=b.layers,
        thickness_mm=b.thickness,
        cu_mm=b.cu,
        dielectrics_mm=list(s.gaps.values()),
        planes=s.refs,
        dk=s.dk,
        df=s.df,
        material="Megtron 6 R-5775(N)",
        thickness_8pct_mm=[b.thickness * 0.92, b.thickness * 1.08],
        vddq_fill_area_mm2={
            key: sum(poly.area for name, poly, _ in board.zones["In9.Cu"] if name == dfm.DDR)
            for key, board in (("rev03", b3), ("rev04", b))
        },
        hs_widths_mm=Counter(str(t.w) for t in s.high_tracks),
        line_sections_mm={k: s.sections(k) for k in s.ref},
    )
    summary = old["summary"]
    latest = dict(
        tdr_median_ohm=rx["tdr_median_ohm"],
        tdr_min_ohm=rx["tdr_0_1100ps"]["min_ohm"],
        tdr_max_ohm=rx["tdr_0_1100ps"]["max_ohm"],
        il_16ghz_db=rx["il_16ghz_db"],
        sdd11_16ghz_db=rx["sdd11_at_nyquist_db"],
        worst_lane_il_db=bounds["all49"]["worst_il_16ghz_db"]["value"],
        missing_return_vias=ret["beyond_limit"],
        max_return_mm=ret["worst_via"]["distance_mm"],
        core_drop_85C_mV=dc["core_drop_85C_mV"],
        ddr_drop_85C_mV=dc["ddr_drop_85C_mV"],
        pdn_peak_10k_30M_mohm=ac["peak_10k_30M_mohm"],
        max_mirror_delta_pp=balance["max_symmetric_delta_pp"],
        aspect_ratio=balance["aspect_ratio_at_min_drill"],
        drill_hits=sum(cam["excellon"].values()),
        via_count=len(b.vias),
        min_track_width_mm=info["rev04"]["min_track_width_mm"],
        sub_3mil=info["rev04"]["sub_3mil"],
        shared_input_copper=graph["shared_input_copper"],
    )
    for key in ("raw_eye", "equalized_eye"):
        # Preserve the archived RX14 EQ preset in the four-generation summary.
        eye = rx["legacy_eye" if key == "equalized_eye" else key]
        for metric in ("height_mv", "width_ui"):
            latest[key + "_" + metric] = eye[metric]
        latest[key + "_worst_pattern_mv"] = eye["worst_pattern"]["height_mv"]
    for case in ("raw", "refilled"):
        latest["drc_" + case + "_total"] = sum(
            cam["drc"][case][k] for k in ("errors", "warnings", "unconnected", "exclusions")
        )
    assert set(latest) == set(summary)
    for key, val in latest.items():
        summary[key]["rev04"] = val
    summary["nominal_mm"] = {
        r: float(re.search(r"\(general \(thickness ([\d.]+)", p.read_text())[1]) for r, p in zip(REVS, files)
    }
    summary["plus8pct_mm"] = {r: d * 1.08 for r, d in summary["nominal_mm"].items()}
    gates = {
        **r3.GATES,
        "core_drop_85C_mV": ("<= 20 mV @ 60 A", lambda x: x <= 20),
        "ddr_drop_85C_mV": ("<= 10 mV @ 8 A", lambda x: x <= 10),
        "nominal_mm": ("<= 1.57 mm", lambda x: x <= 1.57),
        "plus8pct_mm": ("<= 1.696 mm", lambda x: x <= 1.696),
    }
    checks = {
        key: dict(requirement=rule, **{r: result(fn(summary[key][r])) for r in REVS})
        for key, (rule, fn) in gates.items()
    }
    addition = {}

    def gate(key, rule, ok):
        addition[key] = dict(requirement=rule, rev04=result(ok))

    gate(
        "stackup",
        "20 mirror-symmetric copper layers, >=1.44 mm at -8%",
        len(b.cu) == 20 and b.thickness * 0.92 >= 1.44,
    )
    gate(
        "clearance_rules",
        "No DRU or project overrides, >= 3 mil width floor",
        settings["rules"]["min_track_width"] >= 0.0762,
    )
    gate(
        "full_sweep",
        "33 PCIe, 16 QSFP, 55 DDR, 4 bytes",
        [bounds[k]["count"] for k in ("pcie", "qsfp28", "ddr5")] == [33, 16, 55]
        and len(scan["byte_groups"]) == 4,
    )
    for key, lo, hi in (("pcie", 82, 88), ("qsfp28", 95, 105)):
        c = bounds[key]
        gate(
            key + "_tdr",
            f"All lane medians {lo}–{hi} ohm in both apertures",
            all(lo <= c[k]["min"] <= c[k]["max"] <= hi for k in ("tdr_medians_ohm", "tdr_route_medians_ohm")),
        )
        gate(
            key + "_eye",
            "32 GT/s EQ >500 mV and >0.85 UI for every lane",
            not c["equalized_eye"]["below_spec"],
        )
    gate(
        "broadside_reduction",
        "QSFP worst NEXT and FEXT lower than Rev 0.3",
        all(
            bounds["qsfp28"]["crosstalk"][k]["db"] < bounds["qsfp28"]["rev03_crosstalk"][k]["db"]
            for k in ("broadside_next", "broadside_fext")
        ),
    )
    gate(
        "ddr_broadside_reduction",
        "DDR worst adjacent-layer NEXT and FEXT lower than Rev 0.3",
        all(
            bounds["ddr5"]["crosstalk"][k]["db"] < bounds["ddr5"]["rev03_crosstalk"][k]["db"]
            for k in ("broadside_next", "broadside_fext")
        ),
    )
    gate(
        "erc",
        "8 sheets with no reported issues",
        not sum(sch["erc"][k] for k in ("errors", "warnings", "exclusions")),
    )
    gate(
        "schematic_parity",
        "No PCB parity issues or netlist discrepancies",
        not sch["parity_issues"] and not sch["pad_net_differences"],
    )
    for name in ("by_site_x", "sensitivity_minus20pct_C_plus20pct_L"):
        gate("pdn_" + name, "<= 2.55 mOhm", ac[name]["peak_10k_30M_mohm"] <= 2.55)
    checks.update(addition)
    status = {r: result(all(row[r] == "PASS" for row in checks.values() if r in row)) for r in REVS}
    new = dict(
        board=str(PCB.relative_to(ROOT)),
        board_sha256=digest(PCB),
        project_sha256=digest(pro),
        rules=settings,
        counts=s.counts,
        stackup=stack,
        schematic=sch,
        manufacturing=cam,
        oring=graph,
        return_path=ret,
        ir_drop=dc,
        ac_pdn=ac,
        dfm=balance,
        signal_integrity=scan,
    )
    curves = old["ac_sweep_10k_100M"]
    np.testing.assert_allclose(curves["frequency_Hz"], r3.VIEW)
    curves["impedance_mohm"]["rev04"] = z.tolist()
    report = dict(
        basis="Frozen summaries for earlier revisions. RX14 summary uses archived EQ settings. Full Rev 0.4 model sweep includes both original and bus-specific EQ. Earlier boards judged against current common gates only. No absolute crosstalk or DDR skew limit was supplied.",
        production_ready=False,
        previous_audits={**old["previous_audits"], r3.OUT.name: digest(r3.OUT)},
        summary=summary,
        checks=checks,
        status=status,
        widths=info,
        rev01=old["rev01"],
        rev02=old["rev02"],
        rev03=old["rev03"],
        rev04=new,
        ac_sweep_10k_100M=curves,
        limitations="Nominal PCB simulations, not measured hardware. TDR gates apply to medians. Conductor pair screening omits plane apertures, vias and package crosstalk. Below -100 dB, treat values as numerically unresolved. The serial eye model omits simultaneous aggressors. DDR timing is reported separately. No manufacturing capability, tolerance corners, vendor pinouts, CEM compliance, BER or production approval inferred.",
    )
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(status, len(checks), "checks", flush=True)
    return report


def poster(report):
    """Render measured CAD data and numerical sweeps in a fixed 4K frame."""
    from matplotlib.patches import Rectangle
    from matplotlib.ticker import NullLocator

    W, H, DPI = 3840, 2160, 160
    bg, panel, stroke = "#07111e", "#0d1c2c", "#21394c"
    ink, soft, muted = "#eff8ff", "#b0c6d9", "#84a2ba"
    coral, gold, blue, mint = "#ff827b", "#ffc270", "#72aafa", "#58ebc4"
    colors = [coral, gold, blue, mint]
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor=bg)

    def axes(x, y, w, h):
        return fig.add_axes([x / W, 1 - (y + h) / H, w / W, h / H], facecolor="none")

    def txt(x, y, t, size=29, c=ink, align="left", bold=False, mono=False):
        fig.text(
            x / W,
            1 - y / H,
            t,
            va="center",
            ha=align,
            color=c,
            fontsize=size * 72 / DPI,
            weight="bold" if bold else "normal",
            family="DejaVu Sans Mono" if mono else "DejaVu Sans",
        )

    def rect(x, y, w, h, c, r=0, edge="none"):
        kw = dict(transform=fig.transFigure, facecolor=c, edgecolor=edge, linewidth=0.8, zorder=-4)
        p = (
            FancyBboxPatch(
                (x / W, 1 - (y + h) / H), w / W, h / H, boxstyle=f"round,pad=0,rounding_size={r/H}", **kw
            )
            if r
            else Rectangle((x / W, 1 - (y + h) / H), w / W, h / H, **kw)
        )
        fig.add_artist(p)

    def line(x, y, w, c=stroke):
        rect(x, y, w, 2, c)

    s = report["summary"]
    rev = report["rev04"]
    scan = rev["signal_integrity"]
    lanes = scan["serial"]
    corner = scan["worst_case"]
    total = corner["all49"]
    worst = total["equalized_eye"]
    bandpeak = total["peak_loss_to_16ghz_db"]
    peak_freq = lanes[bandpeak["lane"]]["peak_loss_freq_ghz"]
    opt = corner["qsfp28"]
    for i in range(4):
        rect(82 + 16 * i, 63, 10, 32, mint if i > 1 else blue)
    txt(170, 79, "NOVA    /    AX16        +        20-LAYER PCIe ACCELERATOR", 30, mint, bold=True)
    txt(82, 173, "Four revisions, 49 high-speed pairs", 79, ink, bold=True)
    txt(
        3750,
        82,
        f'REV  0.4    /    {sum(v["rev04"]=="PASS"for v in report["checks"].values())} OF {len(report["checks"])} MODEL & CAD CHECKS PASSED',
        30,
        mint,
        "right",
        True,
    )
    txt(3750, 160, "1.570 mm nominal    ·    1.6956 mm at +8%    ·    20° edge bevel", 34, ink, "right")
    txt(3750, 207, "Two clean DRC runs    /    8 sheets    /    ERC and PCB parity clean", 26, soft, "right")
    for x, w in [(78, 1274), (1380, 1120), (2528, 1234)]:
        rect(x, 267, w, 748, panel, 12, stroke)
    txt(120, 329, "01    Revision history", 41, ink, bold=True)
    xcol = [660, 853, 1046, 1239]
    for j, x in enumerate(xcol):
        txt(x, 411, f"0.{j+1}", 31, colors[j], "center", True, True)
    txt(120, 411, "BOARD METRIC", 24, muted, bold=True)
    rows = [
        ("Stack height   /   mm", "nominal_mm", 3, 1),
        ("Min trace   /   µm", "min_track_width_mm", 1, 1000),
        ("RX14 TDR   /   Ω", "tdr_median_ohm", 2, 1),
        ("RX14 loss   /   16 GHz, dB", "il_16ghz_db", 2, 1),
        ("Vias > 1.2 mm from GND", "missing_return_vias", 0, 1),
        ("Core drop   /   mV", "core_drop_85C_mV", 2, 1),
        ("VDDQ drop   /   mV", "ddr_drop_85C_mV", 2, 1),
        ("PDN peak   /   mΩ", "pdn_peak_10k_30M_mohm", 3, 1),
        ("Copper imbalance   /   pp", "max_mirror_delta_pp", 3, 1),
    ]
    for i, (name, key, precision, scale) in enumerate(rows):
        y = 473 + i * 59
        line(119, y - 30, 1190)
        txt(120, y, name, 28, soft)
        for j, revname in enumerate(REVS):
            val = s[key][revname] * scale
            txt(xcol[j], y, f"{val:.{precision}f}", 29, mint if j == 3 else ink, "center", j == 3, True)
    txt(1420, 329, "02    DC drop at 85 °C", 41, ink, bold=True)
    txt(1420, 394, "Positive planes   /   60 A core   ·   8 A memory", 26, soft)
    for j, (key, label, ceiling, goal) in enumerate(
        [("core_drop_85C_mV", "CORE", 150, 20), ("ddr_drop_85C_mV", "VDDQ", 24, 10)]
    ):
        x = 1425 + 535 * j
        width = 495
        txt(x, 465, label, 27, ink, bold=True)
        txt(x + width - 14, 465, f"≤ {goal} mV", 27, mint, "right", True)
        ax = axes(x, 507, width, 386)
        ax.set_xlim(-0.5, 3.5)
        ax.set_ylim(0, ceiling)
        ax.axhspan(0, goal, color=mint, alpha=0.085, zorder=0)
        ax.axhline(goal, color=mint, lw=1, ls=(0, (5, 4)), zorder=1, alpha=0.9)
        ax.axis("off")
        vals = [s[key][r] for r in REVS]
        ax.bar(range(4), vals, color=colors, width=0.58, alpha=0.95)
        for i, v in enumerate(vals):
            center = x + width * (i + 0.5) / 4
            label_y = 893 - v * 386 / ceiling - 23
            if abs(label_y - (893 - goal * 386 / ceiling)) < 24:
                label_y -= 30
            txt(center, label_y, f"{v:.2f}", 25, ink, "center", True, True)
            txt(center, 929, f"0.{i+1}", 26, colors[i], "center", True, True)
    txt(1420, 979, "Matched core planes   /   wider 70 µm VDDQ pour on In9", 24, muted)
    txt(2570, 329, "03    Core impedance", 41, ink, bold=True)
    txt(2570, 394, "10 kHz to 30 MHz gate    /    extended to 100 MHz", 26, soft)
    ax = axes(2654, 492, 1028, 376)
    curves = report["ac_sweep_10k_100M"]
    freq = np.asarray(curves["frequency_Hz"])
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(1e4, 1e8)
    ax.set_ylim(0.4, 35)
    ax.axvspan(3e7, 1e8, color="#607087", alpha=0.15)
    ax.axhline(2.55, xmax=np.log10(3e3) / 4, c="#e4f3f4", lw=1.1, ls=(0, (5, 5)))
    ax.axvline(3e7, c=muted, lw=0.9, ls=":")
    for j, r in enumerate(REVS):
        ax.plot(freq, curves["impedance_mohm"][r], c=colors[j], lw=2.55 if j == 3 else 1.8)
        txt(2610 + j * 173, 452, "━━  0." + str(j + 1), 26, colors[j], bold=True)
    ax.set_xticks([1e4, 1e5, 1e6, 1e7, 3e7, 1e8], ["10k", "100k", "1M", "10M", "30M", "100M"])
    ax.set_yticks([0.5, 1, 2.55, 5, 10, 20], ["0.5", "1", "2.55", "5", "10", "20"])
    ax.tick_params(labelsize=11.8, colors=soft, length=0, pad=6)
    ax.grid(color=stroke, alpha=0.8, lw=0.68)
    ax.xaxis.set_minor_locator(NullLocator())
    ax.yaxis.set_minor_locator(NullLocator())
    for sp in ax.spines.values():
        sp.set_visible(False)
    txt(3675, 451, "|Z|   /   mΩ", 25, soft, "right", True)
    txt(
        2570,
        973,
        f'Peak in band   {s["pdn_peak_10k_30M_mohm"]["rev04"]:.3f} mΩ     /     2.55 mΩ limit',
        29,
        mint,
        bold=True,
    )
    rect(78, 1040, 3684, 949, panel, 12, stroke)
    txt(120, 1103, "04    Every serial pair", 42, ink, bold=True)
    txt(
        3709,
        1105,
        f'Worst loss at 16 GHz    {total["worst_il_16ghz_db"]["value"]:.2f} dB        /        Smallest EQ eye    {worst["min_height_mv"]["value"]:.1f} mV   ·   {worst["min_width_ui"]["value"]:.3f} UI',
        31,
        ink,
        "right",
        True,
    )
    names = sorted(lanes)
    assert names[0] == "PCIE_REFCLK_100M"
    items = [lanes[n] for n in names]
    x, w = 406, 3304
    step = w / 49.0
    for first, last, title, shade in (
        (0, 33, "PCIe   /   REF + 16 RX + 16 TX      ·      85 ± 3 Ω", blue),
        (33, 49, "QSFP28   /   2 × 100G      ·      100 ± 5 Ω", mint),
    ):
        left = x + step * first
        width = step * (last - first)
        txt(left + width / 2, 1191, title, 29, shade, "center", True)
        line(left + 3, 1225, width - 6, shade)
    ax = axes(x, 1247, w, 169)
    ax.set_xlim(-0.5, 48.5)
    ax.set_ylim(-1.2, 1.2)
    ax.axis("off")
    ax.axhspan(-1, 1, color=mint, alpha=0.07)
    for v in [-1, 0, 1]:
        ax.axhline(v, color=mint if v else soft, alpha=0.6 if v else 0.33, lw=1.0, ls="--" if v else "-")
    for first, last, c in [(0, 33, blue), (33, 49, mint)]:
        err = [
            (r["tdr_median_ohm"] - r["reference_ohm"]) / (3 if first == 0 else 5) for r in items[first:last]
        ]
        ax.plot(range(first, last), err, color=c, lw=2.2, marker="o", ms=6.6, mec=panel, markeredgewidth=0.65)
    for i in (16.5, 32.5, 40.5):
        ax.axvline(i, c=muted, lw=1.1, alpha=0.6)
    txt(120, 1284, "TDR deviation", 28, ink, bold=True)
    txt(120, 1331, "Fraction of", 25, soft)
    txt(120, 1371, "tolerance", 25, soft)
    for lab, yy in [("+1", 1261), ("0", 1331), ("−1", 1402)]:
        txt(385, yy, lab, 24, soft, "right", False, True)
    txt(120, 1469, "PAIR", 24, muted, bold=True)
    heat = LinearSegmentedColormap.from_list(
        "signal", ["#103149", "#135168", "#3e5966", "#815740", "#a04d41"]
    )
    labels = [
        "TDR   /   Ω",
        "16 GHz   /   dB",
        "EQ   /   mV",
        "EQ   /   UI",
        "NEXT   /   dB",
        "FEXT   /   dB",
    ]
    for j, t in enumerate(labels):
        txt(120, 1538 + j * 67, t, 29, soft, bold=True)
    for i, r in enumerate(items):
        n = names[i]
        key = (
            "REF"
            if i == 0
            else n[5:].replace("X", "") if i < 33 else ("A" if n[4] == "1" else "B") + n[-3:].replace("X", "")
        )
        mid = x + step * (i + 0.5)
        txt(mid, 1469, key, 23, blue if i < 33 else mint, "center", True, True)
        z = r["tdr_median_ohm"]
        loss = r["il_16ghz_db"]
        h, u = [r["equalized_eye"][k] for k in ("height_mv", "width_ui")]
        near, far = [r["crosstalk"][k]["db"] for k in ("next", "fext")]

        def iso(v):
            return "<−99" if v < -99 else f"{v:.0f}"

        cells = [
            (f"{z:.1f}", abs(z - r["reference_ohm"]) / (3 if i < 33 else 5)),
            (f"{loss:.2f}", loss / 5),
            (f"{h:.0f}", (740 - h) / 240),
            (f"{u:.3f}".lstrip("0"), (0.94 - u) / 0.09),
            (iso(near), (near + 65) / 42),
            (iso(far), (far + 70) / 45),
        ]
        for j, (t, value) in enumerate(cells):
            center = 1538 + j * 67
            rect(mid - 0.5 * step + 1.6, center - 29, step - 3.2, 58, heat(float(np.clip(value, 0, 1))))
            txt(mid, center, t, 19 if len(t) >= 5 else 23, ink, "center", False, True)
    txt(
        120,
        1952,
        f'Warmer cells show less margin or stronger coupling. TDR uses the 200–700 ps median. Optics and REF use 32 GT/s stress. Peak loss    {bandpeak["value"]:.2f} dB at {peak_freq:.2f} GHz    /    {bandpeak["lane"]}.',
        25,
        muted,
    )
    txt(
        85,
        2048,
        f'QSFP worst NEXT    {opt["rev03_crosstalk"]["next"]["db"]:.1f} → {opt["crosstalk"]["next"]["db"]:.1f} dB       /       DDR5 worst NEXT / FEXT    {corner["ddr5"]["crosstalk"]["next"]["db"]:.1f} / {corner["ddr5"]["crosstalk"]["fext"]["db"]:.1f} dB',
        30,
        soft,
        bold=True,
    )
    txt(3752, 2048, "0 / 332 beyond 1.2 mm    ·    0 sub-3-mil traces", 30, mint, "right", True)
    txt(
        85,
        2110,
        "Nominal CAD models    /    First-order coupling screened separately from eyes    /    No package, fixture or BER qualification    /    audit/rev04_comparison.json",
        25,
        muted,
    )
    fig.savefig(POSTER, dpi=DPI, facecolor=bg)
    plt.close(fig)


def changelog(report):
    a = report["rev04"]
    s = report["summary"]
    parts = a["schematic"]
    stack = a["stackup"]
    ac = a["ac_pdn"]
    cam = a["manufacturing"]
    scan = a["signal_integrity"]
    c = scan["worst_case"]
    pair = c["all49"]
    old = scan["coupling"]["rev03"]["projected_lt_0p24mm"]
    new = scan["coupling"]["rev04"]["projected_lt_0p24mm"]
    area = stack["vddq_fill_area_mm2"]
    height = pair["equalized_eye"]["min_height_mv"]
    width = pair["equalized_eye"]["min_width_ui"]
    worst = pair["worst_il_16ghz_db"]
    bandpeak = pair["peak_loss_to_16ghz_db"]
    peak_freq = scan["serial"][bandpeak["lane"]]["peak_loss_freq_ghz"]
    low = pair["tdr_0_1100ps"]["min_ohm"]
    high = pair["tdr_0_1100ps"]["max_ohm"]
    missed = len(pair["legacy_eye"]["below_spec"])
    gates = report["checks"]
    count = sum(v["rev04"] == "PASS" for v in gates.values())

    def row(label, key, d=3):
        values = [f"{s[key][r]:.{d}f}" for r in REVS]
        return "| " + " | ".join([label, *values, gates[key]["rev04"]]) + " |"

    def bound(name, k):
        r = c[k]
        t = r["tdr_medians_ohm"]
        u = r["tdr_0_1100ps"]
        return (
            f'| {name} | {r["count"]} | {t["min"]:.3f} / {t["median"]:.3f} / {t["max"]:.3f} | '
            f'{u["min_ohm"]["value"]:.2f}–{u["max_ohm"]["value"]:.2f} | {r["worst_il_nyquist_db"]["value"]:.3f} | '
            f'{r["worst_il_16ghz_db"]["value"]:.3f} |'
        )

    def xt(name, k, mode=""):
        r = c[k]

        def db(key):
            return " → ".join(f'{r[rev][mode+key]["db"]:.2f}' for rev in ("rev03_crosstalk", "crosstalk"))

        def path(key):
            worst = r["crosstalk"][mode + key]
            return worst["aggressor"] + " → " + worst["victim"] + f' @ {worst["ghz"]:.1f}'

        return f'| {name} | {db("next")} | {path("next")} | {db("fext")} | {path("fext")} |'

    def byte_row(k, v):
        dq = v["dq"]
        spread = dq["tdr_medians_ohm"]
        skew = dq["max_abs_skew_to_dqs_ps"]
        return (
            f'| {k} | {spread["min"]:.2f}–{spread["max"]:.2f} | {v["dqs"]["tdr_median_ohm"]:.2f} | '
            f'{skew["value"]:.3f} ({skew["lane"]}) | {dq["worst_il_nyquist_db"]["value"]:.3f} | '
            f'{v["crosstalk"]["next"]["db"]:.2f} / {v["crosstalk"]["fext"]["db"]:.2f} |'
        )

    def hashes():
        return "\n".join(f'| 0.{i} | `{report[r]["board_sha256"]}` |' for i, r in enumerate(REVS, 1))

    def check_table():
        return "\n".join(f'| `{key}` | {v["requirement"]} | {v["rev04"]} |' for key, v in gates.items())

    byte_rows = "\n".join(byte_row(k, v) for k, v in scan["byte_groups"].items())
    text = f"""# NOVA AX16 · Rev 0.4 工程变更 / Engineering changes

**{count}/{len(gates)} 项 CAD 与标称模型检查通过。** Rev 0.4 在 85 °C 下的 VDDQ 压降由 {s["ddr_drop_85C_mV"]["rev03"]:.3f} 降至 {s["ddr_drop_85C_mV"]["rev04"]:.3f} mV，核心为 {s["core_drop_85C_mV"]["rev04"]:.3f} mV。49 对通道的 TDR 中位数及分总线均衡眼图通过指定门槛。完整波形仍有阻抗突变，沿用原均衡设置时有 {missed} 对眼图未达标。

**{count}/{len(gates)} CAD and nominal-model checks passed.** VDDQ drop fell by {100*(1-s["ddr_drop_85C_mV"]["rev04"]/s["ddr_drop_85C_mV"]["rev03"]):.1f}% while core stayed below 20 mV. All 49 medians and bus-specific equalized eyes meet the requested limits. Local discontinuities remain. The original EQ misses the eye limits on {missed} pairs. This is an engineering review of a concept board. Physical measurements and production qualification remain open.

[PCB](../hardware/{PCB.name}) · [原理图 / Schematic](../hardware/{SCH.name}) · [8 页 PDF](../releases/rev04/manufacturing/{SCH.stem}.pdf) · [JSON](../audit/rev04_comparison.json) · [CAM](../releases/rev04/manufacturing/) · [Top](figures/render_top_3d_rev04.png) · [Bottom](figures/render_bottom_3d_rev04.png)

![Four revisions and 49 serial pairs](figures/{POSTER.name})

## 四代对比 / Revision history

| 指标 / Metric | 0.1 | 0.2 | 0.3 | 0.4 | 判定 / Verdict |
|---|---:|---:|---:|---:|---|
{row("板厚 / Thickness (mm)","nominal_mm")}
{row("+8% (mm)","plus8pct_mm",4)}
{row("最小线宽 / Min track (mm)","min_track_width_mm",4)}
{row("RX14 TDR (Ω)","tdr_median_ohm")}
{row("RX14 loss @ 16 GHz (dB)","il_16ghz_db")}
{row("RX14 原均衡 / Original EQ (mV)","equalized_eye_height_mv",2)}
{row("RX14 原均衡 / Original EQ (UI)","equalized_eye_width_ui",5)}
{row("回流超距 / Return > 1.2 mm","missing_return_vias",0)}
{row("Core @ 85 °C (mV)","core_drop_85C_mV")}
{row("VDDQ @ 85 °C (mV)","ddr_drop_85C_mV")}
{row("10 kHz–30 MHz peak (mΩ)","pdn_peak_10k_30M_mohm")}
{row("最大镜像残铜差 / Mirror delta (pp)","max_mirror_delta_pp",5)}
{row("DRC raw","drc_raw_total",0)}
{row("DRC refilled","drc_refilled_total",0)}

前三版沿用封存的审计数据，本次按 Rev 0.4 的共同阈值重新判定，板厚从各 PCB 直接读取。Rev 0.3 与 Rev 0.4 的串扰另用相同算法重算。Rev 0.4 的 RX14 损耗与 PDN 峰值均比 0.3 略高。

The first three columns preserve archived model results. Current common limits are applied retrospectively. Thickness comes from each PCB. Both latest layouts were reprocessed for coupling. The thinner board trades some RX14 insertion loss and PDN margin for mechanical headroom and lower VDDQ drop.

## 叠层与电源 / Stack and power

- 20 层镜像 Megtron 6，Dk {stack["dk"]}，Df {stack["df"]}。标称 1.570 mm 包含两侧各 10 µm 阻焊。±8% 对应 1.4444–1.6956 mm，距 1.70 mm 上限仅余 4.4 µm。若按 +10% 生产则达到 1.727 mm，必须约定成品插接区厚度并测量镀金、倒角及阻焊后的实物。
- The mirrored 20-layer stack includes both 10 µm masks. The specified ±8% envelope leaves only 4.4 µm of upper clearance. A +10% process exceeds the requested envelope. Confirm finished edge thickness, plating and bevel with the fabricator.
- 铜厚从正面至中心为 `35, 12, 12, 12, 12, 12, 12, 12, 70, 70` µm，反面镜像。19 层介质从正面到中心为 `65, 54, 70, 54, 54, 70, 54, 38, 38, 38` µm，中心 38 µm 只计一次。全板 {a["counts"]["segments"]:,} 段线，最窄 78.4 µm，约 3.087 mil。无 Rev 0.4 DRU 或项目 DRC 排除项。
- Inner / outer widths in µm are PCIe 106 / 176, optics 78.4 / 130 and DDR 110 / 188. The trace floor is 76.2 µm. Confirm the 38 µm gaps, resin fill between 70 µm planes, 12 µm reference foils, VIPPO, material tolerances and coupon impedance before fabrication.
- In9 的 VDDQ 分区边界由 y = 34 移到 48 mm，保留 +12 V 主干及 U9 输入缺口。实铺面积从 {area["rev03"]:.1f} 增至 {area["rev04"]:.1f} mm²，In9 / In10 同步从 35 增至 70 µm。核心继续使用 In8 / In11 双层 70 µm。
- In9 gains width and doubles in thickness. In10 mirrors its copper weight. Positive-plane P1 finite elements use 8 A VDDQ and two identical 30 A core sheets at 85 °C. Fine grids are 0.28 / 0.30 mm with a 0.48 mm cross-check. The model assumes ideal plated posts and omits ground, barrel, contact, package and VRM drops.
- 沿用 Rev 0.3 去耦阵列。10 A 阶跃模型的峰值出现在 {ac["peak_frequency_Hz"]/1e3:.2f} kHz。按安装位置分布复核为 {ac["by_site_x"]["peak_10k_30M_mohm"]:.3f} mΩ，C −20% 且 L +20% 时为 {ac["sensitivity_minus20pct_C_plus20pct_L"]["peak_10k_30M_mohm"]:.3f} mΩ。100 MHz 为 {ac["at_100MHz_mohm"]:.3f} mΩ，已超出判定频段。
- The retained decoupling network is fitted site by site to the same two-bank line model. The distributed and C/L sensitivity cases are reported separately. Package, die, mutual ESL and lateral spreading remain outside this model.

## 49 对通道和 DDR5 / Serial and memory sweeps

| 总线 / Bus | 数目 / Count | TDR min / median / max of medians (Ω) | 0–1100 ps extrema (Ω) | Worst loss @ Nyquist (dB) | Worst @ 16 GHz (dB) |
|---|---:|---:|---:|---:|---:|
{bound("PCIe, incl. REF","pcie")}
{bound("QSFP28","qsfp28")}
{bound("DDR DQ, CA, control","ddr_single")}
{bound("DDR DQS, CK","ddr_differential")}

- PCIe 包含 16 RX、16 TX 与 1 REFCLK，两个光口各 4 RX 和 4 TX。16 GHz 最差为 {worst["lane"]} 的 {worst["value"]:.3f} dB。49 对串行通道 0.1–16 GHz 的最大插损为 {bandpeak["value"]:.3f} dB，位于 {bandpeak["lane"]} 的 {peak_freq:.3f} GHz，高于光口奈奎斯特频率。标称对内飞行时间差最大 {pair["max_abs_skew_ps"]["value"]:.6f} ps。回流过孔核对 {len(a["return_path"]["all_vias"])} 处，最远 {s["max_return_mm"]["rev04"]:.4f} mm。
- The sweep combines both complex odd-mode legs over 0–96 GHz with 25 MHz bins. PCIe uses 16 GHz Nyquist, optics 12.890625 GHz and DDR 3.2 GHz. The 49-pair sweep peaks at {bandpeak["value"]:.3f} dB on {bandpeak["lane"]} at {peak_freq:.3f} GHz, above optical Nyquist. The first unresolved TX DC-block bin uses 6.25 MHz midpoint quadrature. Coupled cross sections and via stubs are nominal, without backdrilling. Equal CAD flight times do not establish manufactured skew.
- 使用 15 ps 阶跃，判定窗口分别为 200–700 ps 和往返时间的 20%–80%。瞬时最低 {low["value"]:.2f} Ω（{low["lane"]}），最高 {high["value"]:.2f} Ω（{high["lane"]}）。两个窗口的中位数达标，瞬态极值仍需定位反射。每对数据见 JSON 的 `rev04.signal_integrity.serial`。
- The TDR gates apply to the median in both apertures. Full local extremes are retained, including via and AC-block discontinuities. These require fixture-aware validation. Neither a pointwise impedance guarantee nor a BER claim follows from these checks.
- 32 GT/s、800 mVpp、PRBS15 一周期、64 点/UI、6 mV RMS 噪声、0.6 ps RMS 抖动及 5 抽头 DFE。各总线统一采用 FFE [0, 1, 0]。PCIe 的 CTLE 零点为 9 GHz、极点为 14 / 36 GHz，光口压力测试为 1.2 GHz 与 1.62 / 35 GHz。最小眼高 {height["value"]:.2f} mV（{height["lane"]}），最小眼宽 {width["value"]:.6f} UI（{width["lane"]}）。
- One receiver preset per bus was selected in simulation. The archived 8 GHz zero, 14 / 36 GHz poles and FFE [−0.04, 0.88, −0.08] remain in each lane’s `legacy_eye`. The 32 GT/s test on the 100 MHz reference and 25.78125 Gb/s optical lanes is a stress comparison. Receiver realizability, simultaneous aggressors, connectors, package, solder mask, PVT and BER need separate validation.

### 串扰与宽边耦合 / Crosstalk and broadside coupling

| 通道 / Scope | NEXT 0.3 → 0.4 (dB) | 0.4 aggressor → victim @ GHz | FEXT 0.3 → 0.4 (dB) | 0.4 aggressor → victim @ GHz |
|---|---:|---|---:|---|
{xt("PCIe","pcie")}
{xt("QSFP28","qsfp28")}
{xt("QSFP broadside","qsfp28","broadside_")}
{xt("DDR5","ddr5")}
{xt("DDR broadside","ddr5","broadside_")}

QSFP 重新分配八个内层通道，在六对蛇形补偿线的入口沿对角线平移 2.65 mm 并等长折返，错开 ASIC 入口。移位的 13 颗地孔逐孔核对六层地铜。DDR5 的 CA2、CA6、CA10 横向干线从 y = 19.1 移至 20.0 mm，两端竖线等量增减。相邻布线层投影间距小于 0.24 mm 的 QSFP 累计平行段从 {old["QSFP"]["sum_mm"]:.3f} 降至 {new["QSFP"]["sum_mm"]:.3f} mm，最长段从 {old["QSFP"]["longest"][0]["parallel_mm"]:.3f} 降至 {new["QSFP"]["longest"][0]["parallel_mm"]:.3f} mm。DDR5 从 {old["DDR5"]["sum_mm"]:.3f} 降至 {new["DDR5"]["sum_mm"]:.3f} mm，仍有残留。

Both layouts use the same first-order mixed-mode screen. It accumulates parallel-run contributions coherently for one aggressor at a time. Routed order defines the near end. The search spans 2.5 mm on the same and adjacent signal layers. Even/odd finite-volume cuts use mean width and 10 / 25 / 50 µm pitch bins. Frequency steps are 100 MHz through 16 GHz or 3.2 GHz for DDR. Treat values below −100 dB as unresolved. Plane apertures, coupled vias, crossings and multiple scattering are omitted. No absolute crosstalk mask was specified. The checks track improvement against Rev 0.3.

### DDR5 四个字节 / Four DDR5 bytes

| Byte | DQ TDR (Ω) | DQS TDR (Ω) | Max abs DQ–DQS (ps) | Worst DQ @ 3.2 GHz (dB) | NEXT / FEXT (dB) |
|---|---:|---:|---|---:|---:|
{byte_rows}

每组核算 8 条 DQ 与一对 DQS，另含 14 条 CA、CK、CS、ODT、RESET、ALERT，共 55 条逻辑路径。DQ 对 DQS 最差偏差为 {c["ddr5"]["max_abs_skew_to_dqs_ps"]["value"]:.3f} ps，需用器件时序预算与训练模型复核。

The memory screen uses 40 Ω single-ended and 80 Ω differential references. Fly-by routes terminate at the last load with intermediate barrel shunts. All taps, per-byte statistics and per-net spectra samples are retained in the JSON. Timing training, actual IC loads and a DDR compliance mask remain open.

## 原理图与制造 / Schematic and manufacturing

顶层加七张子图，覆盖 ASIC、DDR5、PCIe、双光口、电源、控制和旁路。按实物封装反建概念器件的引脚图，电气方向含工程假设。J1 与 U8 的 {parts["isolated_nc_pads"]} 个 NC 焊盘分别独立。新增背面 R24，1 kΩ 上拉 DDR5_ALERT_N 至 VDDQ，直接落在原走线上。实际阻值需随存储器和控制器规格核对。

The hierarchy and local symbol and footprint libraries travel with the PCB. KiCad netlist export matches {parts["references"]} references, {parts["numbered_pads"]:,} numbered pads and {parts["signal_and_power_nets"]} signal/power nets plus isolated NC nets. Source flags mark the ORing drains and inductor outputs. Vendor pinouts and electrical types require confirmation. Missing custom 3D models leave some CAD lands visible in the ray traces.

KiCad {cam["drc"]["raw"]["kicad"]} 的原始与重铺 DRC、板图一致性检查及 ERC 均为零报告项，使用默认忽略列表，未自定义豁免。导出 {cam["gerbers"]} 个 Gerber、{cam["excellon"]["PTH"]} 个镀孔、{cam["excellon"]["NPTH"]} 个非镀孔，最小孔厚径比 {s["aspect_ratio"]["rev04"]:.2f}。IPC-2581 XML 复核层数、铜厚、孔数和器件标号，尚未进行板厂 CAM 导入测试。

The raw and refill reports, separate PCB parity run, ERC, netlist XML, PDF, drill, Gerbers and IPC-2581 are in [the manufacturing folder](../releases/rev04/manufacturing/). The JSON records KiCad default ignored checks, artifact digests, conserved power connectivity and the fitted AC sweep to 100 MHz.

## 判定与复现 / Checks and reproduction

| 检查 / Check | 门槛 / Requirement | Rev 0.4 |
|---|---|---|
{check_table()}

| Revision | SHA-256 |
|---|---|
{hashes()}

从仓库根目录运行以下命令，生成器只读 Rev 0.3。Run from the repository root with KiCad 10, the repository’s Python dependencies and local KiCad model libraries.

```sh
python3 sim/apply_rev04_fixes.py --export
python3 sim/eval_rev04_compare.py
python3 -m pytest -v
```
"""
    DOC.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    report = compare()
    poster(report)
    changelog(report)
    if report["status"]["rev04"] != "PASS":
        raise SystemExit("Review Rev 0.4 checks")
