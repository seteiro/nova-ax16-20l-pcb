#!/usr/bin/env python3
"""NOVA Rev 0.5 from frozen Rev 0.4. KiCad 10.0.6, Python 3.9.
--export includes CAM and renders. Use --models with cadquery-ocp 7.7.2
to also rebuild the included concept mechanical envelopes.
"""

from hashlib import sha256
from pathlib import Path
import argparse
import json
import re
import shutil
import subprocess
import tempfile
import uuid

from apply_rev02_fixes import pt, CLI, ROOT, cli
from apply_rev04_fixes import PCB as PREV
import rev04_schematic as sch
import dfm_copper_balance as dfm

PCB = PREV.with_name("pcie_accel_20l_rev05.kicad_pcb")
SCH = PCB.with_suffix(".kicad_sch")
LIB = PCB.parent / "schematics/NOVA04.pretty"
RELEASE = ROOT / "releases/rev05"
MFG = RELEASE / "manufacturing"
MECH = RELEASE / "mechanical"
MODELS = MECH / "envelopes"
FIG = ROOT / "docs/figures"
PREV_SHA = "1a639dd2f1203a9dd2f1c4a145b5563620d499dd9194afae2c5934f115966265"
DATE = "2026-12-15T00:00:00"
FP = r"(?m)^\t\(footprint [^\n]*(?:\n\t\t[^\n]*)*"
SITES = [
    (83.2, 43.3),
    (80.8, 43.3),
    (78.4, 43.3),
    (88, 43.3),
    (74, 36.3),
    (92.7, 33.1),
    (85.6, 43.3),
    (83.2, 45.2),
    (85.6, 45.2),
    (80.8, 45.2),
    (75.8, 41.2),
    (92.7, 41.5),
]
COLS = [77.2, 79.6, 82, 84.4, 86.8, 89.2]
SNAP = {(52.65, 61.95): (52.65, 61.6), (42.85, 54.3): (44.9, 54.45), (141.25, 14.76): (140.4, 13.8)}
for offset in range(0, 44, 11):
    for x, u, v in [
        (147.3, 147.16, 15.54),
        (148.1, 148.1, 15.54),
        (148.9, 149.04, 15.54),
        (150.05, 150.05, 15.4),
    ]:
        SNAP[x, 14.75 + offset] = (u, v + offset)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def uid(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "nova-ax16/rev05/" + str(key)))


def project(path):
    data = json.loads(PREV.with_suffix(".kicad_pro").read_text())
    rules = data["board"]["design_settings"]
    assert not rules["drc_exclusions"] and not path.with_suffix(".kicad_dru").exists()
    for category, file in [(rules, "drc_raw"), (data.setdefault("erc", {}), "erc")]:
        default = json.loads((ROOT / f"releases/rev04/manufacturing/{file}.json").read_text())
        category["rule_severities"] = {item["key"]: "warning" for item in default["ignored_checks"]}
    pro = path.with_suffix(".kicad_pro")
    data["meta"]["filename"] = pro.name
    pro.write_text(json.dumps(data, indent=2) + "\n")


def via(pos, net, land=0.4):
    key = f'(at {pt(pos)}) (size {land}) (drill 0.2) (layers "F.Cu" "B.Cu") (net {net})'
    return f'\t(via {key} (uuid "{uid(key)}"))\n'


