#!/usr/bin/env python3
"""Build AX16 Rev 0.2 from the immutable Rev 0.1 file. KiCad 10, Python 3.9+.
The temporary native KiCad file supplies the refreshed fill cache by zone UUID.
Keep A0's compact layout/order for the path-sensitive SI reader.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

import numpy as np
import shapely as sh
from scipy.spatial import cKDTree
import dfm_copper_balance as dfm
from si_channel_audit import HS

ROOT = Path(__file__).resolve().parents[1]
A0 = ROOT / "hardware/pcie_accel_20l.kicad_pcb"
PCB = A0.with_name("pcie_accel_20l_rev02.kicad_pcb")
MFG = ROOT / "manufacturing/rev02"
CLI = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
SLOT, AUX, GND, BUS = "+12V_SLOT", "+12V_AUX", "GND", "+12V"
NET = {
    GND: 1,
    BUS: 5,
    SLOT: 259,
    AUX: 260,
    "GATE_SLOT": 261,
    "VCAP_SLOT": 262,
    "GATE_AUX": 263,
    "VCAP_AUX": 264,
}


def uid(key):
    return f'(uuid "{uuid.uuid5(uuid.NAMESPACE_URL, "nova-ax16/rev02/"+key)}")'


def pt(p):
    return " ".join(f"{x:.6f}".rstrip("0").rstrip(".") for x in p)


def via(pos, net, land=0.5, drill=0.3):
    data = f'(at {pt(pos)}) (size {land}) (drill {drill}) (layers "F.Cu" "B.Cu") (net {NET[net]})'
    return f"\t(via {data} {uid(data)})"


def pour(net, layer, points):
    xy = " ".join(f"(xy {pt(p)})" for p in points)
    return (
        f'\t(zone (net {NET[net]}) (net_name "{net}") (layer "{layer}") '
        f"(hatch edge 0.5) (priority 5) (connect_pads yes (clearance 0.21)) "
        f"(min_thickness 0.2) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3)) "
        f"(polygon (pts {xy})) {uid(net+layer+xy)} (filled_areas_thickness no)"
    )


def branch(slot):
    """Same electrical cell at the two inlets. Local coordinates are top view
    of Q3A with source left. Rotate 180 degrees for F, reflect X for B.
    U pin order per TI SNOSD17G DBV. Q lands per SLPS515A p.9.
    """
    if slot:
        side, origin, sy, source, tag, index = "F", (45.85, 54.4), -1, SLOT, "SLOT", 1
    else:
        side, origin, sy, source, tag, index = "B", (140.5, 12.95), 1, AUX, "AUX", 2
    gate, pump = "GATE_" + tag, "VCAP_" + tag
    cu = side + ".Cu"
    items, zones = [], []

    def loc(x, y):
        return origin[0] - x, origin[1] + sy * y

    def route(net, width, *path):
        for a, b in zip(path, path[1:]):
            data = (
                f"(start {pt(loc(*a))}) (end {pt(loc(*b))}) (width {width}) "
                f'(layer "{cu}") (net {NET[net]})'
            )
            items.append(f"\t(segment {data} {uid(data)})")

    def component(ref, value, package, center, pads, model, angle=180, lcsc=None):
        # Each pad tuple uses absolute cell coordinates. Paste-only windows
        # subdivide the exposed drain to control solder volume over VIPPO.
        x, y = center
        props = {"Reference": ref, "Value": value}
        if lcsc:
            props["LCSC"] = lcsc
        lines = [f'\t(footprint "{package}" (layer "{cu}") (at {pt(loc(x,y))}) (attr smd) {uid(ref)}']
        for k, v in props.items():
            lines.append(
                f'\t\t(property "{k}" "{v}" (at 0 0) (layer "{side}.Fab") (hide yes) '
                f"(effects (font (size 0.8 0.8) (thickness 0.12))) {uid(ref+k)})"
            )
        for i, (num, px, py, w, h, net) in enumerate(pads):
            layers = [side + ".Cu", side + ".Mask"] if net else []
            if num != 9:
                layers.append(side + ".Paste")
            ls = " ".join(f'"{s}"' for s in layers)
            n = f' (net {NET[net]} "{net}")' if net else ""
            lines.append(
                f'\t\t(pad "{num}" smd rect (at {pt((x-px,sy*(py-y)))}) '
                f'(size {w} {h}) (layers {ls}){n} {uid(ref+"pad"+str(i))})'
            )
        lines.append(
            '\t\t(model "$' + "{KICAD10_3DMODEL_DIR}/" + model + '.step" '
            f"(offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 {angle}))))"
        )
        items.append("\n".join(lines))

    def cap(ref, net1, net2, p1, p2):
        vertical = p1[0] == p2[0]
        size = (0.95, 0.85) if vertical else (0.85, 0.95)
        center = tuple((a + b) / 2 for a, b in zip(p1, p2))
        component(
            ref,
            "100n_0603",
            "C_0603_1608Metric",
            center,
            [(1, *p1, *size, net1), (2, *p2, *size, net2)],
            "Capacitor_SMD.3dshapes/C_0603_1608Metric",
            90 if vertical else 0,
        )

    u = [
        (i + 1, -5.75 if i < 3 else -3.15, y, 1.05, 0.55, n)
        for i, (y, n) in enumerate(
            zip([-0.09, 0.86, 1.81, 1.81, 0.86, -0.09], [pump, GND, source, BUS, gate, source])
        )
    ]
    component(
        "U" + str(14 + index),
        "LM74700QDBVRQ1",
        "SOT-23-6_DBV",
        (-4.45, 0.86),
        u,
        "Package_TO_SOT_SMD.3dshapes/SOT-23-6",
        lcsc="C2941042",
    )
    fet = [(9, 0.3275, 0, 1.775, 2.45, BUS)]
    for i, y in enumerate([-0.975, -0.325, 0.325, 0.975]):
        fet += [(i + 1, -1.55, y, 0.60, 0.30, gate if i == 3 else source), (8 - i, 1.53, y, 0.64, 0.30, BUS)]
    fet += [("", x, y, 0.705, 1.125, None) for x in (-0.207, 0.698) for y in (-0.61, 0.61)]
    component(
        "Q" + str(index),
        "CSD17577Q3A",
        "VSON8_Q3A_3.3x3.3_P0.65",
        (0, 0),
        fet,
        "Package_SON.3dshapes/VSON-8_3.3x3.3mm_P0.65mm_NexFET",
        lcsc="C201632",
    )
    cap("C" + str(410 + index), pump, source, (-5.275, -1.65), (-3.625, -1.65))
    cin_y = 0.86 if slot else -0.05
    cap("C" + str(412 + index), GND, source, (-7.25, cin_y), (-7.25, cin_y + 1.65))
    route(pump, 0.25, (-5.75, -0.09), (-5.75, -1.175), (-5.275, -1.65))
    route(source, 0.25, (-3.625, -1.65), (-3.15, -1.175), (-3.15, -0.09))
    if not slot:
        route(GND, 0.35, (-7.25, cin_y), (-7.25, 0.10), (-6.49, 0.86), (-5.75, 0.86))
    else:
        route(GND, 0.35, (-7.25, cin_y), (-5.75, 0.86))
    items.append(via(loc(-7.25, cin_y), GND))
    route(
        source,
        0.25,
        (-7.25, cin_y + 1.65),
        (-6.55, 1.81),
        (-5.75, 1.81),
        (-4.45, 1.81),
        (-4.45, 0.41),
        (-3.95, -0.09),
        (-3.15, -0.09),
        (-2.55, -0.09),
        (-2.315, -0.325),
        (-1.55, -0.325),
    )
    route(gate, 0.22, (-3.15, 0.86), (-2.4, 0.86), (-2.285, 0.975), (-1.55, 0.975))
    route(BUS, 0.25, (-3.15, 1.81), (-0.75, 1.81), (0, 1.06))
    for x in (0.10, 0.95):
        for y in [-0.05, 0.80] if slot else [-0.85, 0, 0.85]:
            items.append(via(loc(x, y), BUS))
    if slot:
        cap("C415", BUS, GND, (3.0, 0.1), (4.65, 0.1))
        items.append(via(loc(4.65, 0.1), GND))
        route(BUS, 0.55, (3.0, 0.1), (0.95, 0.1))
        outline = [
            (46.9, 53.84),
            (48.55, 53.84),
            (48.55, 57),
            (48.12, 57.43),
            (48.12, 62.05),
            (46.24, 62.05),
            (46.24, 57.3),
            (46.9, 56.64),
        ]
    else:
        cap("C416", BUS, GND, (-0.85, 2.65), (0.8, 2.65))
        items.append(via(loc(0.8, 2.65), GND))
        route(BUS, 0.4, (-0.85, 2.65), (-0.85, 1.81))
        outline = [
            (139.15, 2.55),
            (152.8, 2.55),
            (152.8, 6.55),
            (149.2, 6.55),
            (149.2, 10.5),
            (143.2, 10.5),
            (143.2, 13.50),
            (141.57, 13.50),
            (141.57, 11.0),
            (139.15, 11.0),
        ]
    zones.append(pour(source, cu, outline))
    return items, zones


def width(net, layer):
    # Microstrip / stripline, mm. See eval_rev02_compare for section solving.
    outer = layer in ("F.Cu", "B.Cu")
    if net.startswith("PCIE_"):
        return 0.194 if outer else 0.060
    if net.startswith("DDR5_"):
        return 0.200 if outer else 0.068
    return 0.146 if outer else 0.042


def stitch(board):
    # Search the actual 3D through-hole projection over ALL signal layers.
    # Preserve even same-net pads and existing tracks. All new return holes
    # are 0.20 mm PTH with 75 um nominal rings. Add 3 um search margin.
    report = json.loads((ROOT / "audit/si_metrics.json").read_text())
    assert report["board_sha256"] == dfm.DIGEST
    rows = [a for a in report["return_path"]["vias"] if a["beyond_limit"]]
    points = np.array([(r["x"], r["y"]) for r in rows])
    assert len(points) == 139
    old = {(v.net, *v.pos) for v in board.vias}
    assert all((r["net"], r["x"], r["y"]) in old for r in rows)
    shapes = [p.copper() for p in board.pads + board.vias]
    for layer, tracks in board.tracks.items():
        for a, b, w, n in tracks:
            if HS.fullmatch(n):
                w = width(n, layer)
            shapes.append(sh.LineString([a, b]).buffer(w / 2, quad_segs=32))
    index = sh.STRtree(shapes)
    s = np.arange(-48, 49) * 0.025
    offsets = np.stack(np.meshgrid(s, s), axis=-1).reshape(-1, 2)
    radius = np.linalg.norm(offsets, axis=1)
    offsets = offsets[(radius > 0.50) & (radius <= 1.200001)]
    candidates = []
    for p in points:
        around = index.query(sh.Point(p), predicate="dwithin", distance=1.60)
        blocked = sh.union_all(sh.buffer(index.geometries[around], 0.278, quad_segs=24))
        sh.prepare(blocked)
        trial = (offsets + p).round(5)
        valid = trial[~sh.contains_xy(blocked, *trial.T)]
        candidates.extend(valid)
    # Prefer one shared return within 1 mm of both legs. Cover constrained
    # sites first. Minimize the number of new power-plane apertures.
    cand = np.unique(candidates, axis=0)
    tree = cKDTree(cand)
    avail = np.ones(len(cand), dtype=bool)
    unserved = set(range(len(points)))
    placed = []
    while unserved:
        groups = {
            i: np.array(tree.query_ball_point(points[i], 1.200001), dtype=int) for i in sorted(unserved)
        }
        groups = {i: ids[avail[ids]] for i, ids in groups.items()}
        i = min(groups, key=lambda j: len(groups[j]))
        ids = groups[i]
        if not len(ids):
            print("No site", rows[i])
            unserved.remove(i)
            continue
        todo = sorted(unserved)
        dist = np.linalg.norm(cand[ids, None, :] - points[todo], axis=2)
        gain = np.where(dist <= 1.0, 3.0 - dist, np.where(dist <= 1.200001, 0.05, 0.0)).sum(axis=1)
        own = dist[:, todo.index(i)]
        gain[own > max(1.0, own.min() + 0.001)] = -1
        best = int(np.argmax(gain))
        p = cand[ids[best]]
        placed.append(via(p, GND, 0.35, 0.2))
        avail[tree.query_ball_point(p, 0.50)] = False
        unserved.difference_update(j for j, d in zip(todo, dist[best]) if d <= 1.000001 or j == i)
    print("New return vias", len(placed))
    return placed


def rebuild():
    board = dfm.Board()  # refuses an unrecognized A0 SHA-256
    front, *zones = A0.read_text().split("\t(zone ")
    zone_headers = ["\t(zone " + z.splitlines()[0] for z in zones]
    for i, line in enumerate(zone_headers):
        if '(net_name "+12V") (layer "F.Cu")' in line and "(priority 2)" in line:
            line = line.replace('(net 5) (net_name "+12V")', '(net 260) (net_name "+12V_AUX")')
        if '(net_name "GND") (layer "In' in line:
            # Leave ground webs between 0.5 lands at 0.8 pitch.
            line = line.replace("(clearance 0.21)", "(clearance 0.1)").replace(
                "(min_thickness 0.2)", "(min_thickness 0.09)"
            )
        elif '(layer "In' in line:
            line = line.replace("(clearance 0.21)", "(clearance 0.15)").replace(
                "(min_thickness 0.2)", "(min_thickness 0.15)"
            )
        zone_headers[i] = line
    front = (
        front.replace('(rev "A0")', '(rev "REV 0.2")')
        .replace("(at 138.8 17 90)", "(at 138.05 17 90)")
        .replace("(end 127 57.68)", "(end 102 57.68)")
        .replace("COMPUTE    /    A0", "COMPUTE / REV 0.2")
        .replace("NOVA    /    REV A0", "NOVA  /  REV 0.2")
        .replace("20 deg bevel", "20° PCIe CEM Bevel")
        .replace("20 degree bevel", "20° PCIe CEM Bevel")
        .replace(
            "20L   1.60 mm   Cu 12/18/35 um   HS 0.20   space 0.20   PTH 0.30 / 0.50",
            "20L  1.60 mm  Megtron 6  Cu 12/18/35/70 um  min track 42 um  PTH 0.20/0.30",
        )
        .replace("Low loss FR4", "Megtron 6 R-5775(N)")
        .replace("(epsilon_r 3.5) (loss_tangent 0.004)", "(epsilon_r 3.34) (loss_tangent 0.0037)")
    )
    for i in (3, 7, 12, 16):
        key = f'(layer "In{i}.Cu" (type "copper") (thickness '
        front = front.replace(key + "0.018)", key + "0.07)")
    for i in range(1, 20):
        gap = 0.076 if i in (1, 19) else 0.042 if i == 10 else 0.052
        front = re.sub(rf'(\(layer "dielectric {i}" .*?\(thickness )[\d.]+', rf"\g<1>{gap}", front)
    # Preserve the original pad geometry and alternate the new 1 uF sites.
    new_values = {"C108", "C111", "C113", "C115", "C120"}

    def edit(m):
        f = m[0]
        ref = re.search(r'property "Reference" "(.*?)"', f)[1]
        if ref in ("J1", "J5"):
            n = SLOT if ref == "J1" else AUX
            return f.replace('(net 5 "+12V")', f'(net {NET[n]} "{n}")')
        if ref in new_values:
            assert board.parts[ref].value in ("100n_0402", "220n_0402")
            assert {p.net for p in board.parts[ref].pads} == {GND, dfm.CORE}
            f = f.replace(board.parts[ref].value, "1u_0402")
        if ref.startswith(("C", "R")):
            part = board.parts[ref]
            size = part.value.split("_")[1]
            metric = {"0402": "1005", "0603": "1608", "0805": "2012"}[size]
            lib = "Capacitor" if ref.startswith("C") else "Resistor"
            angle = 90 if part.pads[0].pos[0] == part.pads[1].pos[0] else 0
            model = f"{lib}_SMD.3dshapes/{ref[0]}_{size}_{metric}Metric"
            f = (
                f.rstrip()[:-1] + '\n\t\t(model "${KICAD10_3DMODEL_DIR}/' + model + '.step" '
                f"(offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 {angle}))))\n"
            )
        return f

    front = re.sub(r"(?ms)^\t\(footprint .*?(?=^\t\()", edit, front)

    def reroute(m):
        line, net = m[0], board.nets[m[2]]
        if net == BUS and float(line.split()[2]) < 50:
            return line.replace("(net 5)", "(net 259)")
        if HS.fullmatch(net):
            return line.replace("(width 0.2)", f"(width {width(net,m[1])})")
        return line

    front = re.sub(r'\(segment .*?\(layer "(.*?)"\) \(net (\d+)\)', reroute, front)
    front = re.sub(r"(\(via \(at 4[67].65 61.65\).*?)\(net 5\)", r"\1(net 259)", front)

    # The 0.20 bore retains the original 0.50 lands and full PTH stubs.
    # This raises D/d in the tighter GND antipads without cutting the webs.
    def high_speed_bore(m):
        if HS.fullmatch(board.nets.get(m[1], "")):
            return m[0].replace("(drill 0.3)", "(drill 0.2)")
        return m[0]

    front = re.sub(r"\(via .*?\(net (\d+)\)", high_speed_bore, front)
    nets = "".join(f'\t(net {i} "{n}")\n' for n, i in NET.items() if i > 258)
    front = front.replace("\t(footprint ", nets + "\t(footprint ", 1)
    items = [
        f'\t(gr_text "20° PCIe CEM Bevel" (at 112 57.7 0) (layer "F.SilkS") '
        f'(effects (font (size 1 0.87) (thickness 0.15))) {uid("bevel")})'
    ]
    items += [
        f'\t(gr_text "U15  /  SLOT" (at 51 57.65 0) (layer "F.SilkS") '
        f'(effects (font (size 0.84 0.74) (thickness 0.13))) {uid("u15-label")})',
        f'\t(gr_text "U16  /  AUX" (at 144.5 19 0) (layer "B.SilkS") '
        f'(effects (font (size 0.84 0.74) (thickness 0.13)) (justify mirror)) {uid("u16-label")})',
    ]
    for slot in (True, False):
        cell, pours = branch(slot)
        items.extend(cell)
        zone_headers.extend(pours)
    items.extend(stitch(board))
    return front + "\n".join(items) + "\n", zone_headers


def project(pcb):
    # Separate project, no exclusions or severity overrides. Rev 0.1 has no
    # project and thus assumes KiCad's generic 200 um minimum trace width.
    pro = pcb.with_suffix(".kicad_pro")
    rules = dict(
        min_clearance=0.1,
        min_hole_clearance=0.17,
        min_hole_to_hole=0.25,
        min_track_width=0.042,
        min_through_hole_diameter=0.2,
        min_via_annular_width=0.075,
        min_via_diameter=0.35,
    )
    settings = dict(
        board=dict(design_settings=dict(rules=rules, drc_exclusions=[])),
        meta=dict(filename=pro.name, version=1),
        net_settings=dict(
            classes=[
                dict(
                    name="Default",
                    clearance=0.1,
                    track_width=0.2,
                    via_diameter=0.5,
                    via_drill=0.3,
                    priority=2147483647,
                )
            ],
            meta=dict(version=4),
            netclass_patterns=[],
        ),
    )
    pro.write_text(json.dumps(settings, indent=2) + "\n")
    # Keep 200 um clearance on ordinary routed copper. Each zone has a
    # separate copper-weight-dependent clearance in the PCB itself.
    pcb.with_suffix(".kicad_dru").write_text(
        """(version 1)
