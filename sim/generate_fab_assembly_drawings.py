#!/usr/bin/env python3
"""Build the Rev 0.5 review drawings, IPC-D-356A and U1 pin list.

Run python3 sim/generate_fab_assembly_drawings.py with requirements.txt,
ReportLab 3.6.13 and KiCad CLI 10.0.6 (PATH or KICAD_CLI). Only the four
deliverables are written. Geometry and fill readback use the project parser.

Bank means the four labelled schematic blocks, not vendor I/O banks.
Direction is the KiCad electrical pin type. Diff_Pair is the shared net
stem, or '-' for single-ended pins. Layer_Fanout describes the initial
escape at the ball, not the layer list of the whole net. For centred
vias, list the attached signal segment or inner power planes. For a
surface breakout, report F.Cu even if the trace later changes layer.
"""
import sys

sys.dont_write_bytecode = True

from collections import Counter, defaultdict
import csv
from hashlib import sha256
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import shapely as sh
from scipy.spatial import cKDTree
from matplotlib import get_data_path
from reportlab import rl_config
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from dfm_copper_balance import parse, child, children, prop, xy
from eval_rev02_compare import Geometry

ROOT = Path(__file__).resolve().parents[1]
BASE = "pcie_accel_20l_rev05"
PCB = ROOT / "hardware" / (BASE + ".kicad_pcb")
SCH = PCB.with_suffix(".kicad_sch")
MFG = ROOT / "releases/rev05/manufacturing"
BOM = ROOT / "bom/bom_jlcpcb_rev05.csv"
PINOUT = ROOT / "docs/PINOUT_NOVA_AX16.csv"
DIGEST = "90b9ac7ad349201c67c77f478d86bf69ef9c7d37b8a5b1f6ec9ff36e76cb0536"
CANDIDATE, CONCEPT, DNI, FEATURE = "CANDIDATE_REVIEW", "CONCEPT_PLACEHOLDER", "DNP_REDESIGN", "PCB_FEATURE"
WIDTH, HEIGHT = 167.65, 68.90


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def cli(*args):
    exe = os.getenv("KICAD_CLI") or shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
    return subprocess.check_output([exe, *args], cwd=ROOT, text=True).strip()


def electrical_test(board, work):
    """Compare the fixed-column KiCad export to individual pads and vias."""
    fp = work / (BASE + ".d356")
    # Isolate the CLI so its project-local preferences stay in the temp folder.
    shutil.copyfile(PCB, work / PCB.name)
    cli("pcb", "export", "ipcd356", "-o", fp, work / PCB.name)
    raw = fp.read_bytes()
    lines = raw.decode("ascii").splitlines()
    check(lines[:3] == ["P  CODE 00", "P  UNITS CUST 0", "P  arrayDim   N"] and lines[-1] == "999",
          "Unexpected KiCad test file control records")
    # KiCad uppercases and keeps the rightmost 14 characters. Fail on aliases.
    aliases = {n.upper()[-14:]: n for n in board.nets.values() if n}
    check(len(aliases) == len(board.nets) - 1 == 280, "Non-unique IPC net names")
    entries = [(ref, p) for ref, part in board.parts.items() for p in part.pads]
    entries.extend(("VIA", v) for v in board.vias)
    expected = {}
    for ref, p in entries:
        code = "367" if p.layer == "NPTH" else "317" if p.drill else "327"
        access = {"F.Cu": "01", "B.Cu": "20"}.get(p.layer, "00")
        # Units are 0.0001 inch, Y positive up. Key by XY to distinguish vias.
        key = (code, p.net.upper()[-14:] or "N/C", ref, p.number, access,
               round(p.pos[0] / .00254), round(-p.pos[1] / .00254))
        check(key not in expected, f"Duplicate test feature {key}")
        expected[key] = p
    sites = lines[3:-1]
    check(Counter(s[:3] for s in sites) == {"317": 2284, "327": 2286, "367": 4}, "IPC site counts")
    for s in sites:
        key = (s[:3], s[3:17].strip(), s[20:26].strip(), s[27:31].strip(),
               s[39:41], int(s[42:49]), int(s[50:57]))
        check(key in expected, f"Unmatched KiCad test record {key}")
        pad = expected.pop(key)
        if pad.drill:
            check(int(s[33:37]) == round(pad.drill / .00254), f"Drill mismatch {key}")
    check(not expected and {s[3:17].strip() for s in sites} == set(aliases) | {"N/C"}, "Incomplete test coverage")
    # Preserve every CLI byte. KiCad 10 starts with parameters and omits a title.
    comments = ["C  IPC-D-356A  NOVA AX16  REV 0.5  KICAD 10.0.6  ENGINEERING REVIEW",
                "C  280 NETS  2324 NUMBERED PADS  2246 VIAS  4 NPTH  4574 RECORDS",
                "C  NET NAME CROSS-REFERENCE  IPC / CAD"]
    comments.extend(f"C  {key:<14} / {net}" for key, net in sorted(aliases.items()) if key != net)
    fp.write_bytes(("\n".join(comments) + "\n").encode("ascii") + raw)
    check(fp.read_bytes().startswith(b"C  IPC-D-356A") and fp.read_bytes().rstrip().endswith(b"999"), "IPC framing")
    print(f"IPC-D-356A: {len(aliases)} nets, {len(sites)} checked records")
    return fp