def segment(line, nets):
    a, d = [tuple(map(float, p.split())) for p in re.findall(r"\((?:start|end) ([^)]*)\)", line)]
    n = nets[re.search(r"\(net (\d+)", line)[1]]
    if a in SNAP:
        return re.sub(r"\(end [^)]*\)", f"(end {pt(SNAP[a])})", line)
    if n == dfm.CORE and a[0] in COLS:
        return line.replace("(width 0.2)", "(width 0.38)")
    if n[:-2] in ("QSFP2_TX4", "QSFP2_RX3"):
        # Translate both legs' return diagonals without altering path length.
        shift = 0.90 if n[:-2] == "QSFP2_TX4" else 0.70
        line = re.sub(
            r"(\((?:start|end) )(70\.25|72\.9|73\.06|73\.165) ",
            lambda m: m[1] + f"{float(m[2]) + shift:g} ",
            line,
        )
    if n == "QSFP2_LP_MODE":
        return line.replace('"In2.Cu"', '"In16.Cu"')
    if n in {"SMB_SCL", "QSFP1_SEL_N"}:
        return line.replace('"In17.Cu"', '"In2.Cu"')
    if n == "DDR5_CA0":
        # Move the 27.782 mm run equally at both knees to avoid DQ10.
        return re.sub(
            r"(\((?:start|end) [\d.]+ )(2[123]\.4)\)", lambda m: m[1] + f"{float(m[2]) - 0.36:g})", line
        )
    if n.startswith("QSFP2_RX1_"):
        line = line.replace('"In2.Cu"', '"In3.Cu"')
    if n.startswith("QSFP2_TX2_"):
        line = line.replace('"In3.Cu"', '"In2.Cu"')
    if n.startswith("QSFP"):
        return line.replace("(width 0.13)", "(width 0.118)")
    if not n.startswith("PCIE_"):
        return line
    if '(layer "In' not in line:
        return line.replace("(width 0.176)", "(width 0.158)")
    # Both legs get a 138 um jog and an equally shortened last diagonal.
    x = min(COLS, key=lambda x: abs(x - a[0]))
    if abs(abs(x - a[0]) - 0.212) > 1e-6 or not (35.7 < d[1] < 40):
        return line
    dx = 0.138 if a[0] > x else -0.138
    if a[0] == d[0]:
        assert a[1] > 41.4
        points = [a, (a[0], 41.4), (a[0] + dx, 41.262), (a[0] + dx, d[1] - 0.138)]
    else:
        assert abs(abs(d[0] - x) - 0.8) < 1e-6
        points = [(a[0] + dx, a[1] - 0.138), d]
    items = []
    for i, (u, v) in enumerate(zip(points, points[1:])):
        track = re.sub(r"\(start [^)]+\) \(end [^)]+\)", f"(start {pt(u)}) (end {pt(v)})", line)
        if i:
            track = re.sub(r'\(uuid "[^"]+"\)', f'(uuid "{uid(track)}")', track)
        items.append(track)
    return "\n".join(items)


def enriched(src):
    for i, (x, y) in enumerate(SITES, 463):
        ref = "C" + str(i)
        old = "C418" if i < 469 else "C424"
        fp = next(m[0] for m in re.finditer(FP, src) if f'"Reference" "{old}"' in m[0])
        fp = fp.replace(sch.project_path(old), sch.project_path(ref)).replace(f'"{old}"', f'"{ref}"')
        fp = re.sub(r"\(at [^)]+\)", f"(at {pt((x, y))})", fp, count=1)
        fp = re.sub(r'\(uuid "(.*?)"\)', lambda m: f'(uuid "{uid(ref + m[1])}")', fp)
        src += fp + "\n" + via((x - 0.4, y), 2) + via((x + 0.4, y), 1)
    for x in COLS:
        for y in [35.8, 36.6, 37.4, 38.2, 39, 39.8]:
            src += via((x, y), 2, 0.375)
    return src


def outline(fp, ref):
    item = dfm.parse("(kicad_pcb " + fp + ")")[1]
    bounds = []
    for pad in dfm.children(item, "pad"):
        x, y = dfm.xy(pad)
        w, h = dfm.xy(pad, "size")
        bounds.append((x - w / 2, y - h / 2, x + w / 2, y + h / 2))
    fab = []
    for rect in dfm.children(item, "fp_rect"):
        if dfm.prop(rect, "layer").endswith(".Fab"):
            ux, uy = dfm.xy(rect, "start")
            vx, vy = dfm.xy(rect, "end")
            fab.append((min(ux, vx), min(uy, vy), max(ux, vx), max(uy, vy)))
    if ref.startswith("Q"):
        fab = [(-1.65, -1.65, 1.65, 1.65)]
    if ref in ("U15", "U16"):
        fab = [(-0.8, -1.5, 0.8, 1.5)]
    if ref.startswith("H"):
        bounds = [(-2.4, -2.4, 2.4, 2.4)]

    def union(items):
        return tuple((min if i < 2 else max)(v[i] for v in items) for i in range(4))

    margin = 0.075 if ref[0] in "CRDL" else 0.15
    if ref in ("J2", "J3", "Q1", "Q2") or "0306" in fp.splitlines()[0]:
        margin = 0.06
    box = union(bounds + fab)
    outer = tuple(round(v + (-margin if i < 2 else margin), 5) for i, v in enumerate(box))
    return outer, union(fab) if fab else None


