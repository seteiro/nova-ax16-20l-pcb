#!/usr/bin/env python3
"""Build Rev 0.6 in a private KiCad 10 project. No changes to shared library tables."""

import argparse
from collections import defaultdict
import json, math, re, shutil, subprocess, tempfile, uuid
from pathlib import Path

import numpy as np

from apply_rev02_fixes import pt, CLI, ROOT, cli
from apply_rev05_fixes import PCB as PREV, FP, digest
import apply_rev05_fixes as old
from dfm_copper_balance import parse, xy
import rev04_schematic as sch

PREV_SHA = "90b9ac7ad349201c67c77f478d86bf69ef9c7d37b8a5b1f6ec9ff36e76cb0536"
PROJECT = PREV.parent / "rev06"
PCB = PROJECT / "pcie_accel_20l_rev06.kicad_pcb"
SCH = PCB.with_suffix(".kicad_sch")
LIB = PROJECT / "schematics/rev06.pretty"
RELEASE = ROOT / "releases/rev06"
MFG = RELEASE / "manufacturing"
MECH = RELEASE / "mechanical"
MODELS = MECH / "envelopes"
FIG = ROOT / "docs/figures"
DATE = "2026-12-16T00:00:00"
DQ = "VDDQ_DDR5_1V1"
CORE = "VCCINT_0V85"
BUS = "+3V3"
GND = "GND"
NAMES = [
    "QSFP1_SCL",
    "QSFP1_SDA",
    "QSFP2_SCL",
    "QSFP2_SDA",
    "HOST_PERST_N",
    "VDDQ_EN",
    "VDDQ_PGOOD",
    "OR_SENSE",
    "DQ_SENSE",
    "OR_DELAY",
    "DQ_DELAY",
    "PWR_READY",
]


def uid(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "nova-ax16/rev06/" + str(key)))


def replace_pos(line, pos):
    return re.sub(r"\(at [^)]+\)", f"(at {pt(pos)})", line, count=1)


def seg(a, b, w, layer, net):
    name = f'(start {pt(a)}) (end {pt(b)}) (width {w:g}) (layer "{layer}") (net {net})'
    return f'\t(segment {name} (uuid "{uid(name)}"))'


def via(pos, net, dia=0.38, drill=0.2):
    name = f'(at {pt(pos)}) (size {dia:g}) (drill {drill:g}) (layers "F.Cu" "B.Cu") (net {net})'
    return f'\t(via {name} (uuid "{uid(name)}"))'


# Width trim in um for 0–19, 19–36, 36–65, 65–82, 82–100% of routed copper.
# Section sensitivities differ on buried lines. Split on actual cumulative length
# of each leg, including AC breakout. Avoid moving via launches or length tuning.
TRIM = {
    "PCIE_REFCLK_100M": [-24, -11, 3, 4, 5],
    "PCIE_RX00": [-22, -7, 5, 4, -1],
    "PCIE_RX01": [-25, -17, 2, 3, 4],
    "PCIE_RX02": [-26, -6, 2, 0, -3],
    "PCIE_RX03": [-16, -3, -2, 2, -2],
    "PCIE_RX04": [-22, -10, -1, -3, 6],
    "PCIE_RX05": [-24, -15, 0, 2, 6],
    "PCIE_RX06": [-19, -7, 3, -2, 1],
    "PCIE_RX07": [-26, -10, 0, 2, 2],
    "PCIE_RX08": [-22, 0, 2, 3, -18],
    "PCIE_RX09": [-23, -8, 4, 5, 1],
    "PCIE_RX10": [-23, -12, 4, 5, -12],
    "PCIE_RX11": [-16, 0, 4, -11, -16],
    "PCIE_RX12": [-17, -10, 6, 6, -6],
    "PCIE_RX13": [-17, 1, 4, -12, -16],
    "PCIE_RX14": [-18, 3, 4, -12, -17],
    "PCIE_RX15": [-18, -9, 6, 6, -9],
    "PCIE_TX00": [-26, -17, 1, 3, 3],
    "PCIE_TX01": [-25, -14, 0, 2, 3],
    "PCIE_TX02": [-15, -9, 2, -1, -3],
    "PCIE_TX03": [-22, -13, 0, 0, 5],
    "PCIE_TX04": [-24, -11, 0, -3, 6],
    "PCIE_TX05": [-11, -7, -2, -1, -3],
    "PCIE_TX06": [-25, -11, 1, 2, 0],
    "PCIE_TX07": [-24, -16, 1, 2, 3],
    "PCIE_TX08": [-19, -8, 3, 3, -2],
    "PCIE_TX09": [-18, -11, 3, 5, -17],
    "PCIE_TX10": [-20, -12, 4, 6, -16],
    "PCIE_TX11": [-17, -7, 6, 6, -10],
    "PCIE_TX12": [-17, 0, 4, -12, -16],
    "PCIE_TX13": [-17, 2, 4, -12, -16],
    "PCIE_TX14": [-18, -7, 6, 6, -11],
    "PCIE_TX15": [-18, 3, 4, -12, -17],
}


def track_data(line):
    p, q = [tuple(map(float, v.split())) for v in re.findall(r"\((?:start|end) ([^)]*)\)", line)]
    layer = re.search(r'\(layer "(.*?)"\)', line)[1]
    w = float(re.search(r"\(width ([^)]*)", line)[1])
    return p, q, w, layer


def tracks(lines, nets):
    pcs = defaultdict(list)
    routes = []
    for line in lines:
        net = int(re.search(r"\(net (\d+)", line)[1])
        n = nets[net]
        a, b, w, k = track_data(line)
        pair = n[:-2].replace("_AC", "")
        if pair in TRIM and n.endswith(("_P", "_N")):
            pcs[pair, n[-1]].append((n, a, b, k, net))
            continue
        if n.startswith("QSFP") and n.endswith(("_P", "_N")):
            # Relax the eight long QSFP necks with 45-degree knees.
            def shift(p):
                x, y = p
                if x > 72:
                    for mid in (31.8, 34.2):
                        if abs(abs(y - mid) - 0.107) < 1e-6:
                            return (x + (-0.055 if x < 76 else 0.055), mid + math.copysign(0.162, y - mid))
                return p

            if shift(a) != a or shift(b) != b:
                line = seg(shift(a), shift(b), w, k, net)
        if n in ("QSFP_SCL", "QSFP_SDA"):
            if k != "F.Cu":
                continue
            line = seg(a, b, w, k, 281 + 2 * (a[1] > 30) + (n == "QSFP_SDA"))
        if n == "PCIE_PERST_N":
            if k == "In17.Cu" and a[0] < 117:
                if b[0] > 117:
                    continue
            else:
                line = seg(a, b, w, k, 285)
        if n == "VCORE_PGOOD":
            if k == "In5.Cu" and a == (98.6, 39.4):
                continue
            if k == "In5.Cu" and a == (94.0, 34.82):
                routes.append(seg(a, (97.75, 38.57), 0.17, k, net))
                line = seg((97.75, 38.57), (97.75, 39.72), 0.17, k, net)
            if k == "In17.Cu" and a == (98.55, 39.8):
                continue
        routes.append(line)
    assert len(pcs) == 66
    for (pair, side), sections in pcs.items():
        sections.sort(key=lambda z: "_AC_" not in z[0])
        length = sum(math.dist(a, b) for n, a, b, k, net in sections)
        limits = [length * v for v in (0.19, 0.36, 0.65, 0.82, 1.001)]
        d = 0.0
        for n, a, b, k, net in sections:
            size = math.dist(a, b)
            i = 0
            x = a
            while d + i + 1e-7 < d + size:
                j = next(j for j, u in enumerate(limits) if u > d + i + 1e-7)
                t = min(size, limits[j] - d)
                y = b if t == size else tuple(p + (q - p) * t / size for p, q in zip(a, b))
                trim = TRIM[pair][j]
                w = round(0.106 + trim * 0.00072, 6) if k.startswith("In") else round(0.158 + trim * 0.001, 6)
                routes.append(seg(x, y, w, k, net))
                x = y
                i = t
            d += size
    return routes


