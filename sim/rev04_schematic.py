"""Hierarchical schematic reconstructed from the Rev 0.4 CAD pin map."""

import uuid
import re
import json
from dataclasses import replace
from collections import defaultdict


def uid(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "nova-ax16/rev04/" + str(key)))


PAGES = [
    ("ASIC", "NOVA AX16 controller"),
    ("DDR5", "DDR5 memory and termination"),
    ("PCIe", "PCIe Gen5 host interface"),
    ("Optics", "Dual QSFP28 ports"),
    ("Power", "Input protection and regulators"),
    ("Control", "Clocks, JTAG, flash and status"),
    ("Bypass", "Core and input capacitors"),
]


def page_id(ref):
    if ref == "U1":
        return 1
    if ref in {"U2", "U3", "U4", "U5", "R24"}:
        return 2
    if ref == "J1":
        return 3
    if ref in {"J2", "J3", "U8", "R12", "R13", "R14", "R15", "R16", "R17", "R18", "R19"}:
        return 4
    if ref[0] == "C":
        i = int(ref[1:])
        if i <= 32:
            return 3
        if 100 <= i <= 106 or 124 <= i <= 159:
            return 2
        if 107 <= i <= 123 or 417 <= i <= 447 or 452 <= i <= 462:
            return 1
        if 160 <= i <= 169 or i == 184:
            return 6
        if 170 <= i <= 183:
            return 4
        if 185 <= i <= 202 or i in (203, 204, 255, 256, 307, 308, 359, 360):
            return 5
        if 411 <= i <= 416:
            return 5
        return 7
    if ref in {
        "J5",
        "U9",
        "U10",
        "U11",
        "U12",
        "U13",
        "U14",
        "U15",
        "U16",
        "R20",
        "R21",
        "R22",
        "R23",
    } or ref.startswith(("Q", "L")):
        return 5
    return 6


def project_path(ref):
    return "/" + uid(f"sheet{page_id(ref)}") + "/" + uid(ref)


def q(s):
    return json.dumps(str(s), ensure_ascii=False)


def num(v):
    return f"{v*1.27:.5f}".rstrip("0").rstrip(".")


def pt(x, y):
    return f"{num(x)} {num(y)}"


def at(x, y, angle=0):
    return f"(at {pt(x,y)} {angle})"


def fx(size=1, align="", hide=False):
    return (
        f"(effects (font (size {pt(size,size)}))"
        + (f" (justify {align})" if align else "")
        + (" (hide yes)" if hide else "")
        + ")"
    )


def prop(k, v, x=0, y=0, size=1, hide=False):
    return f"(property {q(k)} {q(v)} {at(x,y)} {fx(size,hide=hide)})"


ROOT_ID = uid("schematic")
SUPPLIES = {"GND", "VCCINT_0V85", "VDDQ_DDR5_1V1", "+3V3", "+12V", "+12V_AUX", "+12V_SLOT", "3V3_AUX"}
POWER_DRIVERS = {("J1", "A4"), ("J1", "A2"), ("J1", "A9"), ("J1", "B10"), ("J5", "1"), ("U9", "8")}


