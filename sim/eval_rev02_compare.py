#!/usr/bin/env python3
"""Rev 0.2 comparison. Reuse the frozen numerical kernels, never their A0 writers."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
import re
from xml.etree import ElementTree as ET

import numpy as np
from scipy.spatial import cKDTree
import shapely as sh
from matplotlib import pyplot as plt
from matplotlib.patches import FancyBboxPatch

import dfm_copper_balance as dfm
from dfm_copper_balance import children, child, prop, xy, Pad, Part
import pi_ac_pdn as pdn
import pi_ir_drop_fem as fem
import si_channel_audit as si
import si_return_path_audit as returns
from apply_rev02_fixes import ROOT, PCB, A0, MFG, SLOT, AUX, BUS, GND

FIG = ROOT / "docs/figures"
AUDIT = ROOT / "audit"
OUT = AUDIT / "rev02_comparison.json"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


class Geometry(dfm.Board):
    """Adapter for Rev 0.2. The A0 constructors are SHA- and count-locked."""

    def __init__(self, t):
        self.outline = dfm.outline(t)
        self.thickness = float(prop(child(t, "general"), "thickness"))
        stack = list(children(child(child(t, "setup"), "stackup"), "layer"))
        self.cu = {s[1]: float(prop(s, "thickness")) for s in stack if prop(s, "type") == "copper"}
        self.layers = list(self.cu)
        self.dielectric = [
            (float(prop(s, "thickness")), float(prop(s, "epsilon_r")), float(prop(s, "loss_tangent")))
            for s in stack
            if s[1].startswith("dielectric")
        ]
        assert len(self.layers) == 20 and len(self.dielectric) == 19
        assert np.isclose(sum(float(prop(s, "thickness", 0)) for s in stack), self.thickness)
        assert (
            self.dielectric == self.dielectric[::-1]
            and list(self.cu.values()) == list(self.cu.values())[::-1]
        )
        self.nets = {n[1]: n[2] for n in children(t, "net")}
        self.parts, self.pads, self.vias = {}, [], []
        self.zones, self.tracks = defaultdict(list), defaultdict(list)
        for f in children(t, "footprint"):
            fields = {p[1]: p[2] for p in children(f, "property")}
            ref, pos = fields["Reference"], xy(f)
            assert ref not in self.parts
            lands = []
            for p in children(f, "pad"):
                if prop(p, "layers").endswith(".Paste"):
                    continue
                point = tuple(round(a + b, 6) for a, b in zip(pos, xy(p)))
                layer = "NPTH" if p[2] == "np_thru_hole" else prop(p, "layers")
                net = self.nets[prop(p, "net", "0")]
                if net:
                    assert net == child(p, "net")[2]
                lands.append(
                    Pad(
                        p[1],
                        point,
                        xy(p, "size"),
                        net,
                        layer,
                        p[3],
                        float(prop(p, "drill", 0)),
                        float(prop(p, "roundrect_rratio", 0)),
                    )
                )
            self.parts[ref] = Part(fields["Value"], pos, prop(f, "layer"), lands)
            self.pads.extend(lands)
        for v in children(t, "via"):
            assert child(v, "layers")[1:] == ["F.Cu", "B.Cu"]
            self.vias.append(
                Pad(
                    "",
                    xy(v),
                    (float(prop(v, "size")),) * 2,
                    self.nets[prop(v, "net")],
                    "*.Cu",
                    "circle",
                    float(prop(v, "drill")),
                )
            )
        for s in children(t, "segment"):
            self.tracks[prop(s, "layer")].append(
                (xy(s, "start"), xy(s, "end"), float(prop(s, "width")), self.nets[prop(s, "net")])
            )
        for z in children(t, "zone"):
            net = self.nets[prop(z, "net")]
            assert net == prop(z, "net_name")
            polys = [sh.Polygon(child(f, "pts")[1:]).buffer(0) for f in children(z, "filled_polygon")]
            assert polys
            self.zones[prop(z, "layer")].append(
                (net, sh.union_all(polys), float(prop(child(z, "connect_pads"), "clearance")))
            )
        self.u1_box = sh.MultiPoint([p.pos for p in self.parts["U1"].pads]).envelope
        self.bga_vias = [v for v in self.vias if self.u1_box.covers(sh.Point(v.pos))]


def power(board):
    dc = {}
    for layer in fem.RAILS:
        coarse, _ = fem.solve(board, layer, 0.48)
        fine, _ = fem.solve(board, layer, 0.30)
        key = str(fine["board_copper_um"]) + "um_85C"
        a, b = [r["cases"][key]["worst_load_drop_mV"] for r in (coarse, fine)]
        fine["mesh_check"] = dict(
            coarse_grid_mm=0.48,
            coarse_elements=coarse["elements"],
            coarse_drop_mV=a,
            fine_drop_mV=b,
            delta_pct=100 * (a - b) / b,
        )
        dc[layer] = fine
    result, _, _ = pdn.analyze(board)
    # The physical Rev 0.2 mix is 'before' (as fitted) in the original optimizer.
    ac = dict(
        inventory=result["inventory"],
        model=result["model"],
        installed=result["before"],
        target_mohm=result["target_mohm"],
        reference_models=result["reference_models"],
        limitations=result["limitations"],
        model_basis=result["model_basis"],
        search=result["optimization"],
        alternative_mix=result["after"]["local_0402_mix"],
    )
    return dc, ac


def pdn_curve(model, mix):
    frequency = np.geomspace(1e4, 30e6, 3001)
    z = pdn.impedance(pdn.branches(frequency, model), [mix[k] for k in pdn.LOCAL])
    return frequency, z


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
            ((n, fill, clear),) = zones
            assert fill.geom_type == "Polygon"
            plane = si.Plane.__new__(si.Plane)
            plane.area = fill.area
            plane.holes = [sh.box(-1, -1, 170, 70).difference(sh.Polygon(fill.exterior))]
            plane.holes.extend(sh.Polygon(h) for h in fill.interiors)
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


def channel(b, route, pair, material, f):
    """Cascade original balanced even and odd blocks with per-net, per-layer widths."""
    names = iter(pair["p"]["nets"])
    net = next(names)
    widths = []
    for e in route:
        if e[0] == "ac":
            net = next(names)
        if e[0] == "line":
            (w,) = {t.w for name in [net, net[:-1] + "N"] for t in b.tracks[name] if t.layer == e[1]}
            widths.append(w)
        else:
            widths.append(None)
    s, sections = np.zeros((len(f), 4, 4), complex), []
    for mode, i in [(1, 0), (0, 2)]:
        abcd = (1.0, 0.0, 0.0, 1.0)
        for e, w in zip(route, widths):
            if e[0] == "line":
                block, z = si.line_model(b, *e[1:], dict(material, width_mm=w), mode, f)
                if mode == 1:
                    sections.append(dict(layer=e[1], pitch_mm=e[2], length_mm=e[3], width_mm=w, z_diff_ohm=z))
            elif e[0] == "via":
                block = si.via_model(b, e[1], material, f, e[2])
            else:
                jw = 2j * np.pi * f
                block = (1.0, 0.05 + 2e-10 * jw + 1 / (100e-9 * jw), 0.0, 1.0)
            abcd = si.cascade(abcd, block)
        r, t, a = si.scattering(abcd, si.ZREF)
        s[:, i, i], s[:, i + 1, i + 1] = r, a
        s[:, i + 1, i] = s[:, i, i + 1] = t
    return s, sections


def signals(b, board, prior):
    timing = b.timing()
    pair = prior["channel"]["pair"]
    rows = {x["name"]: x for x in timing["pcie"] + timing["qsfp28"]}
    (pad,) = {v.pad for v in b.high_vias}
    # ln(D/d) in the A0 coax approximation. Average over the ten planes,
    # allowing the power and ground keepouts to have different diameters.
    diam = {k: pad + 2 * board.zones[k][0][2] for k in b.refs}
    material = dict(
        label="Megtron 6 R-5775(N)",
        dk=b.dk,
        df=b.df,
        ref_ghz=13.0,
        rq_um=0.4,
        antipad_by_plane_mm=diam,
        antipad_mm=float(np.exp(np.mean(np.log(list(diam.values()))))),
        backdrill_residual_mm=None,
        source=si.M6_SOURCE,
    )
    idx = np.flatnonzero(si.F == 16e9).item()
    lanes, sections = {}, {}
    for name, p in rows.items():
        route = si.topology(b, p)
        f = si.F if name == pair else si.F[idx : idx + 1]
        s, sections[name] = channel(b, route, p, material, f)
        if name == pair:
            full = s
        if name.startswith(("PCIE_TX", "PCIE_RX")):
            lanes[name] = float(-si.db(s[idx if name == pair else 0, 1, 0]))
    assert len(lanes) == 32
    time, z = si.tdr(full)
    eq = si.eye(full, True)[0]
    raw = si.eye(full, False)[0]
    in_window = z[(time >= 0) & (time <= 1100)]
    result = dict(
        pair=pair,
        path_mm=rows[pair]["mean_mm"],
        parameters=material,
        sections=sections[pair],
        serial_pair_sections=sections,
        lanes_16ghz_db=lanes,
        il_16ghz_db=lanes[pair],
        worst_lane=max(lanes, key=lanes.get),
        sdd11_16ghz_db=si.db(full[idx, 0, 0]),
        tdr_median_ohm=np.median(z[(time > 200) & (time < 700)]),
        tdr_min_ohm=in_window.min(),
        tdr_max_ohm=in_window.max(),
        raw_eye=raw,
        equalized_eye=eq,
        eye_settings=si.EYE,
    )
    print("RX14", result["tdr_median_ohm"], lanes[pair], raw["height_mv"], eq["height_mv"], flush=True)
    return result, timing, (time, z)


def baseline_tdr(prior):
    # Re-extract RX14 from the unmodified board. Match the published nominal
    # channel, not the hypothetical uniform-width Megtron/backdrill variant.
    b = si.Board()
    name = prior["channel"]["pair"]
    p = next(x for x in b.timing()["pcie"] if x["name"] == name)
    spec = prior["channel"]["board_nominal"]
    material = spec["parameters"]
    path = si.topology(b, p)
    s, _ = si.channel(b, path, material, si.F)
    np.testing.assert_allclose(channel(b, path, p, material, si.F)[0], s, atol=1e-12)
    t, z = si.tdr(s)
    np.testing.assert_allclose(np.median(z[(t > 200) & (t < 700)]), spec["tdr_median_ohm"], atol=1e-7)
    return t, z


def connectivity(b):
    """Copper graph of the three 12 V domains and local driver nets.
    A PTH has one ID shared across layers. A multipolygon can have islands
    and must be split first. The transistor itself is never a copper edge.
    """
    watched = {SLOT, AUX, BUS, "GATE_SLOT", "GATE_AUX", "VCAP_SLOT", "VCAP_AUX"}
    layers = defaultdict(list)
    parent, names = [], []
    pins = {}

    def add(net, layer, shape):
        i = len(parent)
        parent.append(i)
        names.append(net)
        for k in b.layers if layer == "*.Cu" else [layer]:
            layers[k].append((i, shape))
        return i

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for ref, part in b.parts.items():
        for pad in part.pads:
            if pad.net in watched:
                pins[ref + "." + pad.number] = add(pad.net, pad.layer, pad.copper())
    for v in b.vias:
        if v.net in watched:
            add(v.net, v.layer, v.copper())
    for k in b.layers:
        for a, c, w, n in b.tracks[k]:
            if n in watched:
                add(n, k, sh.LineString([a, c]).buffer(w / 2, quad_segs=48))
        for n, fill, _ in b.zones[k]:
            if n in watched:
                for p in sh.get_parts(fill):
                    add(n, k, p)
    for items in layers.values():
        ids, shapes = zip(*items)
        index = sh.STRtree(shapes)
        for i, j in index.query(shapes, predicate="intersects").T:
            if j > i:
                a, c = ids[i], ids[j]
                assert names[a] == names[c], ("Copper bridge", names[a], names[c])
                parent[root(a)] = root(c)
    islands = {n: len({root(i) for i, net in enumerate(names) if net == n}) for n in sorted(watched)}
    assert all(v == 1 for v in islands.values()), islands
    branches = {}
    for i, connector, which, src in [
        (1, "J1", ["A2", "A3", "B1", "B2", "B3"], SLOT),
        (2, "J5", ["1", "2", "3"], AUX),
    ]:
        driver, fet = f"U{14+i}", f"Q{i}"
        gate, pump = "GATE_" + src[5:], "VCAP_" + src[5:]
        expected = {
            driver: [pump, GND, src, BUS, gate, src],
            fet: [src] * 3 + [gate] + [BUS] * 5,
            f"C{410+i}": [pump, src],
            f"C{412+i}": [GND, src],
            f"C{414+i}": [BUS, GND],
        }
        for ref, arr in expected.items():
            assert {p.number: p.net for p in b.parts[ref].pads} == {str(k + 1): n for k, n in enumerate(arr)}
        contacts = [connector + "." + n for n in which]
        assert all(names[pins[k]] == src for k in contacts)
        assert not any(p.net == BUS for p in b.parts[connector].pads)
        branches[connector] = dict(
            pins=contacts,
            input_net=src,
            controller=driver,
            mosfet=fet,
            devices={r: b.parts[r].value for r in expected},
            pins_by_number=expected,
            body_diode_anode=src,
            body_diode_cathode=BUS,
        )
    assert len({root(pins[k]) for k in ("J1.A2", "J5.1", "Q1.9")}) == 3
    assert root(pins["Q1.9"]) == root(pins["Q2.9"])
    return dict(
        branches=branches,
        copper_components_per_net=islands,
        shared_input_copper=False,
        common_drain_net=BUS,
        controller_enable="ANODE",
        output_plane="In16.Cu",
        limits="Physical copper and pin directions only. Reverse current, thermal limits, hot plug and current sharing are untested.",
    )


def return_metrics(s, b, prior):
    scan, _ = returns.scan(s)
    original = {(a["net"], a["x"], a["y"]): a for a in prior["return_path"]["vias"]}
    corrected = []
    for a in scan["vias"]:
        old = original.pop((a["net"], a["x"], a["y"]))
        if old["beyond_limit"]:
            corrected.append(dict(**a, previous_distance_mm=old["distance_mm"]))
    assert not original and len(corrected) == 139
    added = [v for v in b.vias if v.net == GND and v.size[0] == 0.35]
    points = np.asarray([v.pos for v in added])
    contacts = {}
    for k in s.gnd:
        fill = b.zones[k][0][1]
        sh.prepare(fill)
        contacts[k] = int(sh.contains_xy(fill, *points.T).sum())
    assert all(n == len(added) for n in contacts.values())
    # Independent check of stitch clearances. Drill distances are edge-to-edge.
    pad_index = sh.STRtree([p.copper() for p in b.pads])
    track_index = sh.STRtree(
        [sh.LineString([a, c]).buffer(w / 2, quad_segs=48) for tr in b.tracks.values() for a, c, w, n in tr]
    )
    holes = b.vias + [p for p in b.pads if p.drill]
    radial = np.linalg.norm(points[:, None, :] - np.array([h.pos for h in holes]), axis=2)
    radial[radial == 0] = np.inf
    bore_gap = (radial - 0.1 - np.array([h.drill / 2 for h in holes])).min()
    pad_gap = min(pad_index.query_nearest(sh.points(points), return_distance=True)[1]) - 0.175
    trace_gap = min(track_index.query_nearest(sh.points(points), return_distance=True)[1]) - 0.175
    assert bore_gap >= 0.25 and pad_gap >= 0.10 and trace_gap >= 0.10
    clearances = dict(
        bore_to_bore=bore_gap, land_to_pad=pad_gap, land_to_track=trace_gap, bore_to_track=trace_gap + 0.075
    )
    distances = [a["distance_mm"] for a in corrected]
    return dict(
        method=scan["method"],
        limit_mm=scan["limit_mm"],
        counts=s.counts,
        beyond_limit=sum(a["beyond_limit"] for a in scan["vias"]),
        reference_change_vias=scan["reference_change_vias"],
        reference_change_beyond_limit=scan["reference_change_beyond_limit"],
        worst_via=scan["worst_via"],
        by_group=scan["by_group"],
        by_layer=scan["by_layer"],
        gnd_area_mm2=scan["gnd_area_mm2"],
        added_return_vias=len(added),
        plane_contacts=contacts,
        min_stitch_clearance_mm=clearances,
        corrected_within_085_mm=sum(x <= 0.850000001 for x in distances),
        corrected_within_1_mm=sum(x <= 1.000000001 for x in distances),
        original_outliers=corrected,
        remaining=[a for a in scan["vias"] if a["beyond_limit"]],
        bga_corridor_regions=len(scan["bga_corridor_regions"]),
        all_vias=scan["vias"],
    )


def cam_audit(board):
    reports = {}
    old = json.loads((AUDIT / "drc_summary.json").read_text())
    for name in ("raw", "refilled"):
        path = MFG / f"drc_{name}.json"
        report = json.loads(path.read_text())
        assert report["source"] == PCB.name and report["violations"] == report["unconnected_items"] == []
        assert set(report["included_severities"]) == {"error", "warning", "exclusion"}
        assert [r["key"] for r in report["ignored_checks"]] == old["drc"]["ignored_checks"]
        reports[name] = dict(
            path=str(path.relative_to(ROOT)),
            errors=0,
            warnings=0,
            unconnected=0,
            exclusions=0,
            kicad=report["kicad_version"],
            sha256=digest(path),
        )
    gerbers = list((MFG / "gerbers").glob("*.gbr"))
    (job,) = (MFG / "gerbers").glob("*.gbrjob")
    assert json.loads(job.read_text())["GeneralSpecs"]["LayerNumber"] == 20
    assert len(gerbers) == 27 and all(p.stat().st_size > 100 for p in gerbers)
    drill = {}
    for key in ("PTH", "NPTH"):
        path = MFG / "drill" / f"{PCB.stem}-{key}.drl"
        drill[key] = len(re.findall(r"^X", path.read_text(), re.M))
    holes = Counter()
    cu, parts = [], []
    xml = MFG / "ipc2581" / (PCB.stem + ".xml")
    for _, node in ET.iterparse(xml, events=["end"]):
        tag = node.tag.split("}")[-1]
        if tag == "Hole":
            holes[node.get("platingStatus")] += 1
        if tag == "Component":
            parts.append(node.get("refDes"))
        if tag == "Layer" and node.get("layerFunction") == "CONDUCTOR":
            cu.append(node.get("name"))
        node.clear()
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
            copper_layers=cu,
            well_formed=True,
            eda_import_tested=False,
        ),
    )


def compare():
    assert digest(A0) == dfm.DIGEST
    legacy = json.loads((AUDIT / "audit_report.json").read_text())
    for name, record in legacy["sources"].items():
        assert record == json.loads((AUDIT / (name + ".json")).read_text())
        assert record["board_sha256"] == dfm.DIGEST
    prior = legacy["sources"]["si_metrics"]
    pi = legacy["sources"]["pi_dfm_metrics"]
    nominal = prior["channel"]["board_nominal"]
    md = legacy["sources"]["drc_summary"]
    t = dfm.parse(PCB.read_text())
    b = Geometry(t)
    s = SignalBoard(b, t)
    cam = cam_audit(b)
    graph = connectivity(b)
    ret = return_metrics(s, b, prior)
    old_tdr = baseline_tdr(prior)
    signal, timing, new_tdr = signals(s, b, prior)
    dc, ac = power(b)
    balance = dfm.audit(b)
    # The original minimum-gap shortcut assumed identical via diameters.
    v = b.bga_vias
    pairs = cKDTree([a.pos for a in v]).query_pairs(1.1)
    balance["u1"]["min_via_land_gap_mm"] = min(
        math.dist(v[i].pos, v[j].pos) - (v[i].size[0] + v[j].size[0]) / 2 for i, j in pairs
    )
    old_ac = pi["ac_pdn"]
    curves = []
    for m, mix, peak in [
        (old_ac["model"], old_ac["before"]["local_0402_mix"], old_ac["optimization"]["before_max_mohm"]),
        (ac["model"], ac["installed"]["local_0402_mix"], ac["search"]["before_max_mohm"]),
    ]:
        f, z = pdn_curve(m, mix)
        assert np.isclose(peak, z.max())
        curves.append((f, z))
    ac["peak_10k_30M_mohm"] = float(z.max())
    ac["peak_frequency_Hz"] = float(f[z.argmax()])
    base_r = prior["return_path"]
    base_drop = pi["ir_drop"]["rails"]

    def drop(rails, layer):
        r = rails[layer]
        return r["cases"][str(r["board_copper_um"]) + "um_85C"]["worst_load_drop_mV"]

    def delta(a, b):
        return dict(rev01=a, rev02=b, change=b - a, change_pct=100 * (b / a - 1) if a else None)

    summary = {
        key: delta(nominal[key], signal[key])
        for key in ("tdr_median_ohm", "tdr_min_ohm", "tdr_max_ohm", "il_16ghz_db", "sdd11_16ghz_db")
    }
    for eye in ("raw_eye", "equalized_eye"):
        for key in ("height_mv", "width_ui"):
            summary[eye + "_" + key] = delta(nominal[eye][key], signal[eye][key])
        summary[eye + "_worst_pattern_mv"] = delta(
            nominal[eye]["worst_pattern"]["height_mv"], signal[eye]["worst_pattern"]["height_mv"]
        )
    summary.update(
        worst_lane_il_db=delta(
            nominal["lanes_16ghz"][nominal["worst_lane"]]["il_db"], max(signal["lanes_16ghz_db"].values())
        ),
        missing_return_vias=delta(base_r["counts"]["return_via"], ret["beyond_limit"]),
        max_return_mm=delta(base_r["worst_via"]["distance_mm"], ret["worst_via"]["distance_mm"]),
        core_drop_85C_mV=delta(drop(base_drop, "In3.Cu"), drop(dc, "In3.Cu")),
        ddr_drop_85C_mV=delta(drop(base_drop, "In7.Cu"), drop(dc, "In7.Cu")),
        pdn_peak_10k_30M_mohm=delta(float(curves[0][1].max()), float(z.max())),
        max_mirror_delta_pp=delta(pi["dfm"]["max_symmetric_delta_pp"], balance["max_symmetric_delta_pp"]),
        aspect_ratio=delta(pi["dfm"]["aspect_ratio_at_min_drill"], balance["aspect_ratio_at_min_drill"]),
        drill_hits=delta(sum(r["holes"] for r in md["drill"].values()), sum(cam["excellon"].values())),
        via_count=delta(pi["dfm"]["via_count"], len(b.vias)),
    )
    for k, row in summary.items():
        if k.endswith("_db"):
            row.pop("change_pct")
    stack = dict(
        layers=b.layers,
        thickness_mm=b.thickness,
        cu_mm=b.cu,
        dielectrics_mm=list(s.gaps.values()),
        dk=s.dk,
        df=s.df,
        material=prop(
            next(
                x
                for x in children(child(child(t, "setup"), "stackup"), "layer")
                if x[1].startswith("dielectric")
            ),
            "material",
        ),
        hs_segments_by_width_mm=Counter(f"{x.w:.3f}" for x in s.high_tracks),
        hs_vias_by_drill_mm=Counter(f"{x.drill:.3f}" for x in s.high_vias),
    )
    assert stack["hs_vias_by_drill_mm"] == {"0.200": 332}
    assert stack["material"] == "Megtron 6 R-5775(N)"
    for k in (3, 7, 12, 16):
        assert b.cu[f"In{k}.Cu"] == 0.07
    assert ac["installed"]["local_0402_mix"] == old_ac["after"]["local_0402_mix"]
    assert ret["beyond_limit"] == 0
    before = dict(
        board=str(A0.relative_to(ROOT)),
        board_sha256=dfm.DIGEST,
        channel=nominal,
        return_path={k: base_r[k] for k in ("counts", "worst_via", "reference_change_beyond_limit")},
        ir_drop_85C_mV={l: drop(base_drop, l) for l in base_drop},
        dfm=pi["dfm"],
        local_mix=old_ac["before"]["local_0402_mix"],
        shared_input_copper=pi["thermal"]["shared_12V_net"],
    )
    after = dict(
        board=str(PCB.relative_to(ROOT)),
        board_sha256=digest(PCB),
        project_sha256=digest(PCB.with_suffix(".kicad_pro")),
        rules_sha256=digest(PCB.with_suffix(".kicad_dru")),
        stackup=stack,
        channel=signal,
        timing=timing,
        return_path=ret,
        ir_drop=dc,
        ac_pdn=ac,
        dfm=balance,
        oring=graph,
        manufacturing=cam,
    )
    report = dict(
        summary=summary,
        rev01=before,
        rev02=after,
        production_ready=False,
        basis="Rev 0.1 board_nominal and fitted capacitors vs Rev 0.2 CAD. Model results only, no bench data.",
        methods=dict(
            si=prior["channel"]["method"],
            dc=pi["ir_drop"]["method"],
            ac="3001 log samples, 10 kHz to 30 MHz, as populated. Same two-bank RLC model.",
            via="A0 open-stub coax surrogate with geometric mean antipad diameter over all planes. No backdrill.",
            limitations="No connector, package, return-via coupling, solder mask or plane detours in SI. DC is positive plane only. No schematic parity.",
        ),
    )
    OUT.write_text(json.dumps(si.rounded(report), ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return report, [old_tdr, new_tdr], curves


def poster(report, tdrs, curves):
    q = report["summary"]
    rev = report["rev02"]
    bg, card, grid = "#060e19", "#0e1e31", "#253954"
    ink, muted, mint, coral, gold = "#eff6ff", "#a9bfd6", "#43efc6", "#ff886f", "#f7cb70"
    mono = "DejaVu Sans Mono"
    fig = plt.figure(figsize=(16, 9), facecolor=bg)

    def txt(x, y, value, size=12, color=ink, weight="normal", family="DejaVu Sans", align="left"):
        fig.text(x, y, value, fontsize=size, color=color, weight=weight, ha=align, family=family, va="center")

    def panel(x, y, w, h):
        box = FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle="round,pad=0.003,rounding_size=0.012",
            facecolor=card,
            edgecolor=grid,
            lw=0.8,
            transform=fig.transFigure,
            zorder=-2,
        )
        fig.add_artist(box)

    txt(
        0.04,
        0.936,
        "NOVA  /  AX16      •      REV 0.1   →   REV 0.2      /      20 LAYERS",
        12,
        mint,
        "bold",
        mono,
    )
    txt(0.038, 0.851, "All 332 high-speed vias have a nearby return", 22, ink, "bold")
    ret = rev["return_path"]
    txt(
        0.04,
        0.785,
        f'{q["missing_return_vias"]["rev01"]} → {ret["beyond_limit"]} beyond 1.2 mm     /     {ret["added_return_vias"]} new GND vias across six planes     /     {ret["worst_via"]["distance_mm"]:.3f} mm max',
        12,
        muted,
    )
    ax = fig.add_axes([0.664, 0.731, 0.313, 0.265])
    ax.imshow(plt.imread(FIG / "render_top_3d_rev02.png"))
    ax.set_axis_off()
    rows = [
        ("RX14   /   16 GHz", "il_16ghz_db", "dB", 2, "Insertion loss"),
        ("32 GT/s   /   EQ", "equalized_eye_height_mv", "mV", 1, "Eye height"),
        ("60 A   /   85 °C", "core_drop_85C_mV", "mV", 2, "Core drop   •   25.5 mV budget"),
        ("20L   /   MIRROR", "max_mirror_delta_pp", "pp", 3, "Max. copper coverage gap"),
    ]
    for i, (title, k, unit, n, label) in enumerate(rows):
        x = 0.04 + i * 0.233
        panel(x, 0.55, 0.217, 0.167)
        txt(x + 0.013, 0.684, title, 10.5, muted, "bold", mono)
        txt(x + 0.013, 0.634, f'{q[k]["rev01"]:.{n}f} →', 16, coral, "bold")
        txt(x + 0.105, 0.634, f'{q[k]["rev02"]:.{n}f} {unit}', 15, mint, "bold")
        txt(x + 0.013, 0.581, label, 10, muted)
    for j, (heading, k, units) in enumerate(
        [
            ("RX14   /   TDR median", "tdr_median_ohm", "Ω"),
            ("Core PDN   /   peak |Z|", "pdn_peak_10k_30M_mohm", "mΩ"),
        ]
    ):
        x = 0.04 + j * 0.466
        panel(x, 0.142, 0.45, 0.366)
        txt(x + 0.016, 0.469, heading, 13.5, ink, "bold")
        txt(
            x + 0.43,
            0.469,
            f'{q[k]["rev01"]:.2f}  →  {q[k]["rev02"]:.2f} {units}',
            13.5,
            mint,
            "bold",
            mono,
            "right",
        )
        ax = fig.add_axes([x + 0.043, 0.218, 0.38, 0.204], facecolor=card)
        ax.tick_params(labelsize=10, colors=muted, length=0, pad=6)
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.grid(True, color=grid, lw=0.7)
        if j == 0:
            ax.axhspan(76.5, 93.5, color=mint, alpha=0.06)
            ax.axhline(85, color=gold, ls="--", lw=1)
            ax.set(
                xlim=(0, 1100), ylim=(35, 105), xticks=[0, 200, 400, 600, 800, 1000], yticks=[40, 60, 85, 100]
            )
            for (t, z), c in zip(tdrs, [coral, mint]):
                ax.plot(t, z, color=c, lw=2)
            txt(x + 0.043, 0.166, "Time (ps)    /    15 ps rise    /    median over 200–700 ps", 10, muted)
        else:
            ax.set_xscale("log")
            ax.set(xlim=(1e4, 30e6), ylim=(0, 12.5), yticks=[0, 2.55, 6, 9, 12])
            ax.set_yticklabels(["0", "2.55", "6", "9", "12"])
            ax.set_xticks([1e4, 1e5, 1e6, 1e7, 3e7], ["10k", "100k", "1M", "10M", "30M"])
            ax.axhline(2.55, color=gold, ls="--", lw=1)
            for (f, z), c in zip(curves, [coral, mint]):
                ax.plot(f, z, color=c, lw=2)
            txt(x + 0.043, 0.166, "Frequency (Hz)    /    17 local capacitors    /    80 bulk", 10, muted)
    txt(0.04, 0.092, "━  REV 0.1", 11, coral, "bold", mono)
    txt(0.15, 0.092, "━  REV 0.2", 11, mint, "bold", mono)
    txt(0.26, 0.092, "┄  TARGET", 11, gold, "bold", mono)
    txt(
        0.956,
        0.092,
        "KiCad DRC   /   raw + refilled     •     0 errors     0 warnings     0 open connections",
        10.6,
        ink,
        "bold",
        align="right",
    )
    txt(
        0.04,
        0.042,
        "CAD + MODEL RESULTS     /     Power targets remain open. No hardware sign-off.",
        10.5,
        muted,
        "normal",
        mono,
    )
    txt(0.956, 0.042, "SHA256   " + rev["board_sha256"][:16], 10, muted, "normal", mono, "right")
    fig.savefig(FIG / "rev01_vs_rev02_compare.png", dpi=240, facecolor=bg)
    plt.close(fig)


def changelog(report):
    before, r = report["rev01"], report["rev02"]
    q, ret = report["summary"], r["return_path"]
    ac = r["ac_pdn"]
    gaps = ret["min_stitch_clearance_mm"]

    def row(label, key, digits=3):
        a = q[key]
        return f'| {label} | {a["rev01"]:.{digits}f} | {a["rev02"]:.{digits}f} | {a["change"]:+.{digits}f} |'

    table = "\n".join(
        [
            row("超距高速孔 / HS vias beyond 1.2 mm", "missing_return_vias", 0),
            row("最大回流距离 / Max return distance (mm)", "max_return_mm", 5),
            row("RX14 TDR 中位值 / median (Ω)", "tdr_median_ohm"),
            row("RX14 TDR 最低 / minimum (Ω)", "tdr_min_ohm"),
            row("RX14 TDR 最高 / maximum (Ω)", "tdr_max_ohm"),
            row("RX14 16 GHz 插损 / insertion loss (dB)", "il_16ghz_db", 4),
            row("TX15 最差通道 / worst lane IL (dB)", "worst_lane_il_db", 4),
            row("RX14 16 GHz Sdd11 (dB)", "sdd11_16ghz_db"),
            row("32 GT/s 原始眼高 / raw eye (mV)", "raw_eye_height_mv"),
            row("均衡眼高 / equalized eye (mV)", "equalized_eye_height_mv"),
            row("均衡眼宽 / equalized width (UI)", "equalized_eye_width_ui", 6),
            row("均衡最差码型界 / EQ worst-pattern bound (mV)", "equalized_eye_worst_pattern_mv"),
            row("In3 60 A · 85 °C 最大压降 / core drop (mV)", "core_drop_85C_mV"),
            row("In7 8 A · 85 °C 最大压降 / DDR drop (mV)", "ddr_drop_85C_mV"),
            row("10 kHz–30 MHz 核心峰值 / peak impedance (mΩ)", "pdn_peak_10k_30M_mohm", 5),
            row("镜像残铜率最大差 / max coverage delta (pp)", "max_mirror_delta_pp", 5),
            row("过孔 / vias", "via_count", 0),
            row("总钻孔 / drill hits", "drill_hits", 0),
            row("最大厚径比 / max aspect ratio", "aspect_ratio"),
        ]
    )
    cu = "\n".join(
        f'| {k} | {a["thickness_um"]} | {before["dfm"]["layers"][k]["copper_pct"]:.5f} | {a["copper_pct"]:.5f} |'
        for k, a in r["dfm"]["layers"].items()
    )
    sections = r["channel"]["serial_pair_sections"]
    z_ranges = []
    for family in ("PCIE", "QSFP"):
        z = [a["z_diff_ohm"] for n, rows in sections.items() for a in rows if n.startswith(family)]
        z_ranges.append(f"{min(z):.2f}–{max(z):.2f} Ω")
    text = f"""# NOVA AX16 · Rev 0.2 改版记录 / Engineering change log