def project(folder):
    folder.mkdir(parents=True, exist_ok=True)
    pro = PCB.with_suffix(".kicad_pro").name
    (folder / pro).write_text(PREV.with_suffix(".kicad_pro").read_text().replace("rev05", "rev06"))
    for name in ("fp-lib-table", "sym-lib-table"):
        (folder / name).write_text(
            (PREV.parent / name).read_text().replace("NOVA04", "rev06").replace("0.4", "0.6")
        )


def library(fp, lib):
    name = fp.split('"')[1].split(":")[1]
    side = re.search(r'\(layer "(.)\.Cu"', fp)[1]
    head, *body = fp.splitlines()
    attr = re.search(r"\(attr [^)]*\)", head)
    mod = (
        '(layer "F.Cu") '
        + (attr[0] if attr else "")
        + "\n"
        + "\n".join(v for v in body if not v.startswith("\t\t(property "))
    )
    mod = re.sub(r' \((?:uuid|net|pinfunction|pintype) (?:[^")]|"[^"]*")*\)', "", mod)
    if "Mount_M3" in name:
        cx, cy = xy(parse("(kicad_pcb " + fp + ")")[1])
        mod = re.sub(
            r"\(xy ([-.\d]+) ([-.\d]+)\)", lambda m: f"(xy {pt((float(m[1]) - cx, float(m[2]) - cy))})", mod
        )
    if side == "B":
        mod = mod.replace('"B.', '"F.')
        mod = re.sub(
            r"\((at|start|end|center|mid|xy) ([\d.-]+) ([\d.-]+)\)",
            lambda m: f"({m[1]} {m[2]} {-float(m[3]):g})",
            mod,
        )
    if name in lib and lib[name] != mod:
        key = name + "_" + digest_bytes(mod)[:8]
        fp = fp.replace("rev06:" + name + '"', "rev06:" + key + '"')
        name = key
    assert lib.setdefault(name, mod) == mod, name
    return fp


def digest_bytes(v):
    from hashlib import sha256

    return sha256(v.encode()).hexdigest()


def reroute(fp, pin, net, nets):
    return re.sub(
        r'(?m)(^\t\t\(pad "' + pin + r'" [^\n]*?)\(net \d+ "[^"]*"\)',
        lambda m: m[1] + f'(net {net} "{nets[net]}")',
        fp,
    )


def mechanical(fp, ref, nets):
    fp = fp.replace("NOVA04:rev05_", "rev06:rev06_").replace("/../releases/rev05/", "/../../releases/rev06/")
    x, y = xy(parse("(kicad_pcb " + fp + ")")[1])
    i = int(ref[1:])
    if ref.startswith("H"):
        # Board-local rule area, 3.53 mm radius, less than 5 um chord error.
        pts = " ".join(
            f"(xy {pt((x + 3.53 * math.cos(a), y + 3.53 * math.sin(a)))})" for a in np.arange(96) * math.pi / 48
        )
        fp = fp.replace("(end 2.5 0)", "(end 3.5 0)")
        fp = (
            fp[:-1]
            + f'\n\t\t(zone (net 0) (net_name "") (layers "*.Cu") (uuid "{uid(ref + "disc")}") (hatch edge 0.5) (connect_pads (clearance 0)) (min_thickness 0.1) (keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints not_allowed)) (fill (thermal_gap 0.3) (thermal_bridge_width 0.3)) (polygon (pts {pts}))))'
        )
    if ref in ("J2", "J3"):
        fp = fp.replace("9.05) (size 1.55", "9.5) (size 1.55").replace("(drill 1.0)", "(drill 1.05)")
        # Keep the complete annular land inside the closed contour, including
        # the two shoulders next to R12/R14. A rectangular step clips the ring.
        edge = []
        for sign in (1, -1):
            edge.append((-38.68 if sign == 1 else 5.48, sign * 9.58))
            for center in sorted([-35.5, -28.6, -16.3, -5.8, 1.9], reverse=sign == -1):
                theta = math.asin(0.08 / 0.84)
                for a in np.linspace(theta, math.pi - theta, 33):
                    edge.append((center - sign * 0.84 * math.cos(a), sign * (9.5 + 0.84 * math.sin(a))))
            edge.append((5.48 if sign == 1 else -38.68, sign * 9.58))
        contour = " ".join(f"(xy {pt(p)})" for p in edge)
        fp = re.sub(r"\(fp_poly \(pts .*?\) \(stroke", f"(fp_poly (pts {contour}) (stroke", fp)
        fp = reroute(fp, "11", 281 + (i - 2) * 2, nets)
        fp = reroute(fp, "12", 282 + (i - 2) * 2, nets)
    if ref in ("J1", "J4", "R7"):
        fp = reroute(fp, {"J1": "A11", "J4": "10", "R7": "1"}[ref], 285, nets)
    if ref == "R10":
        fp = reroute(fp, "1", 292, nets)
    if ref == "R20":
        fp = reroute(fp, "2", 1, nets)
    if ref == "U9":
        fp = reroute(fp, "5", 286, nets).replace('"VDDQ_Buck_12A_LGA"', '"VDDQ_12A_EN_LGA"')
    if ref.startswith("L"):
        # Keep a full 8 x 8 body envelope plus 80 um per side, including the
        # old 7.75 mm nominal model. Inductor selection remains on hold.
        fp = fp.replace("(start -3.95 -3.95) (end 3.95 3.95)", "(start -4.08 -4.08) (end 4.08 4.08)")
    if ref == "Q1":
        y += 0.25
    if ref == "R12":
        y += 0.16
        x -= 0.19
    if ref == "R14":
        y -= 0.16
        x -= 0.19
    if ref.startswith("C"):
        if i <= 32:
            x += 0.065 if i % 2 == 0 else -0.065
        if i in (103, 104, 105, 106):
            x += 0.06 * (i - 104.5)
        if i in (122, 123):
            y += 0.05 * (i - 121)
        if 124 <= i <= 159 and (i - 124) % 9 in (6, 7, 8):
            x += 0.05
        if i == 171:
            y += 0.065
            x += 0.085
        if i in (375, 400):
            x, y = 157.8, 55.2
        if i in (110, 112, 113, 114, 116):
            y += {110: -0.06, 112: 0.135, 113: 0.2, 114: 0.4, 116: 0.065}[i]
        if i == 417:
            x -= 0.065
        if i == 474:
            x += 0.145
        if 442 <= i <= 447:
            x += 0.135
        if i in (470, 471, 472):
            y += 0.045
        if 220 <= i <= 385 and (i - 220) % 52 < 10:
            x -= 0.325
    return replace_pos(fp, (x, y))