def role(ref, num, n):
    if (ref, num) in POWER_DRIVERS:
        return "power_out"
    if ref[0] != "U":
        return "passive"
    if n in SUPPLIES:
        if ref in ("U15", "U16") and num in ("3", "4", "6"):
            return "input"
        return "power_in"
    if not n:
        return "passive"
    if ref == "U1":
        if n.startswith(
            (
                "PCIE_TX",
                "QSFP1_TX",
                "QSFP2_TX",
                "DDR5_CA",
                "DDR5_CK",
                "LED_",
                "QSPI_CLK",
                "QSPI_CS",
                "JTAG_TDO",
                "DDR5_CS",
                "DDR5_RESET",
                "DDR5_ODT",
            )
        ):
            return "output"
        if n.startswith(("SMB_", "DDR5_DQ", "QSPI_DQ", "QSFP_S", "PCIE_WAKE", "PCIE_CLKREQ")):
            return "bidirectional"
        return "input"
    if ref in ("U2", "U3", "U4", "U5"):
        if "ALERT" in n:
            return "open_collector"
        return "bidirectional" if n.startswith("DDR5_DQ") else "input"
    if ref == "U6":
        return "output" if n.startswith("REF") or n == "XTAL_OUT" else "input"
    if ref == "U7":
        return "bidirectional" if "DQ" in n else "input"
    if ref == "U8":
        return (
            "bidirectional"
            if n in ("QSFP_SDA", "QSFP_SCL")
            else ("input" if "PRES" in n or "INT_N" in n else "output")
        )
    if ref == "U10":
        return (
            "output"
            if n.startswith("PWM") or n == "VR_PGOOD"
            else "bidirectional" if n.startswith("SMB_") else "input"
        )
    if ref in ("U15", "U16"):
        return "output" if n.startswith("GATE") else "passive"
    if n.startswith("PWM"):
        return "input"
    if n.startswith("ISEN"):
        return "output"
    return "passive"


def alias(ref, n):
    if ref in ("U15", "U16"):
        return ["VCAP", "GND", "ANODE", "CATHODE", "GATE", "EN"][int(n.number) - 1]
    if ref in ("Q1", "Q2"):
        return "S" if int(n.number) <= 3 else "G" if n.number == "4" else "D"
    name = n.net or "NC"
    return (
        name.replace("PCIE_", "")
        .replace("DDR5_", "")
        .replace("VDDQ_1V1", "VDDQ")
        .replace("VCCINT_0V85", "VCORE")
        .replace("REFCLK_100M", "REFCLK")
        .replace("QSFP1_", "A_")
        .replace("QSFP2_", "B_")
    )


def draw(points, width=0.22, fill=False):
    data = " ".join(f"(xy {pt(*p)})" for p in points)
    return f'(polyline (pts {data}) (stroke (width {width}) (type default)) (fill (type {"background" if fill else "none"})))'


def box(x, y, w, h):
    return f"(rectangle (start {pt(x,y)}) (end {pt(x+w,y+h)}) (stroke (width 0.25) (type default)) (fill (type background)))"


