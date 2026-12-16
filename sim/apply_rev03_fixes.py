#!/usr/bin/env python3
"""Rebuild AX16 Rev 0.3 from frozen Rev 0.2 using KiCad 10. Use --export for CAM and renders."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
import uuid

from apply_rev02_fixes import ROOT, PCB as PREV, pt, cli, HS

PCB = PREV.with_name("pcie_accel_20l_rev03.kicad_pcb")
MFG = ROOT / "releases/rev03/manufacturing"
PREV_SHA = "ea5fa3875ada509e2d961764384a678da463da57d2777b9e01d242ccae08cc05"
# Paired signal layers share two outside ground references. Keep parallel
# overlaps short by pairing original layers (2,11), (6,15), (13,4), (8,17).
SIGNALS = {2: 2, 11: 3, 6: 5, 15: 6, 13: 13, 4: 14, 8: 16, 17: 17}
PLANES = {1: 1, 5: 4, 9: 7, 10: 12, 14: 15, 18: 18, 3: 8, 7: 9, 12: 10, 16: 9}
CU = [35, 18, 12, 12, 18, 12, 12, 18, 70, 35]
CU = CU + CU[::-1]
GAPS = [72, 55, 93, 55, 55, 93, 55, 48, 48]
GAPS = GAPS + [48] + GAPS[::-1]
assert sum(CU) + sum(GAPS) + 20 == 1700
LEGEND = [
    "F.CU",
    "GND",
    "HS 1",
    "HS 2",
    "GND",
    "HS 3",
    "HS 4",
    "GND",
    "CORE",
    "1V1/12V",
    "3V3",
    "CORE",
    "GND",
    "HS 5",
    "HS 6",
    "GND",
    "HS 7",
    "HS 8",
    "GND",
    "B.CU",
]


def uid(key):
    return f'(uuid "{uuid.uuid5(uuid.NAMESPACE_URL, "nova-ax16/rev03/"+key)}")'


def project(pcb):
    pro = pcb.with_suffix(".kicad_pro")
    data = json.loads(PREV.with_suffix(".kicad_pro").read_text())
    data["meta"]["filename"] = pro.name
    settings = data["board"]["design_settings"]
    assert not settings["drc_exclusions"] and "rule_severities" not in settings
    settings["rules"]["min_track_width"] = 0.0762
    # One clearance for all routed copper. Power pours keep their larger margins.
    assert not pcb.with_suffix(".kicad_dru").exists()
    pro.write_text(json.dumps(data, indent=2) + "\n")


# Pitch, pad (x,y), body (x,y), via land/bore, body STEP and rotation.
# 0306 uses a scaled 0603 body envelope with terminals along the long edges.
PACKAGES = {
    "0306": (0.80, (0.48, 1.55), (0.8, 1.6), (0.4, 0.2), "Capacitor_SMD.3dshapes/C_0603_1608Metric", 0),
    "0402": (0.80, (0.48, 0.5), (1, 0.5), (0.4, 0.2), "Capacitor_SMD.3dshapes/C_0402_1005Metric", 0),
    "0201": (0.64, (0.42, 0.4), (0.6, 0.3), (0.36, 0.2), "Capacitor_SMD.3dshapes/C_0201_0603Metric", 0),
    "polyB": (
        3.08,
        (1.34, 2.39),
        (3.5, 2.8),
        (0.5, 0.3),
        "Capacitor_Tantalum_SMD.3dshapes/CP_EIA-3528-21_Kemet-B",
        0,
    ),
}


def capacitor(ref, x, y, value, shared=False):
    pkg = value.split("_")[1]
    pitch, pad, body, (land, bore), model, rot = PACKAGES[pkg]
    ident = lambda k: uid(ref + "/" + k)
    vertical = shared in ("up", "down")

    def turn(p):
        return p[::-1] if vertical else p

    lines = [f'\t(footprint "{value}" (layer "B.Cu") (at {pt((x,y))}) (attr smd) {ident("fp")}']
    vias = []
    props = {"Reference": ref, "Value": value}
    if pkg == "polyB":
        props.update(MPN="T520B227M2R5ATE015", ESR="15 mOhm")
    for k, v in props.items():
        lines.append(
            f'\t\t(property "{k}" "{v}" (at 0 0) (layer "B.Fab") (hide yes) (effects (font (size 0.18 0.18) (thickness 0.03)) (justify mirror)) {ident(k)})'
        )
    for i, net in enumerate(["VCCINT_0V85", "GND"], 1):
        # Under U1 use the existing pair of via-in-pad posts with VCC below GND.
        dx, dy = turn(((1.5 - i if shared in ("down", "right") else i - 1.5) * pitch, 0))
        lines.append(
            f'\t\t(pad "{i}" smd roundrect (at {pt((dx,dy))}) (size {pt(turn(pad))}) (layers "B.Cu" "B.Mask" "B.Paste") (roundrect_rratio 0.15) (net {3-i} "{net}") {ident(net)})'
        )
        if not shared:
            vias.append(
                f'\t(via (at {pt((x+dx,y+dy))}) (size {land}) (drill {bore}) (layers "F.Cu" "B.Cu") (net {3-i}) {ident("via"+net)})'
            )
    w, h = turn(body)
    lines.append(
        f'\t\t(fp_rect (start {pt((-w/2,-h/2))}) (end {pt((w/2,h/2))}) (stroke (width 0.06) (type default)) (fill none) (layer "B.Fab") {ident("body")})'
    )
    if pkg == "polyB":
        lines.append(
            f'\t\t(fp_text user "+" (at -2.87 0) (layer "B.SilkS") (effects (font (size 0.82 0.82) (thickness 0.13)) (justify mirror)) {ident("anode")})'
        )
    scale = "0.5 2 1" if pkg == "0306" else "1 1 1"
    lines.append(
        '\t\t(model "$'
        + "{KICAD10_3DMODEL_DIR}/"
        + model
        + f'.step" (offset (xyz 0 0 0)) (scale (xyz {scale})) (rotate (xyz 0 0 {90 if vertical else rot}))))'
    )
    return lines + vias


def decoupling():
    sites = [(90, 37.8, "1u_0402", "down")]
    for x in (94.55, 96.2):
        for y in (21.6, 23.55, 25.5, 27.45, 38.4, 40.4):
            sites.append((x, y, "1u_0306" if x == 94.55 else "470n_0306"))
    for x in (68.3, 70, 71.7, 73.4):
        for y in (23.4, 24.35):
            sites.append((x, y, "4.7u_0402" if y == 23.4 else "2.2u_0402"))
    for x in (71.7, 73.4):
        sites.extend([(x, 25.3, "4.7u_0402"), (x, 40.75, "2.2u_0402")])
    for y in (21.6, 22.5, 23.4, 24.3, 25.2, 26.1):
        sites.append((97.7, y, ["1u", "1u", "220n"][len(sites) % 3] + "_0402"))
    for y in (16, 22, 37, 42):
        sites.append((126, y, "220u_polyB"))
    # Two short rows along the BGA escape lanes. The extra 100 nF bank
    # damps the upper-band peak after resolving the local sites along X.
    for x in (78.4, 80.8, 83.2, 85.6, 88):
        sites.append((x, 41.4, "100n_0201"))
    for y in (21.15, 23.4):
        for x in (78.5, 84, 89.6):
            sites.append((x, y, "100n_0201"))
    return [line for i, args in enumerate(sites, 417) for line in capacitor(f"C{i}", *args)]


def under_u1(src):
    # Six 0201 lands sit 80 um inboard of the existing filled via centres.
    # Each reverse-geometry pad spans two same-net posts on the 0.8 mm grid.
    replacements = {
        107: (78.8, 33, "10n_0201", "up"),
        109: (84.4, 33, "47n_0201", "up"),
        117: (78.4, 38.2, "100n_0201", "left"),
        118: (80.8, 38.2, "47n_0201", "left"),
        119: (83.2, 38.2, "10n_0201", "left"),
        121: (88, 38.2, "100n_0201", "left"),
        110: (91.2, 36.2, "1u_0306", "right"),
        114: (91.2, 39.4, "470n_0306", "right"),
        111: (94.55, 28.9, "1u_0402"),
        115: (73.4, 26.35, "1u_0402"),
    }

    def replace(m):
        ref = m[1]
        return "\n".join(capacitor(ref, *replacements.pop(int(ref[1:]))))

    pattern = r'\t\(footprint "[^"]+" \(layer "B.Cu"\)[^\n]*\n\t\t\(property "Reference" "(C(?:107|109|110|111|114|115|117|118|119|121))"[\s\S]*?\n\t\t\(model [^\n]*'
    result = re.sub(pattern, replace, src)
    assert not replacements
    return result


def update_zones(zones):
    for zone in zones:
        head = "\t(zone " + zone.split("\n", 1)[0]
        layer = re.search(r'\(layer "In(\d+).Cu"\)', head)
        if layer:
            old = int(layer[1])
            head = head.replace(layer[0], f'(layer "In{PLANES[old]}.Cu")')
            if old == 3:
                yield re.sub(r'\(uuid "[^"]+"\)', uid("lower-core"), head.replace("In8.Cu", "In11.Cu"))
            if old == 7:
                # Let +12 V wrap around the U9 input row. There is no split beneath a signal reference.
                pts = [
                    (0.55, 0.55),
                    (122.7, 0.55),
                    (122.7, 11.65),
                    (129.4, 11.65),
                    (129.4, 3.2),
                    (138.3, 3.2),
                    (138.3, 34),
                    (0.55, 34),
                ]
                poly = "(polygon (pts " + " ".join(f"(xy {pt(p)})" for p in pts) + ")) "
                head = re.sub(r"\(polygon .*?(?=\(uuid)", poly, head.replace("(priority 0)", "(priority 3)"))
        yield head


def rebuild():
    assert sha256(PREV.read_bytes()).hexdigest() == PREV_SHA
    src, *zones = PREV.read_text().split("\t(zone ")
    src = (
        src.replace("REV 0.2", "REV 0.3")
        .replace("(general (thickness 1.6))", "(general (thickness 1.7))")
        .replace("1.60 mm", "1.70 mm")
        .replace("min track 42 um", "min track 76.2 um")
    )
    nets = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', src))

    def edit(line):
        if line.startswith("\t(segment "):
            name = nets[re.search(r"\(net (\d+)\)", line)[1]]
            layer = re.search(r'\(layer "([^"]+)"\)', line)[1]
            outer = layer in ("F.Cu", "B.Cu")
            if not outer:
                line = line.replace(layer, f"In{SIGNALS[int(layer[2:-3])]}.Cu")
            if HS.fullmatch(name):
                w = (
                    (0.183, 0.1116)
                    if name.startswith("PCIE_")
                    else (0.2, 0.115) if name.startswith("DDR5_") else (0.137, 0.0762)
                )
                line = re.sub(r"\(width [\d.]+\)", f"(width {w[0 if outer else 1]})", line)
            assert float(re.search(r"\(width ([\d.]+)\)", line)[1]) >= 0.0762
        elif line.startswith('\t(layer "In') or line.startswith('\t(layer "dielectric '):
            idx = int(re.search(r"\d+", line)[0])
            um = GAPS[idx - 1] if "dielectric" in line else CU[idx]
            line = re.sub(r"\(thickness [\d.]+\)", f"(thickness {um/1000})", line)
        elif m := re.match(r'\t\((\d+) "In\d+.Cu" ', line):
            line = m[0] + ("signal)" if int(m[1]) in SIGNALS.values() else "power)")
        elif m := re.match(r'\t\(gr_text "(\d\d)   [^"]+"', line):
            line = line.replace(m[0], f'\t(gr_text "{m[1]}   {LEGEND[int(m[1])-1]}"')
        return line

    front = "\n".join(map(edit, under_u1(src).splitlines())) + "\n"
    return front + "\n".join(decoupling()) + "\n", list(update_zones(zones))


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
    MFG.mkdir(parents=True, exist_ok=True)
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
            ROOT / f"docs/figures/render_{side}_3d_rev03.png",
            PCB,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export", action="store_true", help="Also export CAM and ray traces after both DRC runs"
    )
    args = parser.parse_args()
    session_file = PCB.with_suffix(".kicad_prl")
    created_here = not session_file.exists()
    try:
        refill(*rebuild())
        verify()
        if args.export:
            export()
    finally:
        if created_here:
            session_file.unlink(missing_ok=True)