**工程评审版，暂停制造、装配与上电。** 双轮 DRC 通过。核心压降和交流阻抗仍超预算，器件球图、原理图、电热和反灌保护尚未签核。

**Engineering review only. Hold fabrication, assembly and power-up.** Both DRC passes are clean. Core drop and AC impedance exceed the assumed limits. Pin maps, schematic parity, power, cooling and reverse-current behavior need validation.

[PCB](../hardware/pcie_accel_20l_rev02.kicad_pcb) · [Project](../hardware/pcie_accel_20l_rev02.kicad_pro) · [Rules](../hardware/pcie_accel_20l_rev02.kicad_dru) · [JSON](../audit/rev02_comparison.json) · [CAM](../releases/rev02/manufacturing/) · [Top](figures/render_top_3d_rev02.png) · [Bottom](figures/render_bottom_3d_rev02.png)

![Rev 0.1 and 0.2 numerical comparison](figures/rev01_vs_rev02_compare.png)

## 实板文件对照 / CAD and model comparison

Rev 0.1 使用冻结审计的板内标称低损耗 FR-4 与实际标值。Rev 0.2 重新读取走线、钻孔、叠层、焊盘和 KiCad 填铜。距离和 DRC 来自 CAD，SI、PI 和眼图均为模型值。

The baseline uses the frozen board_nominal channel and fitted capacitor mix. The revised run reads actual board geometry. The A0 hypothetical FR-4 and uniform-width backdrilled cases are excluded. No bench data were collected.