def zone(n, name, k, points):
    pts = " ".join(f"(xy {pt(q)})" for q in points)
    return (
        f'\t(zone (net {n}) (net_name "{name}") (layer "{k}") (hatch edge 0.5) (priority 6) '
        f"(connect_pads yes (clearance 0.15)) (min_thickness 0.15) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3)) "
        f'(polygon (pts {pts})) (uuid "{uid(name + k + pts)}") (filled_areas_thickness no)'
    )


def base():
    assert digest(PREV) == PREV_SHA
    src, *zones = (
        PREV.read_text()
        .replace("REV 0.5", "REV 0.6")
        .replace('"VR_PGOOD"', '"VCORE_PGOOD"')
        .replace('"VR_EN"', '"VCORE_EN"')
        .split("\t(zone ")
    )
    nets = {int(i): k for i, k in re.findall(r'(?m)^\t\(net (\d+) "([^"]*)"\)', src)}
    nets.update(enumerate(NAMES, 281))
    src = src.replace(
        '\t(net 0 "")', '\t(net 0 "")\n' + "\n".join(f'\t(net {i} "{k}")' for i, k in nets.items() if i >= 281)
    )
    fps = {re.search(r'property "Reference" "([^"]+)"', m[0])[1]: m[0] for m in re.finditer(FP, src)}
    src = re.sub(FP, "", src)
    holes = [xy(parse("(kicad_pcb " + fps[f"H{i}"] + ")")[1]) for i in range(1, 5)]
    front = []
    vias = []
    raw = []
    remap = {
        (55.55, 60.2): 285,
        (121.05, 11.05): 285,
        (131.25, 4.6): 286,
        (117.45, 36.8): 1,
        (37.22, 21.1): 281,
        (37.22, 21.9): 282,
        (37.22, 43.9): 283,
        (37.22, 44.7): 284,
        (98.55, 39.8): 292,
    }
    for line in src.splitlines():
        if line.startswith("\t(segment "):
            raw.append(line)
        elif line.startswith("\t(via "):
            p = tuple(map(float, re.search(r"\(at ([^)]+)\)", line)[1].split()))
            if p in ((160.65, 53.4), (162.55, 53.4)):
                continue
            if min(math.dist(p, h) for h in holes) < 3.8:
                assert "(net 1)" in line, line
                continue
            if p in remap:
                line = re.sub(r"\(net \d+\)", f"(net {remap[p]})", line)
            vias.append(line)
        elif line.strip():
            front.append(line)
    lines = tracks(raw, nets)
    # Convert one crowded reverse terminal part to 0402, on the same ball pair.
    fp = fps["C113"].replace(sch.project_path("C113"), sch.project_path("C114")).replace('"C113"', '"C114"')
    fps["C114"] = re.sub(
        r'\(uuid "(.*?)"\)', lambda m: f'(uuid "{uid("C114" + m[1])}")', replace_pos(fp, (91.2, 39.4))
    )
    fps = {r: mechanical(v, r, nets) for r, v in fps.items()}
    vias.extend([via((97.75, 39.72), 233), via((112, 17.3), 7)])
    lines.extend(
        [
            seg((97.75, 39.72), (98.43, 40.4), 0.15, "In17.Cu", 233),
            seg((98.43, 40.4), (99.2, 40.4), 0.15, "In17.Cu", 233),
        ]
    )
    for x, n in [(156.85, 5), (158.75, 1)]:
        vias.append(via((x, 55.2), n, 0.5, 0.3))
    for x in (133.83, 134.69):
        for y in (4.6, 9.4):
            for dy in (-0.515, 0.515):
                vias.append(via((x, y + dy), 3))
    for x in (134.62, 135.43):
        for y in (5.76, 6.57, 7.38, 8.19):
            vias.append(via((x, y), 3, 0.45, 0.25))
    headers = ["\t(zone " + z.splitlines()[0] for z in zones]
    for i, line in enumerate(headers):
        if "(net 3)" in line:
            headers[i] = (
                line.replace("11.65", "10.9")
                .replace("(xy 138.3 48) (xy 0.55 48)", "(xy 138.3 51.4) (xy 0.55 51.4)")
                .replace("clearance 0.15", "clearance 0.105")
                .replace("min_thickness 0.15", "min_thickness 0.1")
            )
        if '(layer "B.Cu")' in line and "(net 5)" in line:
            headers[i] = line.replace("54.7", "56.2")
    headers.append(zone(3, DQ, "F.Cu", [(133.45, 3.5), (137.2, 3.5), (137.2, 10.6), (133.45, 10.6)]))
    return front, fps, vias, lines, headers, nets


def assemble(front, fps, vias, lines, headers, nets):
    project(PROJECT)
    LIB.mkdir(exist_ok=True, parents=True)
    lib = {}
    parts = [library(fp, lib) for fp in fps.values()]
    for name, mod in sorted(lib.items()):
        (LIB / (name + ".kicad_mod")).write_text(
            f'(footprint "{name}" (version 20241229) (generator "pcbnew") ' + mod + "\n"
        )
    return "\n".join(front + parts + vias + lines) + "\n", headers


def refill(front, headers):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / PCB.name
        project(path.parent)
        (path.parent / "schematics").symlink_to(LIB.parent)
        path.write_text(front + "".join(line + ")\n" for line in headers) + ")\n")
        cli(
            "drc",
            "--format",
            "json",
            "--severity-all",
            "--all-track-errors",
            "--refill-zones",
            "--save-board",
            "-o",
            path.with_suffix(".json"),
            path,
        )
        filled = {}
        for block in path.read_text().split("\n\t(zone\n")[1:]:
            z = block.split("\n\t)")[0]
            k = re.search(r'\(uuid "([^"]+)"', z)[1]
            if "\n\t\t(filled_polygon" not in z:
                raise ValueError("Empty zone " + k)
            filled[k] = z[z.index("\n\t\t(filled_polygon") :]
        for line in headers:
            k = re.search(r'\(uuid "([^"]+)"', line)[1]
            front += line + filled.pop(k) + "\n\t)\n"
        assert not filled
        PCB.write_text(front + ")\n")
        return json.loads(path.with_suffix(".json").read_text())