def footprint(fp, library, models):
    ref = re.search(r'property "Reference" "([^"]+)"', fp)[1]
    key = fp.split('"')[1].split(":")[1]
    if ref in ("J2", "J3"):
        fp = fp.replace("(attr smd)", "(attr through_hole)")
    if ref in ("C110", "C114"):
        # Canonical 0306 pad order. These nonpolar parts had the opposite
        # numbering to C418-429. Keep each physical copper net unchanged.
        a, b = re.findall(r"(?m)^\t\t\(pad .*", fp)
        fp = fp.replace(
            a + "\n" + b, b.replace('pad "2"', 'pad "1"') + "\n" + a.replace('pad "1"', 'pad "2"')
        )
        key += "_1ac39ad3"
    name = "rev05_" + key
    fp = re.sub(r'^\t\(footprint "[^"]+"', f'\t(footprint "NOVA04:{name}"', fp)
    side = re.search(r'\(layer "(.)\.Cu"', fp)[1]
    box, body = outline(fp, ref)
    if ref in ("J2", "J3"):
        # Follow the cage wall and step around each protruding shield pin.
        edge = [(-38.68, 9.58)]
        for x in (-35.5, -28.6, -16.3, -5.8, 1.9):
            edge.extend([(x - 0.72, 9.58), (x - 0.72, 9.9), (x + 0.72, 9.9), (x + 0.72, 9.58)])
        edge.append((5.48, 9.58))
        pts = " ".join(f"(xy {pt(q)})" for q in edge + [(x, -y) for x, y in edge[::-1]])
        fp = (
            fp[:-1]
            + f'\n\t\t(fp_poly (pts {pts}) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "{uid(ref + "F")}")))'
        )
    for face in "" if ref in ("J2", "J3") else "FB" if ref == "J1" or ref.startswith("H") else side:
        if ref.startswith("H"):
            fp = (
                fp[:-1]
                + f'\n\t\t(fp_circle (center 0 0) (end 2.5 0) (stroke (width 0.05) (type default)) (fill none) (layer "{face}.CrtYd") (uuid "{uid(ref + face)}")))'
            )
            continue
        fp = (
            fp[:-1]
            + f'\n\t\t(fp_rect (start {pt(box[:2])}) (end {pt(box[2:])}) (stroke (width 0.05) (type default)) (fill none) (layer "{face}.CrtYd") (uuid "{uid(ref + face)}")))'
        )
    if body and ("(model " not in fp or "0306" in key):
        fp = re.sub(r"\n\t\t\(model .*", "", fp)
        model_name = "0306" if "0306" in key else key
        models[model_name] = (ref, body)
        model = "$" + "{KIPRJMOD}/../releases/rev05/mechanical/envelopes/" + model_name + ".step"
        fp = (
            fp[:-1]
            + f'\n\t\t(model "{model}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))'
        )
    # Add only rev05_* names in the existing KiCad library namespace.
    head, *body = fp.splitlines()
    attr = re.search(r"\(attr [^)]*\)", head)
    mod = (
        '(layer "F.Cu") '
        + (attr[0] if attr else "")
        + "\n"
        + "\n".join(v for v in body if not v.startswith("\t\t(property "))
    )
    mod = re.sub(r' \((?:uuid|net|pinfunction|pintype) (?:[^")]|"[^"]*")*\)', "", mod)
    if side == "B":
        mod = mod.replace('"B.', '"F.')
        mod = re.sub(
            r"\((at|start|end|center|mid|xy) ([\d.-]+) ([\d.-]+)\)",
            lambda m: f"({m[1]} {m[2]} {-float(m[3]):g})",
            mod,
        )
    if name in library and library[name] != mod:
        fp = fp.replace("NOVA04:" + name + '"', "NOVA04:" + name + '_B"')
        name += "_B"
    assert library.setdefault(name, mod) == mod, (name, ref)
    return fp