| 指标 / Metric | Rev 0.1 | Rev 0.2 | Δ |
|---|---:|---:|---:|
{table}

## ER-004 · 回流 / Return paths

87 个新增贯穿地孔覆盖 139 个原超距点，逐孔核实与 In1、5、9、10、14、18 六层连续地铜相接。136 个在 0.85 mm 内，137 个在 1.0 mm 内。受局部走线限制，PCIE_TX01_N 与 PCIE_RX02_P 各为 1.17047 mm。332 个高速孔全部通过 1.2 mm 筛查，其中跨参考面超距从 124 降至 0。逐点记录见 JSON 的 rev02.return_path.original_outliers。

A 25 µm placement grid screened existing pads, via lands and tracks on all layers. One return may serve several launches. Minimum new-stitch edge clearances are {gaps["bore_to_bore"]:.4f} mm bore to bore, {gaps["bore_to_track"]:.4f} mm bore to track and {gaps["land_to_pad"]:.4f} mm land to pad. The finite-width scan still finds {ret["bga_corridor_regions"]} BGA corridor regions. Proximity alone cannot prove field continuity.

## ER-002 · 叠层与通道 / Stack and channel

板厚保留 1.60 mm。四层 70 µm 铜增加 208 µm，重新分配介质厚度。外侧两层介质 76 µm，中心 42 µm，其余 16 层各 52 µm。内层信号铜 12 µm，六层地铜 18 µm，外铜 35 µm。19 层介质标注 Megtron 6 R-5775(N)，Dk 3.34、Df 0.0037。需板厂核实玻纤布、含胶量、填隙、压合厚度和铜粗糙度。