def component(ref, part):
    """Local coordinates use the schematic library's upward-positive Y axis."""
    pads = [p for p in part.pads if p.number]
    pins = []
    shapes = []
    small = ref[0] in "RCDL"
    if small:
        pads.sort(key=lambda p: p.number)
        assert len(pads) == 2
        if ref.startswith("C"):
            shapes.extend(draw([(side, -2), (side, 2)], 0.38) for side in [-0.5, 0.5])
            if "poly" in part.value:
                shapes.extend([draw([(-2, 2), (-2, 3.6)]), draw([(-2.8, 2.8), (-1.2, 2.8)])])
            length = 4.5
        elif ref.startswith("R"):
            shapes.append(box(-3, -1, 6, 2))
            length = 2
        elif ref.startswith("D"):
            shapes.extend(
                [
                    draw([(-2, -1.7), (-2, 1.7), (2, 0), (-2, -1.7)]),
                    draw([(2, -1.7), (2, 1.7)]),
                    draw([(-1, 2), (1, 4), (0.3, 4)]),
                    draw([(1, 2), (3, 4), (2.3, 4)]),
                ]
            )
            length = 3
        else:
            for x in (-3, -1, 1):
                shapes.append(
                    f"(arc (start {pt(x,0)}) (mid {pt(x+1,1)}) (end {pt(x+2,0)}) (stroke (width .24) (type default)) (fill (type none)))"
                )
            length = 2
        pins = [(p, -5 if i == 0 else 5, 0, 0 if i == 0 else 180, length) for i, p in enumerate(pads)]
        top = 3
    elif ref.startswith("H"):
        shapes = [
            f"(circle (center 0 0) (radius 3.81) (stroke (width .35) (type default)) (fill (type none)))"
        ]
        top = 5
    else:
        banks = [pads]
        if ref == "U1":
            signals = [p for p in pads if p.net not in SUPPLIES]
            banks = [[p for p in signals if p.net.startswith(stem)] for stem in ("PCIE", "DDR5", "QSFP")]
            banks.append([p for p in signals if not p.net.startswith(("PCIE", "DDR5", "QSFP"))])
            power = [p for p in pads if p.net in SUPPLIES]
            for group in banks:
                take = 100 - len(group)
                group.extend(power[:take])
                del power[:take]
            assert not power
        top = (max(map(len, banks)) + 1) // 2 + 2
        for j, group in enumerate(banks):
            mid = 109 * (j - (len(banks) - 1) / 2)
            half = (len(group) + 1) // 2
            w = 16 if ref[0] == "J" or ref == "U1" else 14
            if ref in ("U15", "U16", "Q1", "Q2"):
                w = 9
            shapes.append(box(mid - w, -top, 2 * w, 2 * top))
            for i, p in enumerate(group):
                side = -1 if i < half else 1
                pins.append((p, mid + side * (w + 3), half - 1 - 2 * (i % half), 0 if side == -1 else 180, 3))
    for p, px, py, angle, length in pins:
        name = "~" if small else alias(ref, p)
        shapes.append(
            f"(pin {role(ref,p.number,p.net)} line {at(px,py,angle)} (length {num(length)}) (name {q(name)} {fx(.85)}) (number {q(p.number)} {fx(.78)}))"
        )
    prefix = ref[0]
    base = ref if not small else prefix + ("_POLY" if "poly" in part.value else "_IEC")
    hide = "(pin_numbers (hide yes))" if small else ""
    lib = f"{hide} (pin_names (offset 0.9)) (exclude_from_sim no) (in_bom yes) (on_board yes) "
    lib += (
        prop("Reference", prefix, 0, top + 3)
        + prop("Value", base, 0, top + 1)
        + prop("Footprint", "", hide=True)
        + prop("Datasheet", "", hide=True)
    )
    lib += f'(symbol "{base}_1_1" {" ".join(shapes)})'
    return base, lib, pins, top