def rebuild(make_models=False):
    assert digest(PREV) == PREV_SHA
    src, *zones = PREV.read_text().split("\t(zone ")
    src = enriched(src.replace("REV 0.4", "REV 0.5"))
    src = re.sub(r'(?m)^\t\(gr_line \(start (75.16|92.84) 41.84\).*"B.SilkS".*\n', "", src)
    src = src.replace("(at 84 43.88 0)", "(at 84 47.25 0)")
    nets = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', src))
    src = (
        "\n".join(
            segment(line, nets) if line.startswith("\t(segment ") else line for line in src.splitlines()
        )
        + "\n"
    )
    library, models = {}, {}
    src = re.sub(FP, lambda m: footprint(m[0], library, models), src)
    for name, mod in sorted(library.items()):
        (LIB / (name + ".kicad_mod")).write_text(
            f'(footprint "{name}" (version 20241229) (generator "pcbnew") ' + mod + "\n"
        )
    if make_models:
        envelopes(models)
    return src, ["\t(zone " + z.split("\n", 1)[0] for z in zones]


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


def schematics():
    # Reuse the frozen symbol generator in a private directory. Cross-check
    # its symbol definitions before binding to the existing shared namespace.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / SCH.name
        old = sch.railbank

        def bank(d, refs, y, ncols=15, dy=20):
            old(d, refs, y, 20 if ncols == 17 else 18 if ncols == 14 else ncols, dy)

        sch.railbank = bank
        try:
            sch.generate(PCB, root)
        finally:
            sch.railbank = old
        assert (root.parent / "schematics/NOVA04.kicad_sym").read_bytes() == (
            LIB.parent / "NOVA04.kicad_sym"
        ).read_bytes()
        for path in [root, *sorted((root.parent / "schematics").glob("rev04_*.kicad_sch"))]:
            target = SCH if path == root else LIB.parent / path.name.replace("rev04_", "rev05_")
            content = (
                path.read_text()
                .replace("rev04_", "rev05_")
                .replace("REV 0.4", "REV 0.5")
                .replace('(rev "0.4")', '(rev "0.5")')
            )
            content = content.replace(
                "80 MLCCs and 4 controlled-ESR", "80 bulk + 12 local MLCCs and 4 controlled-ESR"
            )
            content = content.replace("20 degree bevel", "selective hard gold, 20 degree bevel")
            target.write_text(content)


def canonical_step(content):
    """OpenCascade enumerates presentation sets in pointer order. Canonicalize
    only the final style graph, preserving geometry, links and STEP syntax."""
    match = re.search(rb"(?m)^#(\d+) = MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION", content)
    assert match
    tail = content[match.start() :].split(b"ENDSEC;")[0]
    entities = {int(k): re.sub(rb"\s+", b"", v) for k, v in re.findall(rb"#(\d+) = (.*?);", tail, re.S)}
    initial = int(match[1])
    assert sorted(entities) == list(range(initial, initial + len(entities)))
    mapping = {}

    def visit(i):
        if i < initial or i in mapping:
            return
        mapping[i] = initial + len(mapping)
        for k in re.findall(rb"#(\d+)", entities[i]):
            visit(int(k))

    groups = [i for i, v in entities.items() if v.startswith(b"MECHANICAL_DESIGN_")]

    def by_target(i):
        return int(re.findall(rb"#(\d+)", entities[i])[-1])

    for i in sorted(groups, key=by_target):
        visit(i)
    assert len(mapping) == len(entities)

    def ref(m):
        k = int(m[1])
        return b"#%d" % mapping.get(k, k)

    items = []
    for i, j in mapping.items():
        line = b"#%d = " % j + re.sub(rb"#(\d+)", ref, entities[i]) + b";"
        items.append(line.replace(b",#", b",\n  #") if len(line) > 128 else line)
    return content[: match.start()] + b"\n".join(items) + b"\nENDSEC;\nEND-ISO-10303-21;\n"