# Actual terminal numbering viewed from the package top. Only the Y axis
# is mirrored when placing on the secondary side.
def package(ref):
    s = ref[0]
    if ref == "U17":
        return (
            "TSSOP8",
            "Package_SO.3dshapes/TSSOP-8_3x3mm_P0.65mm",
            3.0,
            3.0,
            1.1,
            0.4,
            [(-2.15, i * 0.65 - 0.975) for i in range(4)] + [(2.15, 0.975 - i * 0.65) for i in range(4)],
        )
    if s == "U":
        ns = 6 if ref in ("U18", "U19") else 5
        return (
            f"SOT23_{ns}",
            f"Package_TO_SOT_SMD.3dshapes/SOT-23-{ns}",
            1.6,
            2.9,
            1.325,
            0.6,
            [(-1.1375, i * 0.95) for i in (-1, 0, 1)]
            + [(1.1375, i * 0.95) for i in ((1, 0, -1) if ns == 6 else (1, -1))],
        )
    if s == "D":
        return ("SOD523", "Diode_SMD.3dshapes/D_SOD-523", 1.2, 0.8, 0.6, 0.7, [(-0.7, 0), (0.7, 0)])
    if s == "C" and 475 <= int(ref[1:]) <= 492:
        return ("C0306", None, 0.8, 1.6, 0.48, 1.55, [(-0.4, 0), (0.4, 0)])
    model = ("Capacitor" if s == "C" else "Resistor") + "_SMD.3dshapes/" + s + "_0402_1005Metric"
    return (s + "0402", model, 1.0, 0.5, 0.5, 0.55, [(-0.45, 0), (0.45, 0)])


ASSETS = {
    "U17": (
        "PCA9540BDP,118",
        ["QSFP_SCL", "QSFP_SDA", BUS, "QSFP1_SDA", "QSFP1_SCL", GND, "QSFP2_SDA", "QSFP2_SCL"],
    ),
    "U18": ("TPS3808G01DBVR", ["VDDQ_EN", GND, "3V3_AUX", "OR_DELAY", "OR_SENSE", BUS]),
    "U19": ("TPS3808G01DBVR", ["VDDQ_PGOOD", GND, "VDDQ_EN", "DQ_DELAY", "DQ_SENSE", BUS]),
    "U20": ("SN74LVC1G08DBVR", ["VDDQ_EN", "VDDQ_PGOOD", GND, "VCORE_EN", BUS]),
    "U21": ("SN74LVC1G08DBVR", ["VCORE_EN", "VCORE_PGOOD", GND, "PWR_READY", BUS]),
    "U22": ("SN74LVC1G08DBVR", ["PWR_READY", "HOST_PERST_N", GND, "PCIE_PERST_N", BUS]),
    "R29": ("255K_0402", ["+12V", "OR_SENSE"]),
    "R30": ("10K_0402", ["OR_SENSE", GND]),
    "R31": ("16K2_0402", [DQ, "DQ_SENSE"]),
    "R32": ("10K_0402", ["DQ_SENSE", GND]),
    "R33": ("10K_0402", [BUS, "VDDQ_EN"]),
    "R34": ("10K_0402", [BUS, "VDDQ_PGOOD"]),
    "R35": ("10K_0402", ["3V3_AUX", GND]),
    "R36": ("47K_0402", ["PCIE_PERST_N", GND]),
    "C499": ("470p_0402", ["OR_DELAY", GND]),
    "C500": ("470p_0402", ["DQ_DELAY", GND]),
}
for j, n in enumerate(NAMES[:4], 25):
    ASSETS["R" + str(j)] = ("2K2_0402", [n, BUS])
for j, n in enumerate(
    [
        "JTAG_TMS",
        "JTAG_TCK",
        "JTAG_TDO",
        "JTAG_TDI",
        "HOST_PERST_N",
        *NAMES[:4],
        "SMB_SCL",
        "SMB_SDA",
        "QSFP1_RST_N",
        "QSFP2_RST_N",
    ],
    5,
):
    ASSETS["D" + str(j)] = ("TPD1E05U06DYAR", [n, GND])
for j in range(475, 493):
    ASSETS["C" + str(j)] = ("1u_0306" if j % 3 else "470n_0306", [CORE, GND])
for j in range(493, 499):
    ASSETS["C" + str(j)] = ("100n_0402", [BUS, GND])


def pattern(ref, side, center, nets):
    kind, model, w, h, pw, ph, points = package(ref)
    value, signals = ASSETS[ref]
    x, y = center
    key = f"rev06_{kind}"
    netid = {v: i for i, v in nets.items()}
    sgn = 1 if side == "F" else -1
    rows = [
        f'\t(footprint "rev06:{key}" (layer "{side}.Cu") (at {pt(center)}) (attr smd) (uuid "{uid(ref)}") (path "{sch.project_path(ref)}")'
    ]
    props = {"Reference": ref, "Value": value}
    if ref.startswith(("U", "D")):
        props["MPN"] = value
    for field, v in props.items():
        rows.append(
            f'\t\t(property "{field}" "{v}" (at 0 0) (layer "{side}.Fab") (hide yes) (effects (font (size 0.3 0.3) (thickness 0.05))) (uuid "{uid(ref + field)}"))'
        )
    via_rows = []
    assert len(points) == len(signals)
    for i, ((a, b), n) in enumerate(zip(points, signals), 1):
        p = (a, sgn * b)
        radius = 0.15 if kind != "TSSOP8" else 0.05
        rows.append(
            f'\t\t(pad "{i}" smd roundrect (at {pt(p)}) (size {pw:g} {ph:g}) (layers "{side}.Cu" "{side}.Mask" "{side}.Paste") (roundrect_rratio {radius}) (net {netid[n]} "{n}") (uuid "{uid(ref + str(i))}"))'
        )
        via_rows.append(via((x + a, y + sgn * b), netid[n]))
    ww = max(w / 2, max(a for a, b in points) + pw / 2) + 0.1
    hh = max(h / 2, max(b for a, b in points) + ph / 2) + 0.1
    for layer, u, v in [("Fab", w / 2, h / 2), ("CrtYd", ww, hh)]:
        rows.append(
            f'\t\t(fp_rect (start {-u:g} {-v:g}) (end {u:g} {v:g}) (stroke (width 0.05) (type default)) (fill none) (layer "{side}.{layer}") (uuid "{uid(ref + layer)}"))'
        )
    if ref[0] in "UD":
        a, b = points[0]
        rows.append(
            f'\t\t(fp_circle (center {a:g} {sgn * b:g}) (end {a + 0.1:g} {sgn * b:g}) (stroke (width 0.05) (type default)) (fill solid) (layer "{side}.Fab") (uuid "{uid(ref + "mark")}"))'
        )
    path = (
        ("$" + "{KICAD10_3DMODEL_DIR}/" + model)
        if model
        else ("$" + "{KIPRJMOD}/../../releases/rev06/mechanical/envelopes/0306")
    )
    rows.append(f'\t\t(model "{path}.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))')
    return "\n".join(rows), via_rows