class Drawing:
    def __init__(self, i, project, parts, fps):
        self.i = i
        self.project = project
        self.parts = parts
        self.fps = fps
        self.items = []
        self.libs = {}
        self.used = set()
        self.path = "/" + ROOT_ID + ("/" + uid(f"sheet{i}") if i else "")
        self.title = PAGES[i - 1][1] if i else "System architecture"
        self.note(17, 18, f"NOVA   /   AX16      ·      {i:02}      {self.title}", 2.6)
        self.note(448, 18, "REV 0.4     /     20L     /     CAD PIN MAP", 1.32, "right")
        self.graph([(17, 25), (449, 25)], 0.48)

    def add(self, item):
        self.items.append(item[:-1] + f' (uuid "{uid(str(self.i)+"-item-"+str(len(self.items)))}"))')

    def note(self, x, y, text, size=1.2, align="left"):
        self.add(f"(text {q(text)} {at(x,y)} {fx(size,align)})")

    def graph(self, points, width=0.3):
        data = " ".join(f"(xy {pt(*p)})" for p in points)
        self.add(f"(polyline (pts {data}) (stroke (width {width}) (type default)) (fill (type none)))")

    def wire(self, x, y, u, v):
        self.add(f"(wire (pts (xy {pt(x,y)}) (xy {pt(u,v)})) (stroke (width 0) (type default)))")

    def junction(self, x, y):
        self.add(f"(junction {at(x,y)[:-3]}) (diameter 0) (color 0 0 0 0))")

    def label(self, x, y, n, side):
        angle = 0 if side > 0 else 180
        self.add(
            f'(global_label {q(n)} (shape bidirectional) {at(x,y,angle)} {fx(.87,"left" if side>0 else "right")})'
        )

    def place(self, ref, x, y, auto=True):
        p = self.parts[ref]
        assert page_id(ref) == self.i and ref not in self.used, ref
        self.used.add(ref)
        base, lib, pins, top = component(ref, p)
        assert self.libs.setdefault(base, lib) == lib
        lid = "NOVA04:" + base
        fp, excluded, extra = self.fps[ref]
        text = p.value
        small = ref[0] in "LCDR"
        props = prop("Reference", ref, x, y - top - 4 if not small else y - 3.5, 1.16)
        props += prop("Value", text, x, y - top - 1.8 if not small else y + 3.65, 0.89 if not small else 0.79)
        props += prop("Footprint", fp, x, y, hide=True) + prop("Datasheet", "", x, y, hide=True)
        for k, val in extra.items():
            props += prop(k, val, x, y, hide=True)
        instances = (
            f'(instances (project {q(self.project)} (path "{self.path}" (reference {q(ref)}) (unit 1))))'
        )
        plist = ""
        for pin, dx, dy, angle, length in pins:
            plist += f'(pin {q(pin.number)} (uuid "{uid(ref+"pad"+pin.number)}"))'
            if not auto:
                continue
            px, py = x + dx, y - dy
            side = -1 if angle == 0 else 1
            if pin.net:
                self.wire(px, py, px + side * 3, py)
                self.label(px + side * 3, py, pin.net, side)
            else:
                self.add(f"(no_connect (at {pt(px,py)}))")
        self.items.append(
            f'(symbol (lib_id {q(lid)}) {at(x,y)} (unit 1) (exclude_from_sim no) (in_bom {"no" if excluded else "yes"}) (on_board yes) (dnp no) (uuid "{uid(ref)}") {props} {plist} {instances})'
        )

    def save(self, path):
        libsyms = [f'(symbol "NOVA04:{k}" {v})' for k, v in self.libs.items()]
        ident = uid(f"file{self.i}") if self.i else ROOT_ID
        inst = "" if self.i else '(sheet_instances (path "/" (page "1")))'
        path.write_text(
            "\n".join(
                [
                    f'(kicad_sch (version 20250114) (generator "eeschema") (uuid "{ident}") (paper "A2")',
                    f'(title_block (title "NOVA AX16   /   {self.title}") (rev "0.4") (company "NOVA   •   Engineering review") (comment 1 "CAD-derived connectivity   /   Verify physical pin maps before release"))',
                    "(lib_symbols",
                    *libsyms,
                    ")",
                    *self.items,
                    inst,
                    "(embedded_fonts no))\n",
                ]
            )
        )


def power_flag(d, net, x, y, number):
    name = "RAIL_SOURCE"
    lib = "(pin_numbers (hide yes)) (pin_names (offset 0) (hide yes)) (exclude_from_sim no) (in_bom no) (on_board no)"
    lib += prop("Reference", "#FLG", hide=True) + prop("Value", name)
    lib += f'(symbol "{name}_1_1" {draw([(0,0),(0,2),(-2,3),(0,4),(2,3),(0,2)])} (pin power_out line (at 0 0 90) (length 0) (name "~" {fx()}) (number "1" {fx()})))'
    d.libs[name] = lib
    ref = "#FLG0" + str(number)
    d.items.append(
        f'(symbol (lib_id "NOVA04:{name}") {at(x,y)} (unit 1) (exclude_from_sim no) (in_bom no) (on_board no) (dnp no) (uuid "{uid(ref)}") {prop("Reference",ref,x,y,hide=True)} {prop("Value",name,x,y-6,.9)} (pin "1" (uuid "{uid(ref+"pad")}")) (instances (project {q(d.project)} (path "{d.path}" (reference {q(ref)}) (unit 1)))))'
    )
    d.wire(x, y, x + 4, y)
    d.label(x + 4, y, net, 1)