| 走线 / Class | F & B (µm) | Inner (µm) | 代表截面 / Representative sections |
|---|---:|---:|---|
| PCIe data + REFCLK | 194 | 60 | RX14 F.Cu 85.06 Ω · In13 85.10 Ω |
| QSFP28 + 125/156 MHz clocks | 146 | 42 | QSFP1_RX1 F.Cu 99.90 Ω · In13 99.55 Ω |
| DDR5 incl. DQ / DQS / CA | 200 | 68 | 40 Ω single-ended / 80 Ω pair design assumption |

With 52 µm gaps, a uniform 89 µm stripline would miss the target. The A0 finite-volume solver gives {z_ranges[0]} for PCIe and {z_ranges[1]} for QSFP at dominant pitches. The 332 signal holes use 0.20 mm bores in existing 0.50 mm lands. The six GND planes have 0.10 mm clearance and 0.09 mm minimum webs. The four 70 µm planes use 0.15 mm for both. This preserves ground between 0.8 mm-pitch launches.

通道沿用原 15 ps 阶跃，200–700 ps 取中位值，0–1100 ps 取极值。TDR 局部超出 85 Ω ±10%，仍需试片与实测。32 GT/s 眼图使用同一 PRBS15、噪声种子和均衡设置。信号过孔未背钻。