SITES = {
    "U17": ("B", 26.0, 32.4),
    "U18": ("F", 124.4, 15.0),
    "U19": ("F", 124.3, 20.0),
    "U20": ("B", 114.8, 25.5),
    "U21": ("B", 112.7, 30.2),
    "U22": ("B", 113.0, 15.0),
    "C493": ("B", 22.15, 32.35),
    "C494": ("F", 127.4, 14.05),
    "C495": ("F", 127.3, 19.05),
    "C496": ("B", 118.2, 25.15),
    "C497": ("B", 115.7, 31.15),
    "C498": ("B", 116.5, 16.45),
    "R29": ("B", 127.2, 7.0),
    "R30": ("F", 126.0, 12.8),
    "R31": ("F", 127.3, 20.1),
    "R32": ("F", 126.0, 22.2),
    "R33": ("F", 121.0, 15.0),
    "R34": ("F", 121.0, 20.0),
    "R35": ("F", 120.0, 14.0),
    "R36": ("B", 115.5, 17.5),
    "C499": ("F", 126.0, 17.2),
    "C500": ("F", 126.0, 23.2),
    "D5": ("B", 119.6, 6.06),
    "D6": ("B", 119.6, 8.13),
    "D7": ("B", 122.2, 8.9),
    "D8": ("B", 121.3, 11.97),
    "D9": ("B", 120.0, 13.24),
    "D10": ("B", 39.0, 21.1),
    "D11": ("B", 39.0, 19.8),
    "D12": ("B", 39.0, 43.9),
    "D13": ("B", 39.0, 42.6),
    "D14": ("B", 49.05, 58.4),
    "D15": ("B", 52.25, 57.1),
    "D16": ("B", 32.6, 18.1),
    "D17": ("B", 33.7, 40.9),
    "R25": ("B", 30.0, 29.0),
    "R26": ("B", 30.0, 30.5),
    "R27": ("B", 30.0, 32.0),
    "R28": ("B", 30.0, 33.4),
    "C475": ("B", 93.6, 36.3),
    "C476": ("B", 73.3, 33.4),
    "C477": ("B", 74.3, 29.4),
    "C478": ("B", 73.6, 38.8),
    "C479": ("B", 96.2, 33.6),
    "C480": ("B", 83.3, 47.3),
    "C481": ("B", 91.9, 23.0),
    "C482": ("B", 70.9, 37.5),
    "C483": ("B", 86.8, 47.3),
    "C484": ("B", 80.9, 47.3),
    "C485": ("B", 97.9, 34.8),
    "C486": ("B", 66.3, 25.4),
    "C487": ("B", 88.5, 47.5),
    "C488": ("B", 78.6, 47.5),
    "C489": ("B", 90.2, 47.5),
    "C490": ("B", 98.6, 31.2),
    "C491": ("B", 76.1, 21.2),
    "C492": ("B", 71.4, 42.6),
}


def placed():
    front, fps, vias, lines, headers, nets = base()
    assert SITES.keys() == ASSETS.keys()
    for ref, (side, x, y) in SITES.items():
        assert ref not in fps
        fps[ref], holes = pattern(ref, side, (x, y), nets)
        vias.extend(holes)
    return front, fps, vias, lines, headers, nets