def railbank(d, refs, y, ncols=15, dy=20):
    """Wire the two horizontal rails per row, including each installed capacitor."""
    refs = sorted(refs, key=lambda ref: int(ref[1:]))
    for start in range(0, len(refs), ncols):
        row = refs[start : start + ncols]
        xs = [44 + j * (387 // (ncols - 1)) for j in range(len(row))]
        nets = [p.net for p in d.parts[row[0]].pads]
        for x, ref in zip(xs, row):
            d.place(ref, x, y, False)
            assert [p.net for p in d.parts[ref].pads] == nets
            for a in [-1, 1]:
                d.wire(x + a * 5, y, x + a * 7, y)
                d.wire(x + a * 7, y, x + a * 7, y + a * 7)
        for a, n in zip([-1, 1], nets):
            last = xs[0] + a * 7 - 3
            d.label(last, y + a * 7, n, -1)
            for x in xs:
                d.wire(last, y + a * 7, x + a * 7, y + a * 7)
                if x != xs[-1]:
                    d.junction(x + a * 7, y + a * 7)
                last = x + a * 7
        y += dy


def layout(d):
    refs = [k for k in d.parts if page_id(k) == d.i]
    caps = [k for k in refs if k.startswith("C")]

    def series(prefix, indices, x, y, dx, dy, ncols):
        for i, k in enumerate(indices):
            d.place(prefix + str(k), x + (i % ncols) * dx, y + (i // ncols) * dy)

    if d.i == 1:
        d.place("U1", 233.5, 102)
        for x, t in zip(
            [70, 179, 288, 397], ["PCIe Gen5 x16", "DDR5 x32", "2 x QSFP28", "Clocks and control"]
        ):
            d.note(x - 34, 38, t, 1.55)
        d.note(
            17,
            164,
            "U1     /     400 balls     •     VCORE bypass at the load     •     0201, 0402 and reverse geometry 0306",
            1.4,
        )
        railbank(d, [k for k in caps if d.parts[k].pads[0].net != "GND"], 181, 14, 22)
        railbank(d, [k for k in caps if d.parts[k].pads[0].net == "GND"], 269, 14)
    elif d.i == 2:
        for j in range(4):
            d.note(27 + j * 109, 34, f"BYTE {j}    /    DQ {8*j} to {8*j+7}   +   DQS {j}", 1.38)
            d.place(f"U{2+j}", 70 + 109 * j, 117)
        d.place("R24", 339, 196)
        d.note(17, 202, "1.1 V     /     VDDQ     •     Local memory and controller decoupling", 1.45)
        railbank(d, caps, 220, 15, 24)
    elif d.i == 3:
        d.note(21, 38, "J1     /     Edge connector and presence loop", 1.55)
        d.place("J1", 87, 143)
        d.note(163, 38, "TX series coupling    /    Connector to ASIC    /    100 nF", 1.55)
        for j in range(16):
            for leg in range(2):
                d.place("C" + str(2 * j + leg + 1), 223 + 151 * leg, 55 + 14 * j)
        d.note(24, 252, "A / B fingers   •   20 degree bevel", 1.35)
        d.note(24, 261, "Crosses mark unused contacts.", 1.15)
    elif d.i == 4:
        for j, r in enumerate(["J2", "J3", "U8"]):
            d.note(
                35 + j * 149,
                38,
                ["PORT A     /     100G", "PORT B     /     100G", "Management and interrupt"][j],
                1.55,
            )
            d.place(r, 77 + j * 149, 83)
        d.note(17, 132, "Sideband pull-ups     /     Management and slot signals", 1.55)
        series("R", range(12, 20), 70, 150, 109, 22, 4)
        d.note(17, 202, "Port and expander bypass     /     3.3 V", 1.55)
        railbank(d, caps, 227, 7, 29)
    elif d.i == 5:
        d.note(17, 34, "01   /   12 V inputs and reverse blocking", 1.45)
        d.note(290, 34, "02   /   DDR5 buck and core PWM", 1.45)
        d.place("J5", 47, 85)
        for i in range(2):
            y = 52 + 35 * i
            d.note(27, y - 13, ("J1   SLOT" if not i else "J5   AUX"), 1.12)
            d.place(f"U{15+i}", 113, y)
            d.place(f"Q{i+1}", 175, y)
            for j in range(3):
                d.place(f"C{411+2*j+i}", 244, y - 10 + 11 * j)
        d.place("U9", 328, 56)
        d.place("U10", 413, 68)
        series("R", range(20, 24), 304, 95, 43, 14, 4)
        d.graph([(17, 109), (448, 109)])
        d.note(
            17,
            117,
            "03   /   Four synchronous phases     •     Bootstrap and bias capacitors     •     Output inductors",
            1.55,
        )
        for i in range(4):
            x = 67 + i * 109
            d.place(f"U{11+i}", x, 142)
            d.place(f"L{i+1}", x, 166)
            for j in range(2):
                d.place(f"C{203+52*i+j}", x, 181 + 13 * j)
        d.note(17, 210, "04   /   U9 input and output capacitors", 1.3)
        series("C", range(185, 195), 47, 223, 80, 15, 5)
        railbank(d, [f"C{i}" for i in range(195, 203)], 256, 8)
        power_flag(d, "+12V", 57, 281, 1)
        power_flag(d, "VCCINT_0V85", 120, 281, 2)
        d.note(173, 279, "Source flags identify the common MOSFET drains and the inductor outputs.", 1.1)
    elif d.i == 6:
        d.note(17, 37, "01   /   Clock source", 1.5)
        d.place("U6", 63, 68)
        d.place("Y1", 146, 68)
        series("C", range(160, 162), 146, 91, 0, 14, 1)
        d.note(203, 37, "02   /   Serial flash", 1.5)
        d.place("U7", 255, 65)
        series("R", range(1, 4), 255, 86, 0, 14, 1)
        d.note(342, 37, "03   /   Debug", 1.5)
        d.place("J4", 393, 65)
        series("R", range(4, 8), 393, 86, 0, 14, 1)
        d.note(17, 141, "04   /   Status indicators", 1.5)
        for i in range(4):
            d.place(f"R{i+8}", 68 + 109 * i, 159)
            d.place(f"D{i+1}", 68 + 109 * i, 177)
        d.note(17, 201, "05   /   Local bypass and mechanical hardware", 1.45)
        railbank(d, [f"C{i}" for i in range(162, 170)], 222, 8)
        d.place("C184", 67, 253)
        series("H", range(1, 5), 174, 253, 66, 0, 4)
    elif d.i == 7:
        d.note(17, 34, "01   /   12 V phase input reservoir    •    120 MLCCs", 1.4)
        railbank(d, [r for r in caps if d.parts[r].pads[0].net == "+12V"], 48, 20, 20)
        d.note(
            17,
            164,
            "02   /   0.85 V phase outputs    •    80 MLCCs and 4 controlled-ESR polymer capacitors",
            1.4,
        )
        railbank(d, [r for r in caps if d.parts[r].pads[0].net == "VCCINT_0V85"], 180, 17, 22)
    assert set(refs) == d.used, (set(refs) - d.used, d.used - set(refs))


def root_diagram(d):
    d.note(
        17,
        38,
        "PCIe Gen5 x16       /       2 × 100G       /       DDR5 x32       /       4-phase 0.85 V",
        2.1,
    )
    d.note(
        17,
        49,
        "Open a sheet to inspect the circuit. Global labels connect the numbered pins across sheets.",
        1.34,
    )
    for i, (x, y, signal) in enumerate(
        [
            (178, 131, "400 balls     /     U1"),
            (329, 65, "4 x 8 bits    /    U2 to U5"),
            (27, 65, "J1   /   A and B fingers"),
            (329, 131, "J2 and J3    /    U8"),
            (27, 197, "J5    /    Dual ORing    /    4 phases"),
            (27, 131, "PLL    /    QSPI    /    JTAG"),
            (178, 197, "Input and core reservoirs"),
        ],
        1,
    ):
        tag, title = PAGES[i - 1]
        fp = f"schematics/rev04_{tag}.kicad_sch"
        props = prop("Sheetname", tag, x + 55, y - 3, 1.65) + prop("Sheetfile", fp, x + 55, y + 39, 1.0)
        d.items.append(
            f'(sheet (at {pt(x,y)}) (size {pt(110,36)}) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (stroke (width 0.5) (type default)) (fill (color 0 0 0 0)) (uuid "{uid("sheet"+str(i))}") {props} (instances (project {q(d.project)} (path "/{ROOT_ID}" (page "{i+1}")))))'
        )
        d.note(x + 6, y + 12, f"{i:02}     {title}", 1.65)
        d.note(x + 6, y + 24, signal, 1.25)
    for pts in [
        [(137, 83), (157, 83), (157, 149), (178, 149)],
        [(137, 149), (157, 149)],
        [(137, 215), (178, 215)],
        [(202, 197), (202, 167)],
        [(288, 149), (329, 149)],
        [(288, 149), (309, 149), (309, 83), (329, 83)],
        [(112, 197), (112, 177), (157, 177), (157, 149)],
    ]:
        d.graph(pts, 0.6)
    d.note(330, 208, "DESIGN BASIS", 1.65)
    d.note(330, 219, "20 copper layers   /   1.570 mm", 1.2)
    d.note(330, 229, "Megtron 6   /   76.2 µm minimum trace", 1.2)
    d.note(27, 257, "Review scope", 1.7)
    d.note(
        27,
        269,
        "Connectivity reconstructed from footprints. Port directions on concept ICs are engineering assumptions.",
        1.35,
    )
    d.note(
        27,
        279,
        "The inter-sheet lines above describe function. Inspect the actual global nets before implementation.",
        1.35,
    )


def generate(board, sch):
    from eval_rev02_compare import Geometry
    from dfm_copper_balance import parse, children, prop as attr

    tree = parse(board.read_text())
    parts = Geometry(tree).parts
    for part in parts.values():
        for i, pin in enumerate(part.pads):
            if pin.net.startswith("unconnected-("):
                part.pads[i] = replace(pin, net="")
    fps = {}
    for foot in children(tree, "footprint"):
        fields = {p[1]: p[2] for p in children(foot, "property")}
        ref = fields.pop("Reference")
        fields.pop("Value")
        assert attr(foot, "path") == project_path(ref)
        excluded = "exclude_from_bom" in next(children(foot, "attr"), [])
        fps[ref] = (foot[1], excluded, {n: v for n, v in fields.items() if n in ("LCSC", "MPN", "ESR")})
    folder = sch.parent / "schematics"
    folder.mkdir(exist_ok=True)
    root = Drawing(0, sch.stem, parts, fps)
    root_diagram(root)
    root.save(sch)
    libs = {}
    for i, (tag, title) in enumerate(PAGES, 1):
        page = Drawing(i, sch.stem, parts, fps)
        layout(page)
        page.save(folder / f"rev04_{tag}.kicad_sch")
        for key, lib in page.libs.items():
            assert libs.setdefault(key, lib) == lib
    (folder / "NOVA04.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20241209) (generator "kicad_symbol_editor")\n'
        + "\n".join(f'(symbol "{k}" {v})' for k, v in sorted(libs.items()))
        + "\n)\n"
    )
    table = sch.parent / "sym-lib-table"
    record = (
        '(lib (name "NOVA04")(type "KiCad")(uri "$'
        + '{KIPRJMOD}/schematics/NOVA04.kicad_sym")(options "")(descr "NOVA AX16 Rev 0.4 pin map"))'
    )
    if not table.exists():
        table.write_text("(sym_lib_table (version 7)\n" + record + "\n)\n")
    elif record not in table.read_text():
        raise ValueError("Unexpected symbol table, preserve existing libraries")