(rule "Routing outside ground stitches and pours"
  (condition "A.Type != 'Zone' && B.Type != 'Zone' && !(A.Type == 'Via' && A.NetName == 'GND' && A.Diameter == 0.35mm) && !(B.Type == 'Via' && B.NetName == 'GND' && B.Diameter == 0.35mm)")
  (constraint clearance (min 0.2mm)))
(rule "Surface routing"
  (layer outer)
  (constraint track_width (min 0.146mm)))
"""
    )


def cli(*args):
    subprocess.run([CLI, "pcb", *map(str, args)], check=True, cwd=ROOT)


def refill(front, headers):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / PCB.name
        project(path)
        path.write_text(front + "".join(line + ")\n" for line in headers) + ")\n")
        cli(
            "drc",
            "--format",
            "json",
            "--severity-all",
            "--refill-zones",
            "--save-board",
            "-o",
            path.with_suffix(".json"),
            path,
        )
        filled = {}
        for block in path.read_text().split("\n\t(zone\n")[1:]:
            zone = block.split("\n\t)")[0]
            k = re.search(r'\(uuid "([^"]+)"', zone)[1]
            if "\n\t\t(filled_polygon" not in zone:
                raise ValueError(f"Empty zone {k}")
            filled[k] = zone[zone.index("\n\t\t(filled_polygon") :]
        assert len(filled) == len(headers)
        for line in headers:
            k = re.search(r'\(uuid "([^"]+)"', line)[1]
            front += line + filled.pop(k) + "\n\t)\n"
        assert not filled
        project(PCB)
        PCB.write_text(front + ")\n")


def verify():
    # The A0 manufacturing tree is a frozen release. Publish the new release
    # independently and expose a stable, relative path next to the old one.
    package = ROOT / "releases/rev02/manufacturing"
    package.mkdir(exist_ok=True, parents=True)
    if not MFG.exists() and not MFG.is_symlink():
        MFG.symlink_to("../releases/rev02/manufacturing", target_is_directory=True)
    if MFG.resolve() != package.resolve():
        raise ValueError("Expected the Rev 0.2 release link, found a different manufacturing path")
    failed = []
    for case, flags in [("raw", []), ("refilled", ["--refill-zones"])]:
        out = MFG / f"drc_{case}.json"
        cli("drc", "--severity-all", "--format", "json", *flags, "-o", out, PCB)
        r = json.loads(out.read_text())
        if r["violations"] or r["unconnected_items"]:
            failed.append((case, Counter(v["type"] for v in r["violations"]), len(r["unconnected_items"])))
    if failed:
        raise RuntimeError(failed)
    print(PCB.name, sha256(PCB.read_bytes()).hexdigest())


def export():
    for name in ("gerbers", "drill", "ipc2581"):
        (MFG / name).mkdir(exist_ok=True)
    layers = (
        ["F.Cu"]
        + [f"In{i}.Cu" for i in range(1, 19)]
        + ["B.Cu", "F.Paste", "B.Paste", "F.Mask", "B.Mask", "F.Silkscreen", "B.Silkscreen", "Edge.Cuts"]
    )
    cli("export", "gerbers", "--no-protel-ext", "--layers", ",".join(layers), "-o", MFG / "gerbers", PCB)
    cli("export", "drill", "--excellon-separate-th", "-o", MFG / "drill", PCB)
    cli(
        "export",
        "ipc2581",
        "--version",
        "C",
        "--bom-col-dist-pn",
        "LCSC",
        "-o",
        MFG / "ipc2581" / (PCB.stem + ".xml"),
        PCB,
    )
    for side in ("top", "bottom"):
        cli(
            "render",
            "--side",
            side,
            "--width",
            3600,
            "--height",
            1800,
            "--quality",
            "high",
            "--use-board-stackup-colors",
            "--rotate",
            "18,3,3" if side == "bottom" else "-18,3,3",
            "--zoom",
            1.86,
            "-o",
            ROOT / f"docs/figures/render_{side}_3d_rev02.png",
            PCB,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export", action="store_true", help="Also export CAM and ray traces after both DRC runs"
    )
    args = parser.parse_args()
    refill(*rebuild())
    verify()
    if args.export:
        export()