# Net ID, inner layer, width and centreline vertices (mm).
ROUTES = [
    (281, 14, 0.12, [(37.22, 21.1), (38.3, 21.1)]),
    (283, 14, 0.12, [(37.22, 43.9), (38.3, 43.9)]),
    (228, 14, 0.12, [(117.835, 6.46), (118.5, 6.5), (118.9, 6.06)]),
    (229, 14, 0.12, [(117.835, 7.73), (118.5, 7.7), (118.9, 8.13)]),
    (290, 14, 0.12, [(125.5375, 15.95), (125.5, 17.1), (125.55, 17.2)]),
    (179, 14, 0.12, [(19.0, 32.2), (19.8, 32.2), (20.3, 31.7)]),
    (284, 14, 0.12, [(29.55, 33.4), (28.9, 32.7), (28.15, 32.725)]),
    (287, 14, 0.12, [(123.1625, 19.05), (122.3, 20.0), (121.45, 20.0)]),
    (283, 5, 0.12, [(28.15, 33.375), (29.55, 32.0)]),
    (286, 14, 0.12, [(123.2625, 14.05), (122.4, 15.0), (121.45, 15.0)]),
    (178, 5, 0.12, [(20.3, 33.05), (19.5, 32.3), (19.5, 31.9), (19.0, 31.4)]),
    (288, 14, 0.12, [(125.5375, 15.0), (125.5, 14.7), (126.0, 14.2), (126.0, 13.2), (125.55, 12.8)]),
    (289, 14, 0.12, [(125.4375, 20.0), (125.4, 20.3), (125.9, 20.8), (125.9, 21.9), (125.55, 22.2)]),
    (285, 5, 0.12, [(117.835, 11.54), (119.3, 13.0), (119.3, 13.24)]),
    (291, 14, 0.12, [(125.4375, 20.95), (125.4, 21.7), (125.1, 22.0), (125.1, 22.7), (125.55, 23.2)]),
    (289, 14, 0.12, [(125.4375, 20.0), (126.3, 20.0), (126.7, 19.6), (127.3, 19.6), (127.75, 20.1)]),
    (282, 5, 0.12, [(37.22, 21.9), (37.8, 21.3), (37.8, 20.3), (38.3, 19.8)]),
    (284, 5, 0.12, [(37.22, 44.7), (37.8, 44.1), (37.8, 43.1), (38.3, 42.6)]),
    (281, 14, 0.12, [(29.55, 29.0), (28.2, 30.4), (28.15, 31.425)]),
    (7, 5, 0.12, [(112.0, 17.3), (112.2, 17.3), (112.4, 17.1), (114.7, 17.1), (115.05, 17.5)]),
    (230, 5, 0.12, [(117.835, 10.27), (119.5, 12.0), (120.6, 11.97)]),
    (42, 14, 0.12, [(49.65, 61.6), (49.7, 59.7), (48.35, 58.4)]),
    (178, 14, 0.12, [(23.85, 33.375), (23.2, 34.1), (23.2, 34.2), (22.7, 34.7), (21.9, 34.7), (20.3, 33.05)]),
    (7, 5, 0.12, [(115.05, 17.5), (115.1, 15.1), (114.1375, 14.05)]),
    (231, 14, 0.12, [(117.835, 9.0), (121.4, 9.0), (121.5, 8.9)]),
    (179, 14, 0.12, [(20.3, 31.7), (20.5, 31.7), (21.0, 31.2), (22.3, 31.2), (23.8, 32.7), (23.85, 32.725)]),
    (44, 5, 0.13, [(119.55, 14.0), (120.1, 14.5), (121.8, 14.5), (123.2625, 15.95)]),
    (200, 14, 0.12, [(37.22, 42.3), (34.4, 42.3), (33.0, 40.9)]),
    (43, 14, 0.12, [(50.65, 61.6), (50.7, 58.0), (51.55, 57.1)]),
    (177, 14, 0.12, [(37.22, 19.5), (34.0, 19.5), (32.6, 18.1), (31.9, 18.1)]),
    (282, 5, 0.12, [(29.55, 30.5), (24.8, 30.5), (23.85, 31.425)]),
    (233, 14, 0.12, [(117.4, 30.6), (114.4, 30.6), (113.7, 29.9), (111.9, 29.9), (111.5625, 30.2)]),
    (240, 14, 0.12, [(117.4, 33.0), (113.5, 33.0), (111.7, 31.2), (111.5625, 31.15)]),
    (288, 14, 0.12, [(125.55, 12.8), (127.3, 11.1), (127.3, 7.4), (127.65, 7.0)]),
    (286, 5, 0.12, [(121.45, 15.0), (121.5, 19.3), (123.1625, 20.95)]),
    (285, 14, 0.12, [(117.835, 11.54), (114.3, 15.0), (111.8625, 15.0)]),
    (240, 5, 0.12, [(111.5625, 31.15), (112.2, 30.6), (112.2, 28.6), (115.9, 24.9), (115.9375, 24.55)]),
    (287, 14, 0.12, [(121.45, 20.0), (116.0, 25.5), (113.6625, 25.5)]),
    (286, 5, 0.12, [(123.1625, 20.95), (118.8, 21.0), (113.7, 26.1), (113.6625, 26.45)]),
    (281, 3, 0.12, [(37.22, 21.1), (29.6, 28.7), (29.55, 29.0)]),
    (282, 3, 0.12, [(37.22, 21.9), (30.6, 28.5), (30.3, 28.5), (30.0, 28.8), (30.0, 30.1), (29.55, 30.5)]),
    (
        286,
        5,
        0.12,
        [
            (131.25, 4.6),
            (130.0, 5.9),
            (129.0, 5.9),
            (128.1, 6.8),
            (128.1, 8.4),
            (126.5, 10.0),
            (126.5, 10.9),
            (123.2625, 14.05),
        ],
    ),
    (284, 5, 0.12, [(38.3, 42.6), (37.8, 42.1), (37.8, 35.7), (36.8, 34.7), (30.9, 34.7), (29.55, 33.4)]),
    (
        292,
        16,
        0.12,
        [(113.8375, 29.25), (113.8, 27.0), (114.5, 26.3), (114.5, 18.0), (112.5, 16.0), (111.8625, 15.95)],
    ),
    (283, 5, 0.12, [(37.22, 43.9), (34.9, 41.6), (34.9, 40.3), (28.2, 33.6), (28.15, 33.375)]),
    (
        292,
        16,
        0.12,
        [
            (98.55, 39.8),
            (101.3, 37.1),
            (102.5, 37.1),
            (105.5, 34.1),
            (105.5, 32.0),
            (107.2, 30.3),
            (110.8, 30.3),
            (111.4, 29.7),
            (113.4, 29.7),
            (113.8375, 29.25),
        ],
    ),
    (
        179,
        5,
        0.12,
        [
            (23.85, 32.725),
            (25.7, 30.9),
            (29.3, 30.9),
            (29.4, 31.0),
            (35.7, 31.0),
            (42.1, 24.6),
            (43.6, 24.6),
            (44.0, 25.0),
        ],
    ),
    (
        178,
        17,
        0.12,
        [
            (76.4, 31.0),
            (75.7, 31.0),
            (74.7, 30.0),
            (41.8, 30.0),
            (40.8, 31.0),
            (28.3, 31.0),
            (28.2, 30.9),
            (26.4, 30.9),
            (23.85, 33.375),
        ],
    ),
    (
        44,
        5,
        0.13,
        [
            (54.25, 60.8),
            (55.0, 60.1),
            (55.0, 60.0),
            (56.5, 58.5),
            (98.4, 58.5),
            (118.1, 38.8),
            (118.1, 35.2),
            (117.9, 35.0),
            (117.9, 27.0),
            (118.6, 26.3),
            (120.0, 26.3),
            (123.7, 22.6),
            (123.7, 16.6),
            (121.6, 14.5),
            (120.1, 14.5),
            (119.55, 14.0),
        ],
    ),
]


def artwork(line):
    if '(layer "B.SilkS")' in line:
        if any(a in line for a in ("(start 34 18.44", "(start 34 41.24")):
            return None
        for a, b in (
            ("29.7 17.36", "29.7 16.46"),
            ("84 47.25", "84 49.55"),
            ("65.7 36.59", "63.85 36.59"),
            ("73 39.6", "69.5 39.6"),
            ("61 42", "59.4 42"),
            ("GEN5    /    2x100G    /    DDR5", "GEN5   /   2x100G   /   DDR5"),
        ):
            line = line.replace(a, b)
        if "(at 113.15 " in line or "(at 102.45 " in line or "(start 107.9 21.85)" in line:
            return None
        if "(at 108 18.7" in line:
            line = line.replace("20   B.CU", "POWER   /   CONTROL")
    return line.replace("117.1 14.1 0", "115.45 14.1 0")


def rebuild():
    front, fps, vias, lines, headers, nets = placed()
    front = [v for v in map(artwork, front) if v]
    for i, h in enumerate(headers):
        if '(layer "In10.Cu")' in h:
            headers[i] = h.replace("clearance 0.15", "clearance 0.11").replace(
                "min_thickness 0.15", "min_thickness 0.11"
            )
    vias.append(via((44, 25), 179))
    for n, k, w, points in ROUTES + [
        (179, 20, 0.16, [(44, 25), (44.6, 24.4), (67, 24.4), (75.2, 32.6), (76.4, 32.6)])
    ]:
        layer = f"In{k}.Cu" if k != 20 else "B.Cu"
        lines.extend(seg(a, d, w, layer, n) for a, d in zip(points, points[1:]))
    for item in [
        ("MUX  70h", 26, 35.55),
        ("U22  RST", 113.5, 11.85),
        ("01    AUX   +   VIN", 105, 24),
        ("02    VDDQ   EN", 105, 27),
        ("03    DQ   PG", 105, 30),
        ("04    CORE   EN", 105, 33),
        ("05    CORE   PG", 105, 36),
        ("06    PERST#   OUT", 105, 39),
    ]:
        text, x, y = item
        front.append(
            f'\t(gr_text "{text}" (at {x} {y} 0) (layer "B.SilkS") (effects (font (size 0.8 0.7) (thickness 0.12)) (justify mirror)) (uuid "{uid(text)}"))'
        )
    return assemble(front, fps, vias, lines, headers, nets)


