#!/usr/bin/env python3
"""Rebuild AX16 Rev 0.4 from frozen Rev 0.3 with KiCad 10. Use --export for CAM and renders."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile
import uuid

from apply_rev02_fixes import ROOT, cli, pt, CLI, HS
from apply_rev03_fixes import PCB as PREV
from rev04_schematic import project_path

PCB = PREV.with_name("pcie_accel_20l_rev04.kicad_pcb")
SCH = PCB.with_suffix(".kicad_sch")
MFG = ROOT / "releases/rev04/manufacturing"
PREV_SHA = "9bde1c55e9c0c0dc95c9a46ff8055284b5591d459b888b8239e6fd4bcd81cb4d"
CU = [35, 12, 12, 12, 12, 12, 12, 12, 70, 70]
CU = CU + CU[::-1]
GAPS = [65, 54, 70, 54, 54, 70, 54, 38, 38]
GAPS = GAPS + [38] + GAPS[::-1]
assert sum(CU) + sum(GAPS) + 20 == 1570

# Each optical port has eight differential pairs. Assign both legs to the
# same layer. Pairing minimizes long, parallel broadside runs away from U1.
LAYERS = [2, 3, 5, 6, 13, 14, 16, 17]
ROUTES = {
    f"QSFP{n}_{lane}": layer
    for n, order in enumerate(("RX1 TX2 TX3 RX3 TX1 TX4 RX2 RX4", "RX1 TX2 RX2 TX4 TX3 RX3 TX1 RX4"), 1)
    for lane, layer in zip(order.split(), LAYERS)
}


def project(path):
    pro = path.with_suffix(".kicad_pro")
    data = json.loads(PREV.with_suffix(".kicad_pro").read_text())
    data["meta"]["filename"] = pro.name
    rules = data["board"]["design_settings"]
    assert rules["rules"]["min_track_width"] == 0.0762 and not rules["drc_exclusions"]
    assert "rule_severities" not in rules and not path.with_suffix(".kicad_dru").exists()
    pro.write_text(json.dumps(data, indent=2) + "\n")


# Translate each second meander train along the entry diagonal. Rejoin via
# another equal diagonal so both legs retain the tuned length. The horizontal
# extension before the bend is subtracted from the run beyond the bend.
STAGGER = {
    "QSFP1_TX2": 1.0,
    "QSFP1_RX3": 0.0,
    "QSFP1_TX4": 0.8,
    "QSFP2_TX2": 1.0,
    "QSFP2_TX4": 0.0,
    "QSFP2_RX3": 0.0,
}


def shift_train(lines, nets):
    groups = {}
    for i, line in enumerate(lines):
        if not line.startswith("\t(segment ") or '(layer "In' not in line:
            continue
        name = nets[re.search(r"\(net (\d+)\)", line)[1]]
        if name[:-2] in STAGGER:
            ends = [tuple(map(float, p.split())) for p in re.findall(r"\((?:start|end) ([^)]*)\)", line)]
            groups.setdefault(name, []).append((i, *ends))
    assert len(groups) == 12

    def edges(line, a, b):
        return re.sub(r"\(start [^)]*\) \(end [^)]*\)", f"(start {pt(a)}) (end {pt(b)})", line)

    for n, tr in groups.items():
        center = 31.8 if n[4] == "1" else 34.2
        dy = -2.65 if n[4] == "1" else 2.65
        tail = STAGGER[n[:-2]]
        j = next(i for i, (_, a, b) in enumerate(tr) if b[0] > 45 and abs(b[1] - center) < 0.22)
        end = next(i for i, (_, a, b) in enumerate(tr) if a[0] == 72.9)

        def translated(p):
            return (p[0] - 2.65, p[1] + dy)

        for index, (i, a, b) in enumerate(tr[j:end], j):
            new = translated(b)
            if index == end - 1:
                new = new[0] + tail, new[1]
            lines[i] = edges(lines[i], a if index == j else translated(a), new)
        i, a, b = tr[end]
        tip = (a[0] + tail, a[1])
        pre = (tip[0] + 0.16, tip[1])
        # Add two explicitly indexed segments before the fan-in.
        for k, (p, q) in enumerate(((new, tip), (tip, pre))):
            ident = uuid.uuid5(uuid.NAMESPACE_URL, "nova/rev04/stagger/" + n + str(k))
            line = re.sub(r'\(uuid "[^"]+"\)', f'(uuid "{ident}")', edges(lines[i], p, q))
            lines[tr[end - 1][0]] += "\n" + line
        lines[i] = edges(lines[i], pre, b)
    # Relocate the two rows of stitching vias away from the offset trains.
    # They remain through-connected to all six ground planes.
    moved = 0
    for i, line in enumerate(lines):
        if not line.startswith("\t(via ") or "(net 1)" not in line:
            continue
        x, y = map(float, re.search(r"\(at ([^)]*)\)", line)[1].split())
        if y == 28 and 60 <= x <= 68 or y == 38 and 50 <= x <= 70:
            q = (49.0 if x == 50 else x, 26.55 if y == 28 else 39.45)
            lines[i] = line.replace(f"(at {pt((x,y))})", f"(at {pt(q)})")
            moved += 1
    assert moved == 13


def segment(line, nets):
    name = nets[re.search(r"\(net (\d+)\)", line)[1]]
    layer = re.search(r'\(layer "([^"]+)"\)', line)[1]
    inner = layer.startswith("In")
    if not HS.fullmatch(name):
        return line
    w = (
        (0.106 if inner else 0.176)
        if name.startswith("PCIE_")
        else ((0.110 if inner else 0.188) if name.startswith("DDR5_") else (0.0784 if inner else 0.130))
    )
    line = re.sub(r"\(width [\d.]+\)", f"(width {w})", line)
    if name in {"DDR5_CA2", "DDR5_CA6", "DDR5_CA10"}:
        # Translate the parallel CA runs away from the DQ meanders. Shorten
        # one vertical by exactly the amount added to the other vertical.
        return re.sub(
            r"(\((?:start|end) [\d.]+ )(18\.1|19\.1|20\.1)\)",
            lambda m: m[1] + str(int(float(m[2]) + 0.9)) + ")",
            line,
        )
    if not inner or name[:-2] not in ROUTES:
        return line
    target = ROUTES[name[:-2]]
    line = line.replace(layer, f"In{target}.Cu")
    a, c = [tuple(map(float, p.split())) for p in re.findall(r"\((?:start|end) ([^)]*)\)", line)]
    # In the BGA fan-in the P and N conductors of the two layers formerly
    # sat exactly over each other. Stagger the lanes using mirrored jogs.
    if a[0] < 72.899 or a[1] != c[1] or c[0] - a[0] < 2.0:
        return line
    center = 31.8 if name.startswith("QSFP1") else 34.2
    assert abs(abs(a[1] - center) - 0.212) < 1e-5
    d = 0.160 if target in LAYERS[::2] else -0.105
    y = a[1] + (d if a[1] > center else -d)
    path = [a, (a[0] + abs(d), y), (c[0] - abs(d), y), c]
    items = []
    for i, (start, end) in enumerate(zip(path, path[1:])):
        trace = re.sub(r"\(start [^)]*\) \(end [^)]*\)", f"(start {pt(start)}) (end {pt(end)})", line)
        if i:
            u = uuid.uuid5(uuid.NAMESPACE_URL, "nova/rev04/" + name + str(i))
            trace = re.sub(r'\(uuid "[^"]+"\)', f'(uuid "{u}")', trace)
        items.append(trace)
    return "\n".join(items)


def link_library(src):
    """Archive the actual pad geometries. Variants share a name only when identical."""
    folder = PCB.parent / "schematics" / "NOVA04.pretty"
    folder.mkdir(parents=True, exist_ok=True)
    lib = {}
    nc = []

    def footprint(m):
        block = m[0]
        name = re.search(r'\(footprint "([^"]+)"', block)[1]
        ref = re.search(r'property "Reference" "([^"]+)"', block)[1]
        head, *body = block.splitlines()
        assert not re.search(r"\(at [^ )]+ [^ )]+ [^ )]+\)", head)
        # Strip placement, board-only identifiers and net assignments.
        vis = [line for line in body if not line.startswith("\t\t(property ")]
        layer = re.search(r'\(layer "([^"]+)"\)', head)[1]
        attr = re.search(r"\(attr [^)]*\)", head)
        mod = '(layer "F.Cu") ' + (attr[0] if attr else "") + "\n" + "\n".join(vis)
        mod = re.sub(r" \((?:uuid|net|pinfunction|pintype) [^)]*\)", "", mod)
        if layer == "B.Cu":
            # The library view is from the component side.
            mod = mod.replace('"B.', '"F.')
            mod = re.sub(
                r"\((at|start|end|center|mid|xy) ([\d.-]+) ([\d.-]+)\)",
                lambda m: f"({m[1]} {m[2]} {-float(m[3]):g})",
                mod,
            )
        key = name
        if key in lib and lib[key] != mod:
            key += "_" + sha256(mod.encode()).hexdigest()[:8]
        assert lib.setdefault(key, mod) == mod
        block = block.replace(f'(footprint "{name}"', f'(footprint "NOVA04:{key}"', 1)

        # Single pad NC nets are how KiCad annotates no-connect crosses.
        def assign(m):
            line = m[0]
            if "(net " in line or not m[1]:
                return line
            assert ref in {"J1", "U8"}
            label = f"unconnected-({ref}-NC-Pad{m[1]})"
            i = 265 + len(nc)
            nc.append(f'\t(net {i} "{label}")')
            return line.replace("(uuid ", f'(net {i} "{label}") (uuid ', 1)

        return re.sub(r'(?m)^\t\t\(pad "([^"]*)".*', assign, block)

    src = re.sub(r"(?m)^\t\(footprint [^\n]*(?:\n\t\t[^\n]*)*", footprint, src)
    assert len(nc) == 16
    src = src.replace("\t(footprint ", "\n".join(nc) + "\n\t(footprint ", 1)
    for key, mod in sorted(lib.items()):
        (folder / (key + ".kicad_mod")).write_text(
            f'(footprint "{key}" (version 20241229) (generator "pcbnew") ' + mod + "\n"
        )
    table = PCB.parent / "fp-lib-table"
    record = (
        '(lib (name "NOVA04")(type "KiCad")(uri "$'
        + '{KIPRJMOD}/schematics/NOVA04.pretty")(options "")(descr "NOVA AX16 Rev 0.4 PCB land patterns"))'
    )
    if not table.exists():
        table.write_text("(fp_lib_table (version 7)\n" + record + "\n)\n")
    elif record not in table.read_text():
        raise ValueError("Unexpected footprint table, preserve existing libraries")
    return src


def alert_pullup(src):
    """DDR5 devices share an open-drain alert. Land R24 directly on its B.Cu run."""
    from rev04_schematic import uid

    fp = re.search(r'(?m)^\t\(footprint "10K_0402"[^\n]*(?:\n\t\t[^\n]*)*', src)[0]
    assert '"R1"' in fp
    fp = fp.replace("10K_0402", "1K_0402").replace('"R1"', '"R24"').replace('"F.', '"B.')
    fp = fp.replace("(at 113.5 19)", "(at 56.45 14.5)").replace(project_path("R1"), project_path("R24"))
    fp = fp.replace('(net 223 "QSPI_CS_N")', '(net 170 "DDR5_ALERT_N")').replace(
        '(net 4 "+3V3")', '(net 3 "VDDQ_DDR5_1V1")'
    )
    fp = re.sub(r'\(uuid "(.*?)"\)', lambda m: f'(uuid "{uid("R24"+m[1])}")', fp)
    fp = fp.replace(
        "(effects (font (size 0.29 0.29) (thickness 0.0406)))",
        "(effects (font (size 0.29 0.29) (thickness 0.0406)) (justify mirror))",
    )
    return (
        src
        + fp
        + "\n"
        + f'\t(segment (start 56.9 14.5) (end 56.9 13.7) (width 0.16) (layer "B.Cu") (net 3) (uuid "{uid("R24_feed")}"))\n'
        + f'\t(via (at 56.9 13.7) (size 0.4) (drill 0.2) (layers "F.Cu" "B.Cu") (net 3) (uuid "{uid("R24_via")}"))\n'
    )


def rebuild():
    assert sha256(PREV.read_bytes()).hexdigest() == PREV_SHA
    src, *zones = PREV.read_text().split("\t(zone ")
    nets = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', src))
    src = (
        src.replace("(general (thickness 1.7))", "(general (thickness 1.57))")
        .replace("REV 0.3", "REV 0.4")
        .replace("1.70 mm", "1.57 mm")
        .replace("12/18/35/70", "12/35/70")
    )
    items = []
    lines = src.splitlines()
    shift_train(lines, nets)
    lines = [part for line in lines for part in line.splitlines()]
    for i, line in enumerate(lines):
        if line.startswith("\t(segment "):
            line = segment(line, nets)
        elif line.startswith('\t(layer "In') or line.startswith('\t(layer "dielectric '):
            idx = int(re.search(r"\d+", line)[0])
            t = GAPS[idx - 1] if "dielectric" in line else CU[idx]
            line = re.sub(r"\(thickness [\d.]+\)", f"(thickness {t/1000})", line)
        elif line.startswith("\t(footprint "):
            ref = re.search(r'property "Reference" "([^"]+)"', lines[i + 1])[1]
            line += f' (path "{project_path(ref)}")'
        items.append(line)
    front = "\n".join(items) + "\n"
    assert front.count("(segment ") == 7622 + 64 + 24
    front = link_library(alert_pullup(front))
    headers = []
    for zone in zones:
        head = "\t(zone " + zone.split("\n", 1)[0]
        if '(layer "In9.Cu")' in head and "(net 3)" in head:
            # Keep U9's input notch and the complete lower slot-feed corridor.
            assert "(xy 138.3 34)" in head
            head = head.replace("(xy 138.3 34) (xy 0.55 34)", "(xy 138.3 48) (xy 0.55 48)")
        headers.append(head)
    return front, headers


def refill(front, headers):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / PCB.name
        project(path)
        for item in ("fp-lib-table", "schematics"):
            (path.parent / item).symlink_to(PCB.parent / item)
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


def validate_schematic():
    reports = MFG / "erc.json"
    subprocess.run(
        [CLI, "sch", "erc", "--severity-all", "--format", "json", "-o", str(reports), str(SCH)],
        check=True,
        cwd=ROOT,
    )
    subprocess.run(
        [
            CLI,
            "sch",
            "export",
            "netlist",
            "--format",
            "kicadxml",
            "-o",
            str(MFG / "schematic_netlist.xml"),
            str(SCH),
        ],
        check=True,
        cwd=ROOT,
    )
    cli("drc", "--schematic-parity", "--severity-all", "--format", "json", "-o", MFG / "drc_parity.json", PCB)
    sheets = json.loads(reports.read_text())["sheets"]
    fails = [i for page in sheets for i in page["violations"]]
    parity = json.loads((MFG / "drc_parity.json").read_text())
    if fails or parity["schematic_parity"] or parity["violations"] or parity["unconnected_items"]:
        raise RuntimeError(
            "Review ERC or parity", Counter(i["type"] for i in fails), len(parity["schematic_parity"])
        )


def export():
    subprocess.run(
        [CLI, "sch", "export", "pdf", "-o", str(MFG / (SCH.stem + ".pdf")), str(SCH)], check=True, cwd=ROOT
    )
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
            ROOT / f"docs/figures/render_{side}_3d_rev04.png",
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
        from rev04_schematic import generate

        generate(PCB, SCH)
        verify()
        validate_schematic()
        if args.export:
            export()
    finally:
        if created_here:
            session_file.unlink(missing_ok=True)