def canonical_ipc(data):
    """Normalize exporter order of sets/dictionaries. Do not sort contour vertices."""
    from lxml import etree as ET

    ns = "{http://webstds.ipc.org/2581}"
    root = ET.fromstring(data, ET.XMLParser(remove_blank_text=True))

    def token(el):
        return ET.tostring(el, with_tail=False)

    for tag, ref in [("LineDesc", "LineDescRef"), ("User", "UserPrimitiveRef")]:
        entries = list(root.iter(ns + "Entry" + tag))
        ordered = sorted(entries, key=lambda e: token(e[0]))
        mapping = {}
        for i, e in enumerate(ordered, 1):
            old = e.get("id")
            mapping[old] = old.rsplit("_", 1)[0] + "_" + str(i)
            e.set("id", mapping[old])
        for e in root.iter(ns + ref):
            e.set("id", mapping[e.get("id")])
        if ordered:
            ordered[0].getparent()[:] = ordered
    for tag, sub in [("Set", "Pad"), ("Set", "Features"), ("LayerFeature", "Set"), ("Avl", "AvlItem")]:
        for node in root.iter(ns + tag):
            children = node.findall(ns + sub)
            if len(children) > 1:
                new = iter(sorted(children, key=token))
                node[:] = [next(new) if e.tag == ns + sub else e for e in node]
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True, pretty_print=True)


def normalize_step(file):
    content = file.read_bytes()
    assert content.startswith(b"ISO-10303-21;") and b"END-ISO-10303-21;" in content
    assert b"MANIFOLD_SOLID_BREP" in content
    content = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", DATE.encode(), content)
    file.write_bytes(canonical_step(content))