def schematic_pins(work):
    xml = work / "pins.xml"
    shutil.copyfile(SCH, work / SCH.name)
    sheets = work / "schematics"
    sheets.mkdir()
    for file in (SCH.parent / "schematics").glob("rev05_*.kicad_sch"):
        shutil.copyfile(file, sheets / file.name)
    cli("sch", "export", "netlist", "--format", "kicadxml", "-o", xml, work / SCH.name)
    root = ET.parse(xml)
    check(root.findtext(".//comp[@ref='U1']/value") == "NOVA_AX16_BGA400", "Schematic U1 identity")
    pins = {}
    for net in root.findall(".//nets/net"):
        for node in net.findall("node[@ref='U1']"):
            ball = node.get("pin")
            check(ball not in pins, f"Duplicate schematic ball {ball}")
            pins[ball] = net.get("name"), node.get("pintype")
    # Block names appear as sheet text. Use the actual symbol's four pairs
    # of pin columns, including the power pins distributed across blocks.
    source = (SCH.parent / "schematics/rev05_ASIC.kicad_sch").read_text()
    headings = re.findall(r'\(text "(PCIe Gen5 x16|DDR5 x32|2 x QSFP28|Clocks and control)"', source)
    symbol = source.split('(symbol "U1_1_1"', 1)[1].split("\n", 1)[0]
    cols = re.findall(r'\(pin \w+ line \(at ([-.\d]+) [^()]+\).*?\(number "([A-Y]\d+)"', symbol)
    positions = sorted({float(x) for x, _ in cols})
    check(len(positions) == 8 and len(headings) == 4, "Unexpected U1 block layout")
    bank = {ball: headings[positions.index(float(x)) // 2] for x, ball in cols}
    check(len(pins) == len(cols) == 400 and bank.keys() == pins.keys()
          and sorted(Counter(bank.values()).values()) == [100] * 4, "Schematic U1 groups")
    return pins, bank


def group(net):
    if net == "GND":
        return "Ground"
    if net in ("VCCINT_0V85", "VDDQ_DDR5_1V1"):
        return "Core supply" if net.startswith("VCC") else "DDR5 supply"
    match = re.match(r"((?:PCIE|QSFP[12])_(?:RX|TX)|DDR5_(?:DQS|DQ|CA|CK))", net)
    if match:
        return match[1]
    if net.startswith(("REF", "PCIE_REFCLK")):
        return "Reference clock"
    return {"PCIE": "PCIe sideband", "DDR5": "DDR5 control", "QSFP": "QSFP management",
            "SMB": "SMBus", "JTAG": "JTAG", "QSPI": "QSPI", "LED": "Status LED",
            "VR": "Regulator status"}[net.split("_")[0]]


def pinout(board, work):
    pins, bank = schematic_pins(work)
    part = board.parts["U1"]
    grid = [f"{row}{col}" for row in "ABCDEFGHJKLMNPRTUVWY" for col in range(1, 21)]
    pads = {p.number: p for p in part.pads}
    check(part.value == "NOVA_AX16_BGA400" and len(part.pads) == 400
          and set(grid) == pads.keys() == pins.keys(), "U1 ball matrix mismatch")
    layers, front = defaultdict(set), defaultdict(list)
    for layer, tracks in board.tracks.items():
        for a, b, width, net in tracks:
            for pos in (a, b):
                layers[net, pos].add(layer)
            if layer == "F.Cu":
                front[net].append((sh.LineString([a, b]), width))
    vias = {(v.net, v.pos) for v in board.vias}
    planes = [(l, n, fill) for l in board.layers[1:-1] for n, fill, _ in board.zones[l]]
    names = {p.net for p in part.pads}
    counts = Counter()
    path = work / PINOUT.name
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow("Ball Net Bank Signal_Group Direction Diff_Pair Layer_Fanout Notes".split())
        for ball in grid:
            p = pads[ball]
            net, direction = pins[ball]
            check(p.net == net and direction, f"U1.{ball} differs from schematic")
            stem = net[:-2]
            paired = net.endswith(("_P", "_N")) and {stem + "_P", stem + "_N"} <= names
            pair = stem if paired else "-"
            if paired:
                counts[pair] += 1
            if (net, p.pos) in vias:
                if direction == "power_in":
                    out = [l for l, n, fill in planes if n == net and fill.covers(sh.Point(p.pos))]
                else:
                    out = sorted(layers[net, p.pos], key=board.layers.index)
                check(out and "F.Cu" not in out, f"Missing via escape for U1.{ball}")
                launch = "F.Cu via-in-pad"
            else:
                # Some ground tracks run across the ball rather than ending there.
                check(any(line.distance(sh.Point(p.pos)) <= (p.size[0] + w) / 2
                          for line, w in front[net]), f"No trace at U1.{ball}")
                out, launch = ["F.Cu"], "Surface escape"
            note = f"{launch} / concept pinout"
            if paired:
                note += " / " + net[-1]
            writer.writerow([ball, net, bank[ball], group(net), direction, pair, "|".join(out), note])
    rows = read_csv(path)
    check(len(rows) == 400 and all(all(row.values()) for row in rows)
          and len(counts) == 56 and set(counts.values()) == {2}, "Pin table completeness")
    print(f"U1: {len(rows)} balls matched, {len(counts)} differential pairs")
    return path


def manufacturing_data(board, tree):
    status = {}
    for row in read_csv(BOM):
        for ref in row["Designator"].split(","):
            check(ref not in status and row["Comment"] == board.parts[ref].value, f"BOM mismatch {ref}")
            status[ref] = row["Status"]
    check(status.keys() == board.parts.keys() and Counter(status.values()) ==
          {CANDIDATE: 441, CONCEPT: 13, DNI: 8, FEATURE: 5}, "Rev 0.5 BOM disposition")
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
    cad = [("NPTH" if p.layer == "NPTH" else "PTH", p.drill, *p.pos)
           for p in board.vias + board.pads if p.drill]
    # Excellon rounds half-micron ties differently from Python. Check 1:1
    # positions at file resolution rather than re-rounding the input CAD.
    distance, indexes = cKDTree([row[2:] for row in cad]).query([row[2:] for row in hits], p=math.inf)
    check(len(hits) == len(cad) == len(set(indexes)) and max(distance) <= .000501 and
          all(row[:2] == cad[i][:2] for row, i in zip(hits, indexes)), "Excellon drill mismatch")
    via = {(v.net, *v.pos, v.drill) for v in board.vias}

    def sites(table, expected):
        rows = read_csv(MFG / (table + "_TABLE.csv"))
        index = {(r["net"], float(r["X_mm"]), float(r["Y_down_mm"]), float(r["hole_mm"])): r for r in rows}
        check(len(rows) == len(index) == expected and index.keys() <= via, table + " site mismatch")
        return index

    cuts, caps = sites("BACKDRILL", 102), sites("VIPPO", 1471)
    check(len(cuts.keys() & caps.keys()) == 56 and
          Counter(r["entry_side"] for r in cuts.values()) == {"B": 90, "F": 12}, "Process overlap")
    return status, frames, hits, cuts, caps


# Drawing tools. Coordinates and type sizes are paper millimetres, Y down.
INK, MUTED, RULE = "#132B42", "#466273", "#9DB5C1"
TEAL, PALE, SURFACE = "#006B70", "#E4F3F0", "#F6FAFB"
GOLD, AU = "#925811", "#F1CD76"
BLUE, ICE = "#2E5795", "#E4ECFA"
RED, ROSE = "#AA341A", "#FDEDE3"
WHITE, PIN = "#FFFFFF", "#D03346"


class Sheet:
    def __init__(self, path, title, large=False):
        self.k = 2 if large else 1
        self.w, self.h = (1189, 841) if large else (594, 420)
        self.c = Canvas(str(path), pagesize=(self.w * mm, self.h * mm), invariant=1, pageCompression=1)
        self.c.setTitle("NOVA AX16 / Rev 0.5 / " + title)
        self.c.setAuthor("NOVA AX16 Engineering")
        self.c.setSubject("Engineering review only / PCB SHA-256 " + DIGEST)
        self.boxes = []

    def start(self, heading, section, index):
        c, k = self.c, self.k
        self.boxes.clear()
        c.translate(0, self.h * mm)
        c.scale(mm, -mm)
        c.setLineJoin(1)
        self.rect(8*k, 8*k, self.w-16*k, self.h-16*k, INK, width=.45*k)
        self.line(8*k, 33*k, self.w-8*k, 33*k, INK, .45*k)
        for i in range(3):
            a = (16 + 3.5*i)*k
            self.polygon([(a, 25*k), (a+2.45*k, 25*k), (a+6.8*k, 16*k), (a+4.35*k, 16*k)], None, TEAL)
        self.text(34*k, 20.5*k, "NOVA  AX16", 6.4*k, bold=True)
        self.line(85*k, 14*k, 85*k, 27*k, RULE, .35*k)
        self.text(93*k, 20.5*k, heading, 6.1*k, bold=True)
        self.text(401*k, 20.5*k, section, 3.5*k, TEAL, True, "right")
        self.rect(414*k, 14*k, 120*k, 13*k, None, ROSE)
        self.text(474*k, 20.5*k, "ENGINEERING HOLD   /   DO NOT BUILD", 3.55*k, RED, True, "center")
        self.text(578*k, 20.5*k, index, 4.6*k, INK, True, "right")

    def end(self):
        self.c.showPage()

    def line(self, x, y, u, v, color=RULE, width=.22, dash=None):
        c = self.c
        c.setStrokeColor(HexColor(color))
        c.setLineWidth(width)
        if dash:
            c.setDash(dash)
        c.line(x, y, u, v)
        if dash:
            c.setDash([])

    def paint(self, stroke, fill, width):
        if stroke:
            self.c.setStrokeColor(HexColor(stroke))
            self.c.setLineWidth(width)
        if fill:
            self.c.setFillColor(HexColor(fill))
        return dict(stroke=int(bool(stroke)), fill=int(bool(fill)))

    def rect(self, x, y, w, h, stroke=INK, fill=None, width=.24, radius=0):
        opts = self.paint(stroke, fill, width)
        if radius:
            self.c.roundRect(x, y, w, h, radius, **opts)
        else:
            self.c.rect(x, y, w, h, **opts)

    def circle(self, x, y, r, stroke=INK, fill=None, width=.24):
        self.c.circle(x, y, r, **self.paint(stroke, fill, width))

    def polygon(self, points, stroke=INK, fill=None, width=.24):
        path = self.c.beginPath()
        path.moveTo(*points[0])
        for p in points[1:]:
            path.lineTo(*p)
        path.close()
        self.c.drawPath(path, **self.paint(stroke, fill, width))

    def text(self, x, y, value, size=3.4, color=INK, bold=False, align="left",
             limit=None, vertical=False, bg=None):
        """Keep all text searchable. Guard its extents, including rotated refs."""
        s = str(value)
        face = "NVB" if bold else "NVR"
        length = pdfmetrics.stringWidth(s, face, size)
        stretch = min(1., limit / length) if limit else 1.
        check(stretch >= .66, f"Narrow text {s!r} at {x},{y}: {stretch:.2f}")
        w = length * stretch
        offset = {"left": 0, "center": -.5, "right": -1}[align] * w
        half = size * .50
        if vertical:
            box = (x-half, y-offset-w, x+half, y-offset)
        else:
            box = (x+offset, y-half, x+offset+w, y+half)
        x0, y0, x1, y1 = box
        check(x0 > 8*self.k and y0 > 8*self.k and x1 < self.w-8*self.k and y1 < self.h-8*self.k,
              f"Off sheet: {s} at {box}")
        for (a, b, d, e), label in self.boxes:
            if x0 < d and x1 > a and y0 < e and y1 > b:
                raise ValueError(f"Text overlap: {label} / {s} at {box}")
        self.boxes.append((box, s))
        c = self.c
        c.saveState()
        c.translate(x, y)
        if vertical:
            c.rotate(-90)
        if bg:
            self.rect(offset-size*.10, -size*.51, w+size*.20, size*1.02, None, bg)
        c.translate(offset, 0)
        c.scale(stretch, -1)
        c.setFillColor(HexColor(color))
        c.setFont(face, size)
        c.drawString(0, -.35*size, s)
        c.restoreState()

    def section(self, x, y, width, num, heading, right=""):
        k = self.k
        self.text(x, y, num, 4*k, TEAL, True)
        self.text(x+10*k, y, heading, 4*k, INK, True)
        if right:
            self.text(x+width, y, right, 3*k, MUTED, True, "right")
        self.line(x, y+5*k, x+width, y+5*k, TEAL, .45*k)

    def table(self, x, y, widths, rows, height=8., size=3.25, indent=2.):
        for i, row in enumerate(rows):
            top = y + i*height
            if i == 0 or i % 2:
                self.rect(x, top, sum(widths), height, None, PALE if not i else SURFACE)
            px = x
            for item, w in zip(row, widths):
                if item:
                    self.text(px+indent, top+height/2, item, size, TEAL if not i else INK, i == 0,
                              limit=w-indent*1.6)
                px += w
        self.line(x, top+height, x+sum(widths), top+height)

    def title_block(self, code, title, scale, index):
        k = self.k
        x, y = self.w-196*k, self.h-62*k
        self.rect(x, y, 188*k, 54*k, INK, width=.4*k)
        self.rect(x, y, 188*k, 14*k, None, INK)
        self.text(x+4*k, y+7*k, title, 4.2*k, WHITE, True)
        self.text(x+184*k, y+7*k, "Rev 0.5", 4.1*k, WHITE, True, "right")
        for v in (29, 41):
            self.line(x, y+v*k, x+188*k, y+v*k, MUTED, .24*k)
        self.text(x+4*k, y+21.5*k, "NOVA  AX16   /   " + code, 4.15*k, INK, True)
        self.text(x+184*k, y+21.5*k, "production_ready=false", 3.8*k, RED, True, "right")
        for dx, val in [(4, "2026-12-15"), (42, "mm"), (65, "SCALE  " + scale),
                        (112, "A0" if k == 2 else "A2"), (135, "SHEET  " + index)]:
            self.text(x+dx*k, y+35*k, val, 3.45*k, INK, True)
            if dx > 4:
                self.line(x+(dx-4)*k, y+29*k, x+(dx-4)*k, y+41*k)
        self.text(x+4*k, y+47.5*k, "PCB   /   SHA-256   " + DIGEST[:20], 3.05*k, MUTED)
        self.text(x+184*k, y+47.5*k, "DO NOT SCALE", 3.05*k, INK, True, "right")


def dimension(d, start, end, level, witness, label, vertical=False):
    def point(a, b):
        return (b, a) if vertical else (a, b)
    direction = 1 if witness > level else -1
    d.line(*point(start, level), *point(end, level), MUTED)
    for a, sign in ((start, 1), (end, -1)):
        d.line(*point(a, level-direction*1.8), *point(a, witness), MUTED, .18)
        d.polygon([point(a, level), point(a + 3.2*sign, level-.55),
                   point(a + 3.2*sign, level+.55)], None, MUTED)
    offset = 4 if end-start < 25 else 0
    d.text(*point((start+end)/2, level+offset), label, 3.35 if offset else 3.65,
           INK, True, "center", vertical=vertical, bg=WHITE)


def drill_symbol(d, diameter, x, y, r):
    if diameter == .20:
        d.circle(x, y, r, None, TEAL)
    elif diameter == .30:
        d.circle(x, y, r, INK, WHITE, min(.34, .50*r))
    elif diameter == .56:
        d.rect(x-r, y-r, 2*r, 2*r, BLUE, ICE, .24)
    elif diameter == 1.:
        d.polygon([(x-r, y), (x, y-r), (x+r, y), (x, y+r)], TEAL, PALE, .26)
    elif diameter == 1.55:
        d.circle(x, y, r, BLUE, ICE, .25)
        for i in (-1, 1):
            d.line(x-r*.72, y+i*r*.72, x+r*.72, y-i*r*.72, BLUE, .22)
    elif diameter == 3.18:
        d.circle(x, y, r, INK, WHITE, .32)
        d.line(x-r*1.4, y, x+r*1.4, y, MUTED, .2)
        d.line(x, y-r*1.4, x, y+r*1.4, MUTED, .2)
    elif diameter == "BD":
        d.circle(x, y, r, RED, None, max(.17, .20*r))
    elif diameter == "VIP":
        d.rect(x-r, y-r, 2*r, 2*r, None, AU)
    else:
        raise ValueError(diameter)


def drill_map(d, board, hits, cuts, caps):
    d.section(16, 41, 372, "01", "Profile and drill map", "TOP VIEW    /    2:1    /    CAD +X RIGHT, +Y DOWN")
    x, y = 36, 64
    def pos(u, v):
        return x+2*u, y+2*v
    d.polygon([pos(*p) for p in board.outline.exterior.coords], INK, SURFACE, .45)
    dimension(d, x, x+2*WIDTH, 54, y-1, "167.65  +0.00 / -0.10 *")
    dimension(d, y, y+2*HEIGHT, 23, x-1, "68.90  +0.00 / -0.10 *", True)
    d.line(x-1, y+2*HEIGHT, x+89, y+2*HEIGHT, MUTED, .18)
    d.line(x+2*WIDTH, y-1, x+2*WIDTH, y+2, MUTED, .18)
    for p in board.parts["J1"].pads:
        if p.layer == "F.Cu":
            u, v = pos(*p.pos)
            w, h = p.size
            d.rect(u-w, v-h, 2*w, 2*h, GOLD, AU, .09)
    for _, u, v, _ in caps:
        drill_symbol(d, "VIP", *pos(u, v), .39)
    for _, dia, u, v in hits:
        drill_symbol(d, dia, *pos(u, v), max(.235, dia))
    for _, u, v, _ in cuts:
        drill_symbol(d, "BD", *pos(u, v), .55)
    for left, right in ((45.5, 55.7), (58.6, 128.8)):
        d.line(*pos(left, HEIGHT), *pos(right, HEIGHT), GOLD, .9)
    dimension(d, x+90, x+258.6, 211, y+2*HEIGHT+1, "84.30  REF   /   J1")
    d.text(36, 211, "KEY  X57.15   /   R0.95", 3.35, MUTED, True)
    d.text(371, 211, "J1   /   SEE 05", 3.35, GOLD, True, "right")
    d.text(16, 221, "Profile follows Edge.Cuts centreline. Origin at upper-left bounds. Four Ø3.18 NPTH centres (X, Y) in mm", 3.45, INK)
    holes = [f"{r}   ({p.pos[0]:.2f}, {p.pos[1]:.2f})" for r, p in board.parts.items() if r.startswith("H")]
    d.text(16, 228, "       /       ".join(holes), 3.35, TEAL, True)
    d.text(388, 228, "167.65 × 68.90 × 1.57 mm", 3.4, INK, True, "right")


def stackup(d, board, tree):
    d.section(398, 41, 180, "02", "20-layer section", "Cu AND GAPS IN µm")
    stack = list(children(child(child(tree, "setup"), "stackup"), "layer"))
    films = [g for g in stack if g[1].startswith("dielectric")]
    roles = ["Outer / signal", "GND", "Signal", "Signal", "GND", "Signal", "Signal", "GND",
             "VCCINT", "VDDQ / +12V", "+3V3", "VCCINT", "GND", "Signal", "Signal", "GND",
             "Signal", "Signal", "GND", "Outer / signal"]
    rows = [("No.", "Layer", "Function", "Cu", "Below", "Gap")]
    for i, layer in enumerate(board.layers):
        typ, gap = ("Mask", 10) if i == 19 else (
            {"prepreg": "PP", "core": "Core"}[prop(films[i], "type")], round(board.dielectric[i][0]*1000))
        rows.append((f"{i+1:02}", layer, roles[i], round(board.cu[layer]*1000), typ, gap))
    d.table(440, 51, [14, 26, 38, 17, 23, 20], rows, 7.18, 3.25)
    # Proportional section with separate index marks for the nonuniform pitch.
    top, h = 58.18, 143.6
    d.rect(398, top, 30, h, RULE, "#EDF3F5")
    z = top
    i = 0
    for film in stack:
        thickness = float(prop(film, "thickness", 0))
        delta = h * thickness / board.thickness
        if not delta:
            continue
        if film[1] in board.layers:
            color = TEAL if roles[i] == "GND" else GOLD if thickness == .07 else BLUE
            d.rect(398, z, 30, delta, None, color)
            d.line(428, z+delta/2, 439, top+(i+.5)*7.18, color, .17)
            i += 1
        elif film[1].endswith("Mask"):
            d.rect(398, z, 30, delta, None, INK)
        elif prop(film, "type") == "core":
            d.rect(398, z, 30, delta, None, "#D5E4E9")
        z += delta
    d.text(398, 209, "1.570 mm ±8% incl. both masks    /    1.4444 to 1.6956 mm", 3.6, TEAL, True, limit=180)
    d.text(398, 216, "Megtron 6 R-5775(N)    /    Dk 3.34    /    Df 0.0037 at 13 GHz", 3.3)
    d.text(398, 222, "PP = prepreg. Proposed dielectric ±5%, finished copper ±10%.", 3.3)
    d.text(398, 228, "Blue mask 10 ±2 µm each side, Dk 3.5. White legend.", 3.3)


def fabrication(path, board, tree, hits, cuts, caps):
    d = Sheet(path, "Fabrication drawing")
    d.start("Fabrication drawing", "20L   /   PCIe x16   /   HHHL", "01 / 01")
    drill_map(d, board, hits, cuts, caps)
    stackup(d, board, tree)
    d.section(16, 240, 179, "03", "Drill schedule", "FINISHED Ø    /    mm")
    counts = Counter(row[1] for row in hits)
    rows = [("Key", "Operation", "Qty", "Ø mm", "Control (mm)")]
    specs = [(.20, "PTH via", "±0.025 *"), (.30, "PTH via", "±0.025 *"),
             (.56, "PTH / J4", "±0.05 *"), (1., "PTH / J2, J3", "±0.05 *"),
             (1.55, "PTH / J5", "±0.05 *"), (3.18, "NPTH / H1-H4", "±0.05 *")]
    for dia, op, tol in specs:
        rows.append(("", op, str(counts[dia]), f"{dia:.3f}", tol))
    rows.extend([("", "Backdrill", len(cuts), "0.400 tool", "Stub 0.10 ±0.05"),
                 ("", "VIPPO", len(caps), "Per via", "Relief ≤0.010")])
    d.table(16, 249, [15, 49, 24, 32, 59], rows, 8.1, 3.45)
    for i, key in enumerate([s[0] for s in specs] + ["BD", "VIP"]):
        drill_symbol(d, key, 23.7, 249 + (i + 1.5)*8.1, 1.63)
    d.text(16, 329, "2284 PTH  /  4 NPTH     ·     102 backdrills  /  1471 VIPPO", 3.65, TEAL, True, limit=179)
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
        d.text(16, 339+6.9*i, item, 3.43, RED if i < 2 else INK, i in (0, 3, 6), limit=179)

    d.section(204, 240, 185, "04", "Differential coupons", "W / GAP IN µm")
    d.table(204, 249, [54, 36, 21, 25, 49], [
        ("Family", "Layers", "W", "Gap", "Target (Ω)"),
        ("PCIe + REFCLK", "F / B", "158", "266", "85 ±3"),
        ("PCIe Gen5", "Inner", "106", "318", "85 ±3"),
        ("QSFP28", "F", "118", "306", "100 ±5"),
        ("QSFP28", "Inner", "78.4", "345.6", "100 ±5")], 8.1, 3.42)
    for i, item in enumerate([
            "424 µm main pitch. Use ≥100 mm lines on each routed layer.",
            "Match foil and mask. Report 15 ps TDR, extrema and IL to 16 GHz.",
            "DDR5 trial references 40 Ω SE / 80 Ω differential, pending review.",
            "Use IMPEDANCE_COUPON_TABLE.md for launch and layer details."]):
        d.text(204, 296+6.5*i, item, 3.4, limit=185)

    d.section(204, 326, 185, "05", "J1 contact edge", "SECTION    /    20:1")
    # 20 degrees from the card faces, both sides. Nominal 0.95 mm land.
    x, y = 213, 340
    run = 20 * (1.57-.95) / 2 / math.tan(math.radians(20))
    end = x+66
    d.polygon([(x, y), (end-run, y), (end, y+6.2), (end, y+25.2),
               (end-run, y+31.4), (x, y+31.4)], INK, PALE, .36)
    d.line(x, y, end-run-3, y, GOLD, .95)
    d.line(x, y+31.4, end-run-3, y+31.4, GOLD, .95)
    d.line(x-2, y+15.7, end+5, y+15.7, MUTED, .2, [3, 1, .5, 1])
    for off in [0, 31.4]:
        d.line(end-run, y+off, end+2, y+off, MUTED, .18, [1.5, .85])
    d.text(218, 348, "20° ±1°", 3.7, GOLD, True)
    d.text(218, 364, "20° ±1°", 3.7, GOLD, True)
    dimension(d, y+6.2, y+25.2, 289, end+1, "0.95 ±0.04", True)
    for i, item in enumerate(["Selective electrolytic hard gold", "Au ≥0.76 µm over Ni 3 to 6 µm.",
                              "A1-A82 and B1-B82 only.", "Bevel both sides from board face.",
                              "Keep the residual flat centred.", "Exclude key notch. Remove burrs."]):
        d.text(298, 340+i*6.3, item, 3.45, GOLD if not i else INK, not i, limit=91)
    for i, item in enumerate(["Tongue X45.00 to 129.30 at Y68.90. Verify engagement and",
                              "finger clearance against the controlled connector drawing.",
                              "Keep contact wipe free of mask, paste, solder and plating bus."]):
        d.text(204, 387+i*7, item, 3.45, limit=185)

    d.section(398, 240, 180, "06", "Fabrication notes", "REVIEW ONLY")
    notes = [
        ("IPC-6012 Class 2 quotation basis. Agree revision and class", "before order. Obtain RoHS material declarations for the lot."),
        ("ENIG except J1. Confirm resin flow and registration at five", "38 µm gaps around four 70 µm planes. Submit microsections."),
        ("CAD minima are 76.2 µm line, 100 µm gap and 75 µm ring.", "Preserve 78.4 µm lines. Obtain approval for any restack."),
        ("Check opens and shorts against IPC-D-356A. Compare CAM", "nets and drill data before test. Submit results with coupons."),
        ("Hold pending written approval of profile, J1 finish, VIPPO,", "backdrill, impedance and the supplier qualification panel."),
    ]
    for i, pair in enumerate(notes):
        y = 255+i*19.5
        d.text(398, y, f"{i+1:02}", 3.5, TEAL, True)
        for j, line in enumerate(pair):
            d.text(409, y+6.55*j, line, 3.5, limit=169)
    d.title_block("FAB-05", "BARE BOARD    /    FABRICATION", "2:1", "1 / 1")
    d.end()
    d.c.save()


def hatch(d, x, y, w, h, pitch):
    for j in range(1, math.ceil((w+h)/pitch)):
        a = j*pitch
        d.line(x+max(0, a-h), y+min(a, h), x+min(w, a), y+max(0, a-w), "#E0A28A", pitch*.052)


def legend(d, counts, back):
    for x, col, fill, status, label in [
            (34, TEAL, PALE, CANDIDATE, "Candidate"),
            (175, BLUE, ICE, CONCEPT, "Concept / hold"),
            (334, RED, ROSE, DNI, "DNI / redesign"),
            (493, GOLD, AU, FEATURE, "PCB feature")]:
        d.rect(x, 76, 16, 9, col, fill, .65)
        if status == DNI:
            hatch(d, x, 76, 16, 9, 4)
        d.text(x+22, 80.5, f"{label}   {counts[status]}", 6.3, col, True)
    d.circle(643, 80.5, 3.35, None, PIN)
    d.text(652, 80.5, "Pin 1 / A1 / +", 6.3, INK, True)
    d.rect(771, 76, 4, 9, None, TEAL)
    d.text(782, 80.5, "Passive pad 1", 6.3, INK, True)
    d.text(1157, 80.5, "X LEFT   /   Y DOWN   /   VIEW FROM B.Cu" if back else
           "X RIGHT   /   Y DOWN   /   VIEW FROM F.Cu", 6.3, MUTED, True, "right")


class AssemblyView:
    """A bottom view mirrors the board's X once. Reference text remains upright."""
    def __init__(self, d, back, scale, origin, status, frames):
        self.d, self.back, self.s = d, back, scale
        self.origin, self.status, self.frames = origin, status, frames
        self.layer = "B.Cu" if back else "F.Cu"

    def pos(self, x, y):
        return self.origin[0] + (-x if self.back else x)*self.s, self.origin[1]+y*self.s

    def land(self, p, edge, fill):
        d, s = self.d, self.s
        x, y = self.pos(*p.pos)
        w, h = (n*s for n in p.size)
        if p.shape == "circle":
            d.circle(x, y, w/2, edge, fill, .027*s)
        else:
            d.rect(x-w/2, y-h/2, w, h, edge, fill, .027*s, p.ratio*min(w, h))
        if p.drill:
            d.circle(x, y, p.drill*s/2, edge, WHITE, .035*s)

    def body(self, ref, part):
        d, s = self.d, self.s
        status = self.status[ref]
        edge, fill, pad = {CANDIDATE: (TEAL, PALE, "#A2D4CB"),
                           CONCEPT: (BLUE, ICE, "#A4BEE7"),
                           DNI: (RED, ROSE, "#F1AE8B")}[status]
        source = self.frames[ref]
        boxes = [g for g in children(source, "fp_rect") if prop(g, "layer").endswith(".Fab")]
        fallback = not boxes
        if fallback:
            boxes = [g for g in children(source, "fp_rect") if prop(g, "layer").endswith(".CrtYd")]
        anchor = self.pos(*part.pos)

        def local(obj, tag):
            return self.pos(*(a+b for a, b in zip(part.pos, xy(obj, tag))))

        for box in boxes:
            u, v = local(box, "start")
            a, b = local(box, "end")
            x, y, w, h = min(u, a), min(v, b), abs(a-u), abs(b-v)
            d.rect(x, y, w, h, None, fill)
            if status == DNI:
                hatch(d, x, y, w, h, s*.98)
        passive = ref[0] in "CR" and "poly" not in part.value
        for p in part.pads:
            self.land(p, None if passive else edge, pad)
        for box in boxes:
            u, v = local(box, "start")
            a, b = local(box, "end")
            x, y, w, h = min(u, a), min(v, b), abs(a-u), abs(b-v)
            if fallback or status == CONCEPT:
                d.c.setDash([.32*s, .13*s])
            d.rect(x, y, w, h, edge, fill if passive else None, (.042 if passive else .065)*s)
            d.c.setDash([])
        # J2/J3 have separate cage and contact envelopes.
        for line in children(source, "fp_line"):
            if prop(line, "layer").endswith(".Fab"):
                d.line(*local(line, "start"), *local(line, "end"), edge, .065*s)
        first = next(p for p in part.pads if p.number in {"1", "A1"})
        fx, fy = self.pos(*first.pos)
        cx, cy = anchor
        if passive:
            # A bar on the outer edge of land 1 leaves the body readable.
            pw, ph = (s*n for n in first.size)
            if abs(fx-cx) > abs(fy-cy):
                d.rect(fx+math.copysign(pw*.41, fx-cx)-pw*.09, fy-ph/2, pw*.18, ph, None, TEAL)
            else:
                d.rect(fx-pw/2, fy+math.copysign(ph*.41, fy-cy)-ph*.09, pw, ph*.18, None, TEAL)
            if "0201" in part.value:
                # Use the open row alongside each miniature body. In-body
                # labels would have to be reduced below normal text size.
                offset = 1.26 if h > w else (-.97 if part.pos[1] > 35 else .97)
                sign = 1 if offset > 0 else -1
                d.line(cx, cy+sign*(max(h, ph)/2+.04*s), cx, cy+(offset-sign*.34)*s, MUTED, .03*s)
                d.text(cx, cy+offset*s, ref, .57*s, INK, True, "center")
                return
            length, depth = max(w, h), min(w, h)
            font = min(.90*depth, .94*length/(.74*pdfmetrics.stringWidth(ref, "NVB", 1)), .69*s)
            d.text(cx, cy, ref, font, INK, True, "center", limit=.94*length, vertical=h>w)
        else:
            radius = s*min(.42, max(.20, .39*min(first.size)))
            d.circle(fx, fy, radius, WHITE, PIN, .064*s)
            if ref == "J4":
                lx = self.pos(112.35, 9)[0]
                d.line(lx+1.43*s, cy, x, cy, TEAL, .05*s)
                d.text(lx, cy, ref, 1.12*s, TEAL, True, "center")
            elif ref == "U1":
                lx, ly = self.pos(65, 33)
                d.line(lx+3.35*s, ly, *self.pos(75.55, 33), BLUE, .065*s)
                d.text(lx, ly, ref, 2.45*s, edge, True, "center")
                d.text(lx, ly+2.5*s, "BGA-400", 1.16*s, edge, True, "center")
                d.text(lx, ly+4.15*s, "0.80 mm pitch", .82*s, MUTED, False, "center")
            elif ref in ("U2", "U3", "U4", "U5"):
                d.line(cx, y+h, cx, self.pos(0, 16.9)[1], BLUE, .06*s)
                d.text(cx, self.pos(0, 18.1)[1], ref, 1.6*s, BLUE, True, "center")
            else:
                if ref in ("J2", "J3"):
                    cx, cy = self.pos(18, part.pos[1])
                    w, h = 30*s, 12*s
                size = min(2.15*s, .35*h, .68*w/pdfmetrics.stringWidth(ref, "NVB", 1))
                if ref.startswith("D"):
                    cx += .10*s
                    size = .47*s
                if ref == "J5":
                    size = 1.05*s
                if ref.startswith("L"):
                    size = 1.45*s
                if "poly" in part.value:
                    size = .65*s
                d.text(cx, cy, ref, size, edge, True, "center", bg=WHITE)
                if ref in ("J2", "J3"):
                    d.text(cx, cy+3*s, "DNI   /   QSFP28", 1.16*s, RED, True, "center", bg=ROSE)

    def main(self, board):
        d, s = self.d, self.s
        left, top = (d.w-s*WIDTH)/2, self.origin[1]
        d.polygon([self.pos(*p) for p in board.outline.exterior.coords], INK, SURFACE, .84)
        for k in range(0, 168):
            x, _ = self.pos(k, 0)
            length = 4.8 if k % 10 == 0 else 3 if k % 5 == 0 else 1.45
            d.line(x, top-2, x, top-2-length, MUTED, .34)
            if k % 10 == 0:
                d.text(x, top-11.2, k, 4.55, MUTED, True, "center")
        for k in range(0, 69):
            _, y = self.pos(0, k)
            length = 4.8 if k % 10 == 0 else 3 if k % 5 == 0 else 1.45
            for sign, x in [(-1, left), (1, left+s*WIDTH)]:
                d.line(x+sign*2, y, x+sign*(2+length), y, MUTED, .34)
                if k % 10 == 0:
                    d.text(x+sign*13, y, k, 4.55, MUTED, True, "center")
        if self.back:
            # Show through-hole solder tails only. Do not mirror the top bodies.
            for p in board.pads:
                if p.layer == "*.Cu":
                    self.land(p, MUTED, "#D9E0E7")
        for ref, part in board.parts.items():
            if ref.startswith("H"):
                x, y = self.pos(*part.pos)
                d.c.setDash([2, 1.8])
                d.circle(x, y, 2.5*s, GOLD, None, .5)
                d.c.setDash([])
                d.circle(x, y, part.pads[0].drill*s/2, GOLD, WHITE, .65)
                d.text(x, y, ref, 1.06*s, GOLD, True, "center")
            elif ref == "J1":
                for p in part.pads:
                    if p.layer == self.layer:
                        self.land(p, GOLD, AU)
                        if p.number in ("A1", "B1"):
                            d.circle(*self.pos(*p.pos), .255*s, WHITE, PIN, .065*s)
            elif part.layer == self.layer:
                self.body(ref, part)
        row = "A" if self.back else "B"
        d.text(self.pos(93, 0)[0], 573, f"J1   /   {row}1 - {row}82     ·     HARD GOLD     ·     NO PASTE",
               6.3, GOLD, True, "center")
        d.text(34, 573, "BOTTOM   /   MIRRORED X" if self.back else "TOP   /   UNMIRRORED", 6.1, INK, True)
        d.text(1157, 573, "467 REFERENCES   /   BOTH SIDES", 6.1, MUTED, True, "right")


def detail(d, board, frames, status, back, x, width, num, title, scale, bounds):
    a, b, u, v = bounds
    d.section(x, 595, width, num, title, f"{scale}:1")
    d.rect(x, 615, width, 181, RULE, SURFACE, .38)
    origin = x+width/2 - (-1 if back else 1)*scale*(a+u)/2, 705.5-scale*(b+v)/2
    view = AssemblyView(d, back, scale, origin, status, frames)
    for ref, p in board.parts.items():
        if p.layer == view.layer and a <= p.pos[0] <= u and b <= p.pos[1] <= v:
            for pad in p.pads:
                px, py = view.pos(*pad.pos)
                dx, dy = (scale*n/2 for n in pad.size)
                check(x < px-dx and px+dx < x+width and 615 < py-dy and py+dy < 796,
                      f"Detail cropped at {ref}")
            view.body(ref, p)
    d.text(x, 809, f"CAD X {a:g} to {u:g}    /    Y {b:g} to {v:g} mm", 5.45, MUTED, True)
    d.text(x+width, 809, "COURTYARDS DASHED" if num == "01" else "LOCAL PARTS",
           5.45, TEAL, True, "right")


def assembly(path, board, status, frames):
    d = Sheet(path, "Assembly drawing", large=True)
    for back in (False, True):
        side = "BOTTOM" if back else "TOP"
        layer = "B.Cu" if back else "F.Cu"
        counts = Counter(status[r] for r, p in board.parts.items() if p.layer == layer)
        number = sum(counts.values())
        check(number == (269 if back else 198), "Side count")
        d.start(f"Assembly drawing   /   {side}", f"{number} REFERENCES   /   {layer}", "02 / 02" if back else "01 / 02")
        legend(d, counts, back)
        origin = (d.w + (1 if back else -1)*6.5*WIDTH)/2, 112
        AssemblyView(d, back, 6.5, origin, status, frames).main(board)
        if back:
            detail(d, board, frames, status, back, 32, 296, "01", "Auxiliary input", 22, (138, 10, 150, 17))
            detail(d, board, frames, status, back, 350, 421, "02", "U1 bypass array", 13, (71, 29.4, 99, 42.4))
            notes = [
                "View from below. Keep CAD coordinates for placement files.",
                "H1-H4 and J1 repeat for orientation. Grey rings are top-side tails.",
                "C448-C451 positive terminal at pad 1. Verify case polarity.",
                "Check C110, C114 and reverse 0306 lands against the CPL.",
                "Keep Q2 drain stencil apertures separate. Verify U16 pin 1.",
                "Inspect H4 tool clearance at C400. Reserve Ø5.0 on both sides.",
                "IPC-A-610 inspection class and revision require approval.",
            ]
        else:
            detail(d, board, frames, status, back, 32, 296, "01", "Slot input", 20, (40.8, 50.5, 55, 58))
            detail(d, board, frames, status, back, 350, 421, "02", "Clock, status and PWM", 11, (97, 26.1, 127, 42.1))
            notes = [
                "DNI means do not install. Omit J2, J3, J5, L1-L4 and U7.",
                "Hold all concept devices. Confirm supplier drawings before fit.",
                "D1-D4 anode at pad 1. Check BGA A1 and J4 key orientation.",
                "Keep Q1 drain stencil apertures separate. Verify U15 pin 1.",
                "Qualify both reflow passes. Inspect hidden joints by X-ray.",
                "Inspect H4 tool clearance at C375. Keep fingers free of solder.",
                "IPC-A-610 inspection class and revision require approval.",
            ]
        d.section(797, 595, 360, "03", "Assembly controls", "BOM   /   REV 0.5")
        for i, line in enumerate(notes):
            d.text(797, 620+i*12.6, f"{i+1:02}", 6.3, TEAL, True)
            d.text(815, 620+i*12.6, line, 6.2, RED if not back and not i else INK,
                   not back and not i, limit=342)
        d.title_block("ASSY-05", f"PLACEMENT    /    {side}", "6.5:1", "2 / 2" if back else "1 / 2")
        d.end()
    d.c.save()


def main():
    raw = PCB.read_bytes()
    check(sha256(raw).hexdigest() == DIGEST, "Expected frozen Rev 0.5 PCB")
    check(cli("version") == "10.0.6", "KiCad 10.0.6 required")
    tree = parse(raw.decode("utf-8"))
    board = Geometry(tree)
    check(board.outline.bounds == (0., 0., WIDTH, HEIGHT) and board.thickness == 1.57, "Board envelope")
    status, frames, hits, cuts, caps = manufacturing_data(board, tree)
    # Use Flate streams directly, without ASCII85 armouring.
    rl_config.useA85 = 0
    for face, name in (("NVR", "DejaVuSans"), ("NVB", "DejaVuSans-Bold")):
        pdfmetrics.registerFont(TTFont(face, str(Path(get_data_path()) / "fonts/ttf" / (name + ".ttf"))))
    with TemporaryDirectory(prefix="nova-ax16-") as tmp:
        work = Path(tmp)
        ipc = electrical_test(board, work)
        pins = pinout(board, work)
        fab = work / "FAB_DRAWING_rev05.pdf"
        assy = work / "ASSEMBLY_DRAWING_rev05.pdf"
        fabrication(fab, board, tree, hits, cuts, caps)
        assembly(assy, board, status, frames)
        for path in (ipc, pins, fab, assy):
            target = PINOUT if path == pins else MFG / path.name
            data = path.read_bytes()
            check(data and b"/Users/" not in data and b"/home/" not in data, f"Check metadata of {path.name}")
            target.write_bytes(data)
            print(sha256(data).hexdigest(), target.relative_to(ROOT))


if __name__ == "__main__":
    main()