ORIGINAL_PAGE = sch.page_id
ORIGINAL_LAYOUT = sch.layout
ORIGINAL_ROLE = sch.role
ORIGINAL_COMPONENT = sch.component
ORIGINAL_ALIAS = sch.alias
ORIGINAL_BANK = sch.railbank


def page(ref):
    if ref not in ASSETS:
        return ORIGINAL_PAGE(ref)
    j = int(ref[1:])
    if ref == "U17" or ref == "C493" or ref.startswith("R") and 25 <= j <= 28:
        return 4
    if ref.startswith("D"):
        return 4 if j in (10, 11, 12, 13, 16, 17) else 3
    if ref.startswith("C") and j <= 492:
        return 7
    return 6


def pin_name(ref, p):
    index = int(p.number) - 1 if p.number.isdigit() else -1
    if ref == "U17":
        return ["SCL", "SDA", "VDD", "SD0", "SC0", "VSS", "SD1", "SC1"][index]
    if ref in ("U18", "U19"):
        return ["RESET_N", "GND", "MR_N", "CT", "SENSE", "VDD"][index]
    if ref in ("U20", "U21", "U22"):
        return ["A", "B", "GND", "Y", "VCC"][index]
    if ref == "U9" and index == 4:
        return "EN"
    return ORIGINAL_ALIAS(ref, p)


def role(ref, p, n):
    if ref == "U10" and p == "4":
        return "open_collector"
    if ref == "U9" and p == "5":
        return "input"
    if ref in ASSETS and ref.startswith("U"):
        if n in (GND, BUS):
            return "power_in"
        if ref == "U17":
            return "bidirectional"
        if ref in ("U18", "U19"):
            return {"1": "open_collector", "4": "passive"}.get(p, "input")
        return "output" if p == "4" else "input"
    return ORIGINAL_ROLE(ref, p, n)


def symbol(ref, part):
    base, lib, pins, top = ORIGINAL_COMPONENT(ref, part)
    if ref in ASSETS and ref.startswith("D"):
        # Single unidirectional shunt, cathode pin 1. Do not reuse LED artwork.
        shapes = sch.draw([(2, -1.65), (2, 1.65), (-2, 0), (2, -1.65)]) + sch.draw(
            [(-3, 1), (-2, 1.75), (-2, -1.75), (-1, -1)]
        )
        lib = lib[: lib.index("(polyline")] + shapes + lib[lib.index("(pin passive") :]
        lib = lib.replace(base, "D_TVS")
        base = "D_TVS"
    return base, lib, pins, top


def bank(d, refs, y, ncols=15, dy=20):
    ORIGINAL_BANK(d, refs, y, {17: 20, 14: 18}.get(ncols, ncols), dy)


def layout(d):
    def row(refs, y, x=47, pitch=74):
        for i, r in enumerate(refs):
            d.place(r, x + pitch * i, y)

    def seq(prefix, start, stop):
        return [prefix + str(j) for j in range(start, stop + 1)]

    if d.i == 4:
        d.note(
            17,
            35,
            "01    /    Separate module buses at 0x50     •     U17 selects port A, port B or neither",
            1.55,
        )
        row(["J2", "J3", "U8"], 77, 77, 149)
        d.note(17, 116, "02    /    Port and slot pull-ups", 1.42)
        row(seq("R", 12, 15), 128, 65, 110)
        row(seq("R", 16, 19), 141, 65, 110)
        d.graph([(17, 151), (448, 151)])
        d.note(
            17,
            160,
            "03    /    PCA9540B     •     0x70     /     Power-on state 0x00     /     0x04 selects J2     /     0x05 selects J3",
            1.5,
        )
        d.place("U17", 65, 181)
        row(seq("R", 25, 28), 181, 156, 84)
        d.note(17, 201, "04    /    Connector TVS clamps     •     SCL, SDA and module reset", 1.4)
        row(["D10", "D11", "D16", "D12", "D13", "D17"], 215)
        d.note(17, 234, "05    /    Local bypass     •     3.3 V", 1.4)
        bank(d, seq("C", 170, 183) + ["C493"], 252, 8, 27)
    elif d.i == 6:
        d.note(
            17,
            35,
            "01    /    Clock, serial flash and debug header     •     J4.10 is host reset sense only",
            1.5,
        )
        row(["U6", "Y1", "U7", "J4"], 60, 60, 114)
        row(["C160", "C161", "R1", "R2", "R3", "R4"], 85)
        row(["R5", "R6", "R7", "C184", "H1", "H2"], 98)
        row(["H3", "H4"], 113, 343, 74)
        d.note(17, 114, "02    /    Status     •     D3 is buffered by U21", 1.42)
        row(seq("R", 8, 11), 127, 62, 110)
        row(seq("D", 1, 4), 142, 62, 110)
        d.graph([(17, 152), (448, 152)])
        d.note(
            17,
            162,
            "03    /    AUX and OR valid    →    VDDQ enable    →    VDDQ valid    →    core enable    →    core valid    →    local reset release",
            1.52,
        )
        row(seq("U", 18, 22), 182, 56, 89)
        row(["R29", "R30", "R31", "R32", "R33", "R34"], 202)
        row(["R35", "C499", "C500", "R36"], 217)
        d.note(310, 217, "U9.5 and U10.7 / 27 are enable inputs.", 1.22)
        d.note(17, 236, "04    /    Logic, clock and supervisor bypass", 1.42)
        bank(d, seq("C", 162, 169) + seq("C", 494, 498), 260, 13)
        d.note(
            17, 282, "Review thresholds and reset timing against the selected silicon before power-up.", 1.25
        )
    elif d.i == 3:
        all_parts = d.parts
        d.parts = {r: p for r, p in all_parts.items() if r not in ASSETS}
        ORIGINAL_LAYOUT(d)
        d.parts = all_parts
        d.note(
            17,
            277,
            "ESD    /    Header signals, host PERST# and slot SMBus     •     Shunt pin 2 to ground",
            1.33,
        )
        row(seq("D", 5, 9) + ["D14", "D15"], 290, 42, 63)
    else:
        ORIGINAL_LAYOUT(d)
    assert d.used == {k for k in d.parts if page(k) == d.i}


sch.page_id = page
sch.component = symbol
sch.layout = layout
sch.role = role
sch.alias = pin_name
sch.railbank = bank
sch.PAGES[5] = ("Control", "Sequencing, clocks and debug")


def schematics():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / SCH.name
        sch.generate(PCB, root)
        for path in [root, *sorted((root.parent / "schematics").glob("rev04_*.kicad_sch"))]:
            target = SCH if path == root else LIB.parent / path.name.replace("rev04_", "rev06_")
            data = (
                path.read_text()
                .replace("rev04_", "rev06_")
                .replace("NOVA04:", "rev06:")
                .replace("REV 0.4", "REV 0.6")
                .replace('(rev "0.4")', '(rev "0.6")')
                .replace("J2 and J3    /    U8", "J2, J3    /    U8 and U17")
                .replace("PLL    /    QSPI    /    JTAG", "U18–U22    /    PLL    /    QSPI    /    JTAG")
                .replace("80 MLCCs and 4 controlled-ESR", "110 MLCCs and 4 controlled-ESR")
            )
            target.write_text(data)
        shutil.copyfile(root.parent / "schematics/NOVA04.kicad_sym", LIB.parent / "rev06.kicad_sym")