def envelopes(models):
    """Nominal Fab envelopes and simplified terminals, not vendor mechanical data."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Pnt, gp_Ax2, gp_Dir
    from OCP.XCAFDoc import XCAFDoc_DocumentTool as D, XCAFDoc_ColorType as CT
    from OCP.TDocStd import TDocStd_Document
    from OCP.TCollection import TCollection_ExtendedString as ES
    from OCP.TDataStd import TDataStd_Name
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB

    MODELS.mkdir(parents=True, exist_ok=True)
    dark = (0.019, 0.026, 0.034)
    metal = (0.36, 0.39, 0.42)
    gold = (0.92, 0.57, 0.16)
    slate = (0.12, 0.145, 0.18)
    rows = ["model,width_mm,depth_mm,height_mm,source"]
    for name, (ref, (x, y, u, v)) in sorted(models.items()):
        doc = TDocStd_Document(ES("XmlXCAF"))
        st = D.ShapeTool_s(doc.Main())
        ct = D.ColorTool_s(doc.Main())
        w, d = u - x, v - y
        y = -v
        top = 0.0

        def add(shape, color):
            label = st.AddShape(shape, False)
            TDataStd_Name.Set_s(label, ES(name))
            ct.SetColor(label, Quantity_Color(*color, Quantity_TOC_RGB), CT.XCAFDoc_ColorSurf)

        def box(a, b, z, dx, dy, h, color):
            nonlocal top
            top = max(top, z + h)
            add(BRepPrimAPI_MakeBox(gp_Pnt(a, b, z), dx, dy, h).Shape(), color)

        def dot(a, b, z, r, h, color):
            add(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(a, b, z), gp_Dir(0, 0, 1)), r, h).Shape(), color)

        if ref in ("J2", "J3"):
            # Open cage, receptacle block, symmetric folded side walls.
            for yy in (y, y + d - 0.35):
                box(x, yy, 0, w, 0.35, 8.9, metal)
            box(x, y, 8.9, w, d, 0.3, metal)
            box(x, y + 0.35, 0.1, w - 9, d - 0.7, 0.3, metal)
            box(x + w - 9, y + 0.35, 0.2, 9, d - 0.7, 8.6, dark)
            box(x + w - 9.05, y + 1.5, 3.8, 0.05, d - 3, 0.7, gold)
            for j in range(7):
                for k in range(5):
                    box(x + 2 + k * 6.5, y + 3.45 + j * 2, 9.2, 4.4, 0.57, 0.025, dark)
            for k in range(5):
                box(x + 0.8 + k * 6.6, y + 0.5, 9.2, 3.7, 1.2, 0.08, slate)
                box(x + 0.8 + k * 6.6, y + d - 1.7, 9.2, 3.7, 1.2, 0.08, slate)
        elif ref == "J5":
            box(x, y, 0, w, d, 2, dark)
            for i in range(5):
                box(x + (w - 0.6) * i / 4, y, 2, 0.6, d, 10, dark)
            for j in range(3):
                box(x, y + (d - 0.6) * j / 2, 2, w, 0.6, 10, dark)
            for i in range(4):
                for j in range(2):
                    box(-6.6 + 4.2 * i, -2.4 + 4.2 * j, 2, 0.6, 0.6, 8, metal)
        elif ref == "J4":
            box(x, y, 0, w, d, 1.5, dark)
            for i in range(2):
                for j in range(5):
                    box(-0.815 + i * 1.27, -2.72 + j * 1.27, 1.5, 0.36, 0.36, 3.2, gold)
        elif ref == "U1":
            box(x, y, 0.22, w, d, 0.48, (0.008, 0.11, 0.094))
            box(x + 0.65, y + 0.65, 0.70, w - 1.3, d - 1.3, 0.68, slate)
            box(x + 1.5, y + 1.5, 1.38, w - 3, d - 3, 0.66, metal)
            dot(x + 0.55, y + d - 0.55, 0.7, 0.23, 0.03, gold)
        elif ref.startswith("L"):
            box(x, y, 0.08, w, d, 3.92, (0.08, 0.09, 0.10))
            box(x + 0.22, y + 0.22, 4, w - 0.44, d - 0.44, 0.16, slate)
        elif ref.startswith("D") or name == "0306":
            colors = {
                "BLUE": (0.005, 0.19, 1.0),
                "AMBER": (0.94, 0.36, 0.01),
                "GREEN": (0.04, 0.88, 0.06),
                "WHITE": (0.96, 0.93, 0.85),
            }
            box(
                x + w * 0.19, y, 0.025, w * 0.62, d, 0.55, colors.get(name.split("_")[0], (0.42, 0.24, 0.085))
            )
            for a in (x, x + w * 0.81):
                box(a, y, 0, w * 0.19, d, 0.60, metal)
        else:
            h = 1.1 if "DDR" in name else 1.4 if ref == "U7" else 0.96
            box(x, y, 0.08, w, d, h, metal if ref == "Y1" else dark)
            dot(x + 0.57, y + d - 0.57, h + 0.08, 0.17, 0.01, metal if ref != "Y1" else dark)
        file = MODELS / (name + ".step")
        out = STEPCAFControl_Writer()
        assert out.Transfer(doc)
        out.Write(str(file))
        normalize_step(file)
        rows.append(f"{name},{w:g},{d:g},{top:g},concept envelope")
    (MODELS / "dimensions.csv").write_text("\n".join(rows) + "\n")


def scrub(path):
    """Use a declared release epoch for volatile metadata, never alter board data."""
    data = path.read_bytes()
    if path.suffix == ".pdf":
        data = re.sub(
            rb"/CreationDate \(D:\d{4}(?::\d\d){5}\)", b"/CreationDate (D:2026:12:15:00:00:00)", data
        )
    else:
        data = data.replace(str(ROOT).encode() + b"/", b"")
        data = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", DATE.encode(), data)
        data = re.sub(rb"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", DATE.replace("T", " ").encode(), data)
    assert str(Path.home()).encode() not in data
    if path.parent.name == "ipc2581":
        data = canonical_ipc(data)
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
        assert not any(
            r[k] for k in ["ignored_checks", "violations", "unconnected_items", "schematic_parity"]
        )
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
    step = MECH / "nova_ax16_20l_rev05.step"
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
    for side in ("top", "bottom"):
        if not render and (FIG / f"render_{side}_3d_rev05.png").exists():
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
            FIG / f"render_{side}_3d_rev05.png",
            PCB,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", action="store_true")
    parser.add_argument("--export", action="store_true")
    parser.add_argument(
        "--render",
        action="store_true",
        help="With --export, retrace stochastic KiCad PNGs even when already present",
    )
    args = parser.parse_args()
    prl = PCB.with_suffix(".kicad_prl")
    existing = prl.exists()
    try:
        refill(*rebuild(args.models))
        schematics()
        verify()
        if args.export:
            export(args.render)
    finally:
        if not existing:
            prl.unlink(missing_ok=True)