The channel uses [Panasonic material data]({si.M6_SOURCE}) at 13 GHz with assumed 0.4 µm Rq. Each trace uses its extracted width. The open-stub via approximation averages log diameter ratios over six 0.70 mm and four 0.80 mm antipads. Fills and return vias are screened separately. Connector, package, etched sidewalls and mask effects require further analysis.

## ER-003 · 两路理想二极管 / Dual ideal diodes

| 入口 / Inlet | 输入铜网 / Source | 控制器 / Controller | N-MOSFET | VCAP / CIN / COUT | 输出 / Drain |
|---|---|---|---|---|---|
| J1 A2 A3 B1 B2 B3 | +12V_SLOT | U15 | Q1 | C411 / C413 / C415 | +12V |
| J5 1–3 | +12V_AUX | U16 | Q2 | C412 / C414 / C416 | +12V |

按入口就近放置两组保护电路。EN 接本路 ANODE，GATE 独立，100 nF 0603 电荷泵电容跨接 VCAP 与 ANODE，输入和输出各 100 nF，选型需复核耐压与直流偏置。MOSFET 源极接输入，漏极与散热焊盘接 In16 主干。铜连接图核验七个独立网络各自连通，两路输入间无直通铜路。

- [TI LM74700QDBVRQ1](https://www.ti.com/lit/ds/symlink/lm74700-q1.pdf) · SOT-23-6 DBV · [LCSC C2941042](https://www.lcsc.com/product-detail/ORing-Controllers_TI-LM74700QDBVRQ1_C2941042.html)
- [TI CSD17577Q3A](https://www.ti.com/lit/ds/symlink/csd17577q3a.pdf#page=9) · 3.3 mm VSON · [LCSC C201632](https://www.lcsc.com/product-detail/C201632.html)

The copper graph joins intersecting pads, traces, pours and plated barrels, keeping transistor terminals separate. Check the proposed lands, paste and VIPPO with assembly engineering. Always-enabled ORing has no active current allocation, source qualification or inrush limit. Verify reverse leakage, dropout, unequal sources, thermal rise, overload and insertion transients on a controlled prototype before closing ER-003.

## ER-005 / ER-009 · 核心供电 / Core power

In3、In7、In12、In16 镜像升级至 70 µm。C108、C111、C113、C115、C120 保持原 0402 焊盘，改为 1 µF。局部 100 nF / 220 nF / 1 µF 由 10 / 7 / 0 变为 8 / 4 / 5，沿用冻结优化方案，80 个大容量位不动。

The 0.30 mm FEM mesh uses the refilled positive planes, with a 0.48 mm convergence check. The model excludes ground, barrels, contacts and package. Core loss at 85 °C is {r["ir_drop"]["In3.Cu"]["cases"]["70um_85C"]["plane_loss_W"]:.3f} W. Peak impedance occurs at {ac["peak_frequency_Hz"]/1e6:.2f} MHz on the 3,001-point sweep. The fitted mix is reported above. A fresh 136-combination search predicts {ac["search"]["after_max_mohm"]:.3f} mΩ for 10 / 4 / 3, an unimplemented alternative. Validate regulator dynamics, MLCC bias, Kelvin drop and load steps. Both 25.5 mV and 2.55 mΩ targets remain open.

## ER-007 · 制造 / Fabrication

板面和图框统一 REV 0.2 与 20° PCIe CEM Bevel。斜面为名义标注，Gerber 平面轮廓不能定义切深。须回签连接器、硬金、双面切深、公差与残厚。原 45° 记录只适用于历史冲突追溯。

KiCad 10.0.6 [raw DRC](../releases/rev02/manufacturing/drc_raw.json) and [refill DRC](../releases/rev02/manufacturing/drc_refilled.json) report zero errors, warnings, exclusions and opens. The five original default ignored checks remain. No schematic is available. The project requires 42 µm minimum trace width, 100 µm minimum copper clearance, 170 µm hole-to-copper clearance and 250 µm hole spacing. Custom rules retain 200 µm spacing outside pours and small ground stitches, with 146 µm minimum surface traces. Obtain fabrication approval for these features, 75 µm stitch annuli, 8:1 PTH, 2 oz etching and planar filled/capped vias.

交付 27 张 Gerber、1 份作业文件、2,129 个金属化孔及 4 个非金属化孔。IPC-2581C 已解析，核对 20 铜层、408 个封装、2,091 个过孔和 42 个元件孔。外部 EDA 导入、翘曲与装配验证尚未进行。光追使用 KiCad 库的阻容和新增器件模型，未配模型的原板器件显示焊盘。

| Layer | Rev 0.2 Cu (µm) | Rev 0.1 coverage (%) | Rev 0.2 coverage (%) |
|---|---:|---:|---:|
{cu}

## 复现 / Reproduce

独立制造包位于 [releases/rev02/manufacturing](../releases/rev02/manufacturing/)，manufacturing/rev02 为仓库内相对符号链接。原测试要求原制造目录内每份文件均在冻结清单中。新包的逐文件 SHA-256 见 rev02.manufacturing.artifacts。

The frozen A0 manifest covers its entire manufacturing tree. The new package has a separate manifest and a relative directory symlink at manufacturing/rev02. Preserve symlinks on checkout or open the release directory directly.

Keep the PCB, project and custom rules together. Run from the repository root with requirements.txt, KiCad 10.0.6 and its 3D libraries. The build reads frozen inputs and writes Rev 0.2 files only.

~~~sh
python3 sim/apply_rev02_fixes.py --export
python3 sim/eval_rev02_compare.py
python3 -m pytest -v
~~~

- Rev 0.1 SHA-256  `{before["board_sha256"]}`
- Rev 0.2 SHA-256  `{r["board_sha256"]}`

[原始问题与关闭标准 / Remaining release gates](ERRATA.md) · [Frozen audit](../audit/audit_report.json)
"""
    (ROOT / "docs/REV02_CHANGELOG.md").write_text(text)


if __name__ == "__main__":
    result, t, z = compare()
    poster(result, t, z)
    changelog(result)