def scrub(path):
    """Use a declared release epoch for volatile metadata, never alter board data."""
    data = path.read_bytes()
    if path.suffix == ".pdf":
        data = re.sub(rb"/CreationDate \(D:\d{4}(?::\d\d){5}\)", b"/CreationDate (D:2026:12:16:00:00:00)", data)
    else:
        data = data.replace(str(ROOT).encode() + b"/", b"")
        data = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", DATE.encode(), data)
        data = re.sub(rb"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", DATE.replace("T", " ").encode(), data)
    assert str(Path.home()).encode() not in data
    if path.parent.name == "ipc2581":
        data = ipc_bom(old.canonical_ipc(data))
    path.write_bytes(data)
    path.chmod(0o644)


def verify():
    MFG.mkdir(exist_ok=True, parents=True)
    for case, flags in [("raw", []), ("refilled", ["--refill-zones"]), ("parity", ["--schematic-parity"])]:
        out = MFG / f"drc_{case}.json"
        cli(
            "drc",
            "--format",
            "json",
            "--all-track-errors",
            "--severity-all",
            "--exit-code-violations",
            *flags,
            "-o",
            out,
            PCB,
        )
        scrub(out)
        r = json.loads(out.read_text())
        assert r["kicad_version"] == "10.0.6"
        assert not any(r[k] for k in ["ignored_checks", "violations", "unconnected_items", "schematic_parity"])
    out = MFG / "erc.json"
    subprocess.run(
        [CLI, "sch", "erc", "--severity-all", "--format", "json", "--exit-code-violations", "-o", out, SCH],
        check=True,
    )
    scrub(out)
    erc = json.loads(out.read_text())
    assert (
        not erc["ignored_checks"]
        and len(erc["sheets"]) == 8
        and not any(p["violations"] for p in erc["sheets"])
    )
    with tempfile.TemporaryDirectory() as tmp:
        net = Path(tmp) / "schematic_netlist.xml"
        subprocess.run([CLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", net, SCH], check=True)
        scrub(net)
        shutil.copyfile(net, MFG / net.name)
    print(PCB.name, digest(PCB), flush=True)


def export(render=False):
    pdf = MFG / (SCH.stem + "_schematics.pdf")
    subprocess.run([CLI, "sch", "export", "pdf", "--exclude-pdf-metadata", "-o", pdf, SCH], check=True)
    scrub(pdf)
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
    for folder in ("gerbers", "drill", "ipc2581"):
        for path in (MFG / folder).glob(PCB.stem + "*"):
            scrub(path)


def export_models():
    step = MECH / "nova_ax16_20l_rev06.step"
    assert len(list(MODELS.glob("*.step"))) == 18
    cli(
        "export",
        "step",
        "--force",
        "--include-pads",
        "--fill-all-vias",
        "--no-extra-pad-thickness",
        "-o",
        step,
        PCB,
    )
    normalize_step(step)
    assert step.stat().st_size > 10_000_000
    cli(
        "export",
        "glb",
        "--force",
        "--include-pads",
        "--fill-all-vias",
        "--no-extra-pad-thickness",
        "-o",
        step.with_suffix(".glb"),
        PCB,
    )

    normalize_glb(step.with_suffix(".glb"))


def normalize_glb(file):
    """Normalize only the ISO timestamp in KiCad's fixed-size JSON chunk."""
    import struct

    data = file.read_bytes()
    magic, version, n, size, mode = struct.unpack("<4sIII4s", data[:20])
    assert (magic, version, n, mode) == (b"glTF", 2, len(data), b"JSON")
    chunk, n = re.subn(
        rb'("generated_at"\s*:\s*")\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d"',
        rb"\g<1>" + DATE.encode() + b'"',
        data[20 : 20 + size],
    )
    assert n == 1 and len(chunk) == size
    file.write_bytes(data[:20] + chunk + data[20 + size :])


def render_board(render=False):
    for side in ("top", "bottom"):
        if not render and (FIG / f"render_{side}_3d_rev06.png").exists():
            continue
        cli(
            "render",
            "--side",
            side,
            "--width",
            4096,
            "--height",
            2048,
            "--quality",
            "high",
            "--use-board-stackup-colors",
            "--rotate",
            "18,3,3" if side == "bottom" else "-18,3,3",
            "--zoom",
            1.84,
            "-o",
            FIG / f"render_{side}_3d_rev06.png",
            PCB,
        )


def normalize_step(file):
    a = file.read_bytes()
    assert a.startswith(b"ISO-10303-21;") and b"MANIFOLD_SOLID_BREP" in a
    a = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", DATE.encode(), a)
    file.write_bytes(old.canonical_step(a))


def ipc_bom(data):
    from lxml import etree as XML

    ns = "{http://webstds.ipc.org/2581}"
    root = XML.fromstring(data, XML.XMLParser(remove_blank_text=True))
    # KiCad may allocate several IDs to byte-identical primitive definitions.
    # Reuse the first identical definition, preserving every location and contour.
    canonical, aliases = {}, {}
    for item in root.iter(ns + "EntryUser"):
        key = tuple(XML.tostring(n, with_tail=False) for n in item)
        name = item.get("id")
        aliases[name] = canonical.setdefault(key, name)
    for ref in root.iter(ns + "UserPrimitiveRef"):
        ref.set("id", aliases[ref.get("id")])
    cad = {v.get("refDes"): v.get("packageRef") for v in root.iter(ns + "Component")}
    seen = set()
    for row in root.iter(ns + "BomItem"):
        refs = row.findall(ns + "RefDes")
        assert int(row.get("quantity")) == len(refs)
        for ref in refs:
            key = ref.get("name")
            assert key not in seen
            ref.set("packageRef", cad[key])
            seen.add(key)
    assert seen == set(cad)
    return XML.tostring(root, encoding="UTF-8", xml_declaration=True, pretty_print=True)


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument(
        "--export", action="store_true", help="Produce CAM, netlist, mechanical exports and missing renders"
    )
    arg.add_argument(
        "--render", action="store_true", help="With --export, retrace both stochastic KiCad images"
    )
    args = arg.parse_args()
    prl = PCB.with_suffix(".kicad_prl")
    existing = prl.exists()
    try:
        shutil.copytree(old.MODELS, MODELS, dirs_exist_ok=True)
        refill(*rebuild())
        schematics()
        verify()
        if args.export:
            export()
            export_models()
            render_board(args.render)
    finally:
        if not existing:
            prl.unlink(missing_ok=True)
    assert digest(PREV) == PREV_SHA


if __name__ == "__main__":
    main()
