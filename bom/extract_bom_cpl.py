#!/usr/bin/env python3
"""Rebuild the NOVA A0 review BOM/CPL, audit, costing and offline iBOM.

Python 3.9+, standard library. No network, KiCad install, or run-time pricing
dependency. By default both CSVs include every board object for reconciliation.
--smt-only limits the two CSVs to catalogued SMD candidates for DFM review.
"""
import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_HALF_UP
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "hardware/pcie_accel_20l.kicad_pcb"
AS_OF = "2026-12-14"
FX = D("7.20")  # budget conversion, not a spot exchange quote
BOM_HEADER = ["Comment", "Designator", "Footprint", "LCSC Part #", "Manufacturer",
              "MPN", "Library Type", "Specs", "Unit Price USD", "Status"]
CPL_HEADER = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]


@dataclass(frozen=True)
class Part:
    code: str
    maker: str
    mpn: str
    library: str
    spec: str
    tiers: str
    status: str = "SMT candidate"

    def price(self, qty):
        # All relevant tier starts through the largest modeled lot.
        return max((int(start), D(usd)) for start, usd in
                   (p.split(":") for p in self.tiers.split()) if int(start) <= qty)[1]


# SKU and MPN checked on https://www.lcsc.com/product-detail/{code}.html
# Library flags and USD tier starts from https://jlcpcb.com/partdetail/{code}
# Keys are the *specific* custom Value/footprint pairs on this board.
SAMSUNG = "Samsung Electro-Mechanics"
UNI = "UNI-ROYAL"
RES = " ±1% 50V 62.5mW ±100ppm/°C"
PARTS = {
    "100n_0402": Part("C1525", SAMSUNG, "CL05B104KO5NNNC", "Basic",
                      "100nF 16V X7R ±10%", "1:0.0021 1000:0.0016 3000:0.0013"),
    "220n_0402": Part("C730432", SAMSUNG, "CL05B224KQ5NNNC", "Extended",
                      "220nF 6.3V X7R ±10%", "1:0.0091 500:0.0073"),
    "1u_0402": Part("C52923", SAMSUNG, "CL05A105KA5NQNC", "Basic",
                    "1µF 25V X5R ±10%", "1:0.0047 1000:0.0036"),
    "10p_0402": Part("C32949", SAMSUNG, "CL05C100JB5NNNC", "Basic",
                     "10pF 50V C0G ±5%", "1:0.0049"),
    "10u_0603": Part("C19702", SAMSUNG, "CL10A106KP8NNNC", "Basic",
                     "10µF 10V X5R ±10%", "1:0.0099 200:0.0076 600:0.0066"),
    "22u_0603": Part("C2880349", "Taiyo Yuden", "EDK107BBJ226MA-T", "Extended",
                     "22µF 16V X5R ±20% • check 12V transients and DC bias before fit",
                     "1:0.1910 50:0.1528 150:0.1365 500:0.1159"),
    "1u_0805": Part("C28323", SAMSUNG, "CL21B105KBFNNNE", "Basic",
                    "1µF 50V X7R ±10%", "1:0.0233 100:0.0187 300:0.0166 2000:0.0151 4000:0.0145"),
    "10u_0805": Part("C15850", SAMSUNG, "CL21A106KAYNNNE", "Basic",
                     "10µF 25V X5R ±10%", "1:0.0221 200:0.0167 600:0.0142 2000:0.0124"),
    "22u_0805": Part("C45783", SAMSUNG, "CL21A226MAQNNNE", "Basic",
                     "22µF 25V X5R ±20% • check effective C at 12V",
                     "1:0.0731 200:0.0587 600:0.0512 2000:0.0451"),
    "47u_0805": Part("C16780", SAMSUNG, "CL21A476MQYNNNE", "Basic",
                     "47µF 6.3V X5R ±20% • 0.85V rail",
                     "1:0.0375 100:0.0301 300:0.0264 2000:0.0231 4000:0.0221"),
    "10K_0402": Part("C25744", UNI, "0402WGF1002TCE", "Basic", "10kΩ" + RES, "1:0.0009 1000:0.0007"),
    "2K2_0402": Part("C25879", UNI, "0402WGF2201TCE", "Basic", "2.2kΩ" + RES, "1:0.0011"),
    "680_0402": Part("C25130", UNI, "0402WGF6800TCE", "Extended", "680Ω" + RES, "1:0.0010"),
    "0R_0402": Part("C17168", UNI, "0402WGF0000TCE", "Basic",
                    "0Ω link 50V 62.5mW • verify jumper current", "1:0.0010"),
    "GREEN_0603": Part("C72043", "Everlight", "19-217/GHC-YR1S2/3T", "Extended",
                       "Green 518nm 3.3V @20mA • board pad 1 = A, verify low-current brightness", "1:0.0239"),
    "BLUE_0603": Part("C72041", "Everlight", "19-217/BHC-ZL1M2RY/3T", "Extended",
                      "Blue 468nm 2.8V @5mA • board pad 1 = A", "1:0.0218"),
    "AMBER_0603": Part("C729291", "PARALIGHT", "LC191JFCT-UEI", "Extended",
                       "Amber 611nm 2.2V @5mA • board pad 1 = A", "1:0.0164"),
    "WHITE_0603": Part("C2290", "Hubei KENTO Elec", "KT-0603W", "Basic",
                       "White 2.6–3.1V @5mA • board pad 1 = A", "1:0.0123"),
    "XTAL_25MHz_3225": Part("C53454381", "YXC", "XL2EL89CKI-111YLC-25M", "Extended",
                            "25MHz 3225-4P CL 8pF ±10ppm stability ±20ppm • check load and ESR",
                            "1:0.0778 50:0.0613"),
    "JTAG_2x5_1P27": Part("C5372809", "HCTL", "PZ127-2-05-Z", "Extended",
                          "2×5 1.27mm THT 1A • check 0.56mm finished holes and pin 1",
                          "1:0.1340 50:0.1067", "THT review"),
}
PARTS["100n_0402_PCIE_AC"] = PARTS["100n_0402"]

CONCEPT = {
    "NOVA_AX16_BGA400": "AMD Versal Prime • new BGA, power tree and I/O map required",
    "DDR5_x8_FBGA": "Micron MT60B2G8HB DDR5 x8 • replace custom ball map and retrain memory",
    "LowJitter_PLL_2OUT_QFN20": "Skyworks Si5341 • remap clock outputs, package and rails",
    "I2C_IO16_QFN24": "TI TCA9535 • redesign pin map and I²C strap network",
    "VDDQ_Buck_12A_LGA": "TI TPSM846C23 • reselect module and compensation for 1.1V",
    "DIGITAL_PWM_4PH_QFN32": "Infineon XDPE12284C • redesign PWM and sensing",
    "DrMOS_60A_6x6": "MPS MP86945A family • recheck continuous current, cooling and land pattern",
}
# These real references are deliberately kept out of the order-code field.
REVIEW = {
    "QSPI_NOR_256M_SO8": "BOYAMICRO BY25FQ256ESSIG C46638715 2.7–3.6V SOP8-208mil, check span. Winbond W25Q256JVFIM C2641269 is SOIC-16, needs redesign",
    "220nH_60A_8x8": "FXL0840-R22-M C5359190 220nH 8.8×8.2mm, 36A rated / 60A saturation only • reselect for thermal load",
    "QSFP28_38_Cage": "CND-tek C50159077 host 38P + C50159078 cage • verify full assembly, pinout, holes and panel",
    "PCIe_AUX_8P_4P2": "HCTL HC-5557-2*4AW C2845789 4.2mm • verify PCIe keying, sense, current and mounting",
}
MECH = {
    "Mount_M3_NPTH": "3.18mm NPTH • board feature",
    "PCIe_CEM_x16_HHHL": "164 integral gold contacts • A0 specifies 20° bevel",
}


def lookup(value, footprint):
    if value != footprint:
        raise ValueError(f"Unreviewed Value/footprint pair {value!r} / {footprint!r}")
    if value in PARTS:
        return PARTS[value]
    if value in CONCEPT:
        return Part("", "", "CONCEPT_TBD", "", "Reference only • " + CONCEPT[value], "",
                    "DNP (Concept Placeholder)")
    if value in REVIEW:
        return Part("", "", "", "", "Extended references only • " + REVIEW[value], "", "DNP (Engineering Review)")
    if value in MECH:
        return Part("", "", "", "", MECH[value], "", "Excluded (PCB feature)")
    raise ValueError(f"No sourcing decision for {value}")


TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^\s()"]+')


def forms(source):
    """Stream selected top-level s-expressions. Ignore zones and nested lookalikes."""
    keep = {"footprint", "gr_line", "gr_arc", "gr_poly", "gr_text", "segment", "via"}
    stack = []
    depth = 0
    for match in TOKEN.finditer(source):
        t = match[0]
        if t == "(":
            depth += 1
            if stack:
                stack.append([])
        elif t == ")":
            if stack:
                node = stack.pop()
                if stack:
                    stack[-1].append(node)
                else:
                    yield node
            depth -= 1
        elif stack:
            stack[-1].append(json.loads(t) if t.startswith('"') else t)
        elif depth == 2 and t in keep:
            stack.append([t])
    if depth or stack:
        raise ValueError("Unbalanced KiCad file")


def children(tree, name):
    return (n for n in tree if isinstance(n, list) and n[0] == name)


def child(tree, name, default=()):
    return next(children(tree, name), default)


def at(tree):
    point = child(tree, "at")
    return float(point[1]), float(point[2]), float(point[3]) if len(point) > 3 else 0.0


def xy(tree, name):
    return tuple(map(float, child(tree, name)[1:3]))


def read_component(tree):
    props = {p[1]: p[2] for p in children(tree, "property")}
    ref, value, fp = props["Reference"], props["Value"], tree[1]
    x, y, angle = at(tree)
    pads = list(children(tree, "pad"))
    layer = {"F.Cu": "Top", "B.Cu": "Bottom"}[child(tree, "layer")[1]]
    # This generator draws some *vertical* MLCCs at KiCad footprint angle 0.
    # Derive the long axis for symmetric passives, keeping source angles too.
    rotation = angle
    if ref.startswith(("C", "R")) and len(pads) == 2:
        ax, ay, _ = at(pads[0])
        bx, by, _ = at(pads[1])
        rotation += math.degrees(math.atan2(ay - by, bx - ax)) % 180
    return dict(ref=ref, value=value, fp=fp, x=x, y=y, layer=layer,
                angle=angle, rotation=rotation % 360, pad_count=len(pads),
                attr=child(tree, "attr")[1], tree=tree, part=lookup(value, fp))


def read_board(source):
    parts, graphics = [], []
    for tree in forms(source):
        if tree[0] == "footprint":
            parts.append(read_component(tree))
        else:
            graphics.append(tree)
    parts.sort(key=lambda p: tuple(int(v) if v.isdigit() else v for v in re.split(r"(\d+)", p["ref"])))
    if not parts or len({c["ref"] for c in parts}) != len(parts):
        raise ValueError("Missing or duplicate designators")
    return parts, graphics


def group_parts(parts):
    groups = defaultdict(list)
    for c in parts:
        groups[c["value"], c["fp"]].append(c)
    result = []
    for (value, fp), items in groups.items():
        part = items[0]["part"]
        result.append(dict(value=value, fp=fp, code=part.code, maker=part.maker, mpn=part.mpn,
                           library=part.library, spec=part.spec, status=part.status,
                           price=f"{part.price(1):.4f}" if part.code else "",
                           refs=[c["ref"] for c in items]))
    return result


def write_csv(name, header, rows):
    with (ROOT / "bom" / name).open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(header)
        writer.writerows(rows)


def write_assembly(parts):
    write_csv("bom_jlcpcb.csv", BOM_HEADER,
              ([g["value"], ",".join(g["refs"]), g["fp"], g["code"], g["maker"],
                g["mpn"], g["library"], g["spec"], g["price"], g["status"]]
               for g in group_parts(parts)))
    # KiCad absolute origin in mm. Positive Y up, positive angles CCW.
    write_csv("cpl_jlcpcb.csv", CPL_HEADER,
              ([c["ref"], f'{c["x"]:.4f}mm', f'{-c["y"]:.4f}mm', c["layer"], f'{c["rotation"]:g}']
               for c in parts))


def money(x):
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def audit(parts, digest, csv_count):
    qty = Counter(c["part"] for c in parts if c["part"].code)
    smd = [c for c in parts if c["part"].code and c["attr"] == "smd"]
    matched = sum(qty.values())
    unique = dict(Counter(p.library for p in qty))
    feeds = Counter(lib for lib, _, _ in {
        (c["part"].library, c["part"].code, c["layer"]) for c in smd})
    libraries = Counter(c["part"].library for c in parts if c["part"].code)
    prices = {n: sum(count * p.price(count * n) for p, count in qty.items()) for n in [1, 5, 100]}
    if len(qty) != len({part.code for part in qty}):
        raise ValueError("Conflicting snapshots for one LCSC SKU")
    report = dict(
        board=str(BOARD.relative_to(ROOT)), board_sha256=digest,
        total_footprints=len(parts), total_pads=sum(c["pad_count"] for c in parts),
        layers=dict(Counter(c["layer"] for c in parts)),
        catalog_date=AS_OF, currency="USD", cny_per_usd=float(FX),
        matched_lcsc_count=matched, matched_lcsc_percent=round(100 * matched / len(parts), 4),
        matched_unique_skus=len(qty), library_counts=dict(libraries), unique_skus_by_library=unique,
        smt_candidates=len(smd), smt_joints=sum(c["pad_count"] for c in smd),
        feeder_loads_by_library=dict(feeds), feeder_basis="One load per SMD SKU per side",
        tht_review=[c["ref"] for c in parts if c["part"].status == "THT review"],
        concept_placeholders=[dict(reference=c["ref"], value=c["value"], suggestion=CONCEPT[c["value"]])
                              for c in parts if c["value"] in CONCEPT],
        engineering_review=[dict(reference=c["ref"], reason=c["part"].spec)
                            for c in parts if c["value"] in REVIEW],
        excluded_board_features=[c["ref"] for c in parts if c["value"] in MECH],
        csv_designators=csv_count, csv_scope="Full audit" if csv_count == len(parts) else "SMD candidates",
        production_ready=False,
        cpl_basis="KiCad absolute X, -Y in mm, CCW. R/C long axis relative to horizontal.",
        kicad_angles_deg=dict(Counter(c["angle"] for c in parts)),
        cpl_angle_changes=[dict(reference=c["ref"], kicad_deg=c["angle"], cpl_deg=c["rotation"])
                           for c in parts if c["angle"] != c["rotation"]],
        common_bom_usd=float(prices[1]), common_bom_cny=float(money(prices[1] * FX)),
        common_bom_by_lot=[dict(boards=n, usd_per_board=float(u), cny_per_board=float(money(u * FX)),
                                usd_lot=float(money(u*n)), cny_lot=float(money(u*n*FX)))
                           for n, u in prices.items()],
        catalog=[dict(lcsc=p.code, mpn=p.mpn, library=p.library, qty=count,
                      usd_unit_by_lot={n: float(p.price(n * count)) for n in prices},
                      lcsc_url=f"https://www.lcsc.com/product-detail/{p.code}.html",
                      price_url=f"https://jlcpcb.com/partdetail/{p.code}") for p, count in qty.items()])
    return report, qty, prices


def costs(report, qty, prices):
    """Build the three scenarios from the same SKUs used for both exports."""
    def dual(x):
        return f"${money(x):,.2f} / ¥{money(x * FX):,.2f}"

    def spread(lo, hi):
        return f"${money(lo):,.2f}–{money(hi):,.2f} / ¥{money(lo * FX):,.2f}–{money(hi * FX):,.2f}"

    loads = report["feeder_loads_by_library"]
    joints = report["smt_joints"]
    nmatch = report["matched_lcsc_count"]
    board_rows = [
        ("20 层基板及工程费 / Lamination & tooling", 900, 1450, 11500),
        ("盘中孔填平镀铜盖帽 / Filled & capped VIPPO", 0, 250, 1800),
        ("背钻 / Backdrill", 0, 160, 1100),
        ('30 µin 硬金及 45° 斜边 / Hard gold & bevel', 0, 140, 600),
    ]
    totals = [sum(D(row[i]) for row in board_rows) for i in (1, 2, 3)]
    lots = (5, 5, 100)
    common = [n * prices[n] for n in lots]
    rows = [*board_rows, ("**裸板合计 / Bare boards**", *totals),
            (f"通用物料 × {nmatch} / Catalogued BOM", *common)]
    assembly = [
        ("双面开机及钢网 / Setup + stencil", *([D("51.12") + D("16.42")] * 3)),
        ("基础库上料 / Basic loads × " + str(loads["Basic"]), *([D("1.53") * loads["Basic"]] * 3)),
        ("扩展库上料 / Extended loads × " + str(loads["Extended"]), *([D("1.53") * loads["Extended"]] * 3)),
        ("贴片焊点 / SMT joints", *(n * joints * D("0.0016" if n * joints <= 50000 else "0.0013") for n in lots)),
        ("J4 人工焊接 / Manual THT", *(D("3.58") + n * 10 * D("0.0164") for n in lots)),
        ("工装及最低处理费 / Fixtures + min. handling",
         D("31.35"), D("31.35"), D("55.97")),
    ]
    subtotals = [totals[i] + common[i] + sum(r[i+1] for r in assembly) for i in range(3)]
    rows.extend(assembly)
    rows.extend([("**部分装配合计 / Partial build**", *subtotals),
                 ("**部分装配单板 / Per board**", *(x / n for x, n in zip(subtotals, lots)))])
    lines = [f"""# NOVA AX16 · 成本拆解 / Cost analysis

**A0 · {AS_OF} · 20L · 167.65 × 68.90 mm · 1.60 mm**  
全板 {report['total_footprints']} 个封装中，{nmatch} 个位号对应 {len(qty)} 个立创料号。按单板数量采购，通用件合计 **${prices[1]:.4f} / ¥{money(prices[1]*FX)}**。板厂费用为预算假设，物料按下表公开阶梯价计算，均未锁价。  
{nmatch} catalogue matches out of {report['total_footprints']} placements. The single-board basket uses published price breaks. Fabrication is a planning estimate. No supplier quotation or build approval is implied.

## 01 · 三种批量 / Three order scenarios

整单金额以 **USD / CNY** 表示，最后一行除以批量。采用预算汇率 1 USD = {FX} CNY，各项以未舍入数相加后四舍五入。  
**USD / CNY** per lot except the last row. Fixed planning FX, calculated before rounding.

| 成本 / Item | 5 × FR-4 概念板 / Study | 5 × Megtron 6 高速 / Pilot | 100 × Megtron 6 高速 / Volume |
|:--|--:|--:|--:|"""]
    for label, *amounts in rows:
        lines.append("| " + label + " | " + " | ".join(dual(D(v)) for v in amounts) + " |")
    lines.append(f"""
**工艺边界 / Fabrication scope.** FR-4 仅作几何与装配评估，省略 VIPPO、背钻和选择性硬金，需先由板厂核准可制造性。原板注明盘中孔填平盖帽、20° 斜边。高速预算按指定的 Megtron 6、VIPPO、背钻、30 µin 硬金和 **45°** 斜边测算。斜边角、层压参数、背钻深度须另行签核，不能据此更改原板或下单。  
The FR-4 study omits mandatory via filling and edge finishing, so it is conditional on fab review and unsuitable for functional validation. Both high-speed scenarios assume Megtron 6 plus the listed processes. Resolve **20° in A0 vs 45° in the budget** before release. [20L prototype context](https://www.atlaspcb.com/blog/multilayer-pcb-cost-2026-pricing-analysis/) and [Megtron 6 comparison](https://www.ltpcba.com/de/knowledge-base/pcb-manufacturing-knowledge/hdi-pcb-cost-breakdown-microvia-stack-layer-count/) use different geometries. Process allocations above are explicit engineering assumptions.

**装配口径 / Assembly basis.** 参考 [JLCPCB Standard 双面费率 / standard assembly rates](https://jlcpcb.com/help/article/pcb-assembly-price)。基础库和扩展库均按每面每种 SMT 物料一次上料，每次 $1.53。J4 单独按 10 个通孔人工焊接估算。  
Assume one feeder per SMD SKU per side, $51.12 setup, $16.42 stencil, {joints} SMD joints/board at $0.0016 (5) or $0.0013 (100) per joint. J4 adds $3.58/order plus $0.0164/joint. Fixture allowance is $16.42 or $41.04 plus $14.93 minimum handling. Actual charges depend on panelization and reuse.

## 02 · 通用物料核算 / Catalogue basket

同一料号先合并全批需求再取阶梯单价。例如 C1525 合并 PCIe 与普通去耦。点击料号查立创型号，点击库别查嘉立创价格。  
Unit prices are USD at **1 / 5 / 100 boards**, aggregated by SKU across both sides. Links point to LCSC identity and JLCPCB tier pricing. Last column is the one-board extension in USD / CNY.

| 料号 / SKU | 库 / Library | MPN | 每板 / Qty | 1 | 5 | 100 | 单板金额 / Extension |
|:--|:--|:--|--:|--:|--:|--:|--:|""")
    for part, count in qty.items():
        rates = " | ".join(f"{part.price(count * n):.4f}" for n in (1, 5, 100))
        cost = count * part.price(count)
        lines.append(f"| [{part.code}](https://www.lcsc.com/product-detail/{part.code}.html) "
                     f"| [{part.library}](https://jlcpcb.com/partdetail/{part.code}) | {part.mpn} "
                     f"| {count} | {rates} | ${cost:.4f} / ¥{money(cost * FX)} |")
    lines.append(f"""
通用件每板 / Basket per board • **5 pcs {dual(prices[5])}** · **100 pcs {dual(prices[100])}**.  
MLCC 需复核直流偏压，尤其是 C185、C187、C189、C191、C193 的 12 V 工作点与 16 V 额定值。核验 LED 极性、低电流亮度、晶体负载、J4 成品孔径。  
Check effective capacitance and transient margin on 12 V, especially the five 16 V parts above. Verify LED polarity, low-current brightness, crystal load and J4 finished drill.

## 03 · 改板后增量 / Redesign allowances

下表为**每板物料增量**，按功能类比，未计入部分装配合计。概念板默认不装。  
Per-board **material** allowances after redesign. The FR-4 study omits these parts. No pin compatibility or volume discount is assumed for the controller or DRAM.

| 功能 / Function | 5 × FR-4 | 5 × 高速 / Pilot | 100 × 高速 / Volume |
|:--|--:|--:|--:|""")
    # One host and one cage per port. Two ports; upper bound includes a
    # sourcing contingency for mechanical variants, without optical modules.
    qsfp5 = 2 * (D("2.3414") + D("2.5227"))
    qsfp100 = 2 * (D("1.7581") + D("1.9623"))
    extras = [
        ("U1 · 主控 / Versal-class proxy", (2500, 8000), (2500, 8000)),
        ("U2–U5 · 4 × DDR5 x8", (60, 200), (60, 200)),
        ("J2–J3 · 2 × QSFP28 插座和笼子 / socket + cage", (qsfp5, 40), (qsfp100, 32)),
        ("U6, U8–U14, L1–L4, J5, U7 · 时钟、电源等 / clock, power, I/O, flash, AUX", (60, 200), (45, 170)),
    ]
    for name, pilot, volume in extras:
        lines.append(f"| {name} | DNP | {spread(*map(D, pilot))} | {spread(*map(D, volume))} |")
    ranges = [tuple(sum(D(r[i][j]) for r in extras) for j in (0, 1)) for i in (1, 2)]
    lines.append(f"| **增量 / Extra per board** | — | {spread(*ranges[0])} | {spread(*ranges[1])} |")
    combined = [spread(*(subtotals[i] + x * lots[i] for x in ranges[i-1])) for i in (1, 2)]
    lines.append(f"| **部分装配 + 增量整单 / Partial build + extra parts per lot** | {dual(subtotals[0])} | {combined[0]} | {combined[1]} |")
    lines.append(f"""
- 主控与 DDR5 为架构级预算，采购前需重新设计引脚、供电和布线。/ Controller and DRAM ranges are planning assumptions. [Versal Prime](https://www.digikey.com/en/products/detail/amd/XCVM1802-1LLIVSVD1760/15907982) uses 1,760 balls, while U1 has 400. [Micron DDR5 x8](https://www.micron.com/products/memory/dram-components/ddr5-sdram/part-catalog/part-detail/mt60b2g8hb-56b-g) is a functional reference.
- QSFP28 下限为每板两套，按 10 / 200 套阶梯计算。上限为结构选型预留，不含光模块。/ Lower bound uses two [C50159077 hosts](https://jlcpcb.com/partdetail/C50159077) and two [C50159078 cages](https://jlcpcb.com/partdetail/C50159078) at the lot break. Check all holes, mounting and pinout. Upper bounds allow for mechanical variants. Optics excluded.
- 电感标称 60 A 需澄清。/ [C5359190](https://jlcpcb.com/partdetail/C5359190) is rated 36 A with 60 A saturation. Check [J5 keying](https://www.lcsc.com/product-detail/C2845789.html). [W25Q256JVFIM](https://www.lcsc.com/product-detail/C2641269.html) has 16 pins. Even the [SOP-8 alternative](https://www.lcsc.com/product-detail/C46638715.html) requires span review. All eight positions remain DNP.
- 未计附加物料的装配、检测、研发、损耗、起订量、库存、包装、物流与税。/ Excludes incremental assembly, X-ray/test, development, attrition, MOQ, stock risk, packing, freight and tax. Obtain a DFM review and fresh quote before release.

## 04 · 数据与坐标 / Export controls

默认 BOM 和 CPL 保留全部位号供核账，**禁止直接投产**。脚本加 `--smt-only` 可在相同路径重写两份 CSV，仅保留 {report['smt_candidates']} 个贴片候选；不带参数重建全量。机贴前仍需确认原点、方向、料带极性及钢网。  
The default pair is a full audit, including DNP and board features. Use `python3 bom/extract_bom_cpl.py --smt-only` for a candidate-only CSV pair at the same paths. Rerun without flags for the full inventory. [CPL units](https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly) are mm with KiCad absolute X and negated Y, CCW positive through the board. Footprint anchors on DNP objects are for reference. {len(report['cpl_angle_changes'])} vertical R/C sites use the pad axis despite zero source rotation. Confirm Gerber alignment and tape orientation in assembly preview.

[交互 BOM / Interactive BOM](ibom.html) · [价格与角度审计 / Audit](../audit/bom_summary.json) · [源文件 / Generator](../bom/extract_bom_cpl.py)
""")
    return "\n".join(lines)


def point(pair):
    return " ".join(f"{v:.7g}" for v in pair)


def edge_path(edges):
    """Follow the single ordered Edge.Cuts loop on A0, retaining the PCIe key arc."""
    first = prev = xy(edges[0], "start")
    path = ["M" + point(first)]
    coords = []
    for line in edges:
        a, b = xy(line, "start"), xy(line, "end")
        if prev != a:
            raise ValueError("Expected one ordered Edge.Cuts loop")
        if line[0] == "gr_line":
            path.append("L" + point(b))
        else:
            m = xy(line, "mid")
            cross = (m[0]-a[0])*(b[1]-a[1]) - (m[1]-a[1])*(b[0]-a[0])
            radius = math.dist(a, m)*math.dist(m, b)*math.dist(a, b)/(2*abs(cross))
            large = sum((a[i]-m[i])*(b[i]-m[i]) for i in (0, 1)) > 0
            path.append(f"A{radius:g} {radius:g} 0 {int(large)} {int(cross > 0)} {point(b)}")
        prev = b
        coords.append(b)
    if prev != first:
        raise ValueError("Open outline")
    return "".join(path) + "Z", [max(axis) for axis in zip(*coords)]


def silkscreen(tree):
    kind = tree[0]
    if kind == "gr_text":
        x, y, angle = at(tree)
        effects = child(tree, "effects")
        size = xy(child(effects, "font"), "size")[0]
        flip = -1 if "mirror" in child(effects, "justify") else 1
        return (f'<text transform="translate({x} {y}) rotate({-angle}) scale({flip} 1)" '
                f'font-size="{1.24*size:g}">{escape(tree[1])}</text>')
    width = float(child(child(tree, "stroke"), "width")[1])
    if kind == "gr_line":
        return (f'<path stroke="currentColor" stroke-width="{width}" '
                f'd="M{point(xy(tree,"start"))}L{point(xy(tree,"end"))}"/>')
    if kind == "gr_poly":
        points = " ".join(point(map(float, pt[1:])) for pt in children(child(tree, "pts"), "xy"))
        return f'<polygon points="{points}"/>'
    raise ValueError(kind)


def draw_part(c, side):
    tree = c["tree"]
    pads = [p for p in children(tree, "pad") if
            {side + ".Cu", "*.Cu"}.intersection(child(p, "layers")[1:])]
    if not pads:
        return ""
    ref = escape(c["ref"])
    # KiCad stores local pad centres but absolute pad angles.
    out = [f'<g class="chip" data-ref="{ref}" transform="translate({c["x"]} {c["y"]}) rotate({-c["angle"]})">']
    if c["layer"] == ("Top" if side == "F" else "Bottom"):
        for rect in children(tree, "fp_rect"):
            x, y = xy(rect, "start")
            right, bottom = xy(rect, "end")
            out.append(f'<rect class="body" x="{min(x,right)}" y="{min(y,bottom)}" '
                       f'width="{abs(right-x):g}" height="{abs(bottom-y):g}" rx=".08"/>')
            if len(pads) <= 4:
                out.append(f'<rect class="locator" x="{min(x,right)-.53:g}" y="{min(y,bottom)-.53:g}" '
                           f'width="{abs(right-x)+1.06:g}" height="{abs(bottom-y)+1.06:g}" rx=".3"/>')
        for line in children(tree, "fp_line"):
            out.append(f'<path class="mark" d="M{point(xy(line,"start"))}L{point(xy(line,"end"))}"/>')
    for pad in pads:
        x, y, angle = at(pad)
        w, h = xy(pad, "size")
        ratio = float(child(pad, "roundrect_rratio", ["", 0])[1])
        r = w/2 if pad[3] == "circle" else min(w, h) * ratio
        style = "pad" + (" finger" if pad[2] == "connect" else "")
        net = child(pad, "net", ["", "", ""])[2]
        title = escape(" · ".join(s for s in [ref, pad[1], net] if s))
        out.append(f'<rect class="{style}" x="{x-w/2:.6g}" y="{y-h/2:.6g}" width="{w}" height="{h}" '
                   f'rx="{r:g}" transform="rotate({c["angle"]-angle} {x} {y})"><title>{title}</title></rect>')
        drill = child(pad, "drill")
        if drill:
            out.append(f'<circle class="hole" cx="{x}" cy="{y}" r="{float(drill[1])/2}"/>')
    return "".join(out) + "</g>"


def draw_board(parts, gfx):
    outline, bounds = edge_path([g for g in gfx if child(g, "layer", ["", ""])[1] == "Edge.Cuts"])
    tracks, silks, vias = defaultdict(list), defaultdict(list), defaultdict(list)
    for item in gfx:
        kind = item[0]
        if kind == "via":
            vias[float(child(item, "size")[1])].append("M" + point(xy(item, "at")) + "h0")
            continue
        layer = child(item, "layer")[1]
        if kind == "segment" and layer in ("F.Cu", "B.Cu"):
            width = float(child(item, "width")[1])
            tracks[layer[0], width].append("M" + point(xy(item, "start")) + "L" + point(xy(item, "end")))
        if layer in ("F.SilkS", "B.SilkS"):
            silks[layer[0]].append(silkscreen(item))
    out = []
    for side in "FB":
        flip = f"translate({bounds[0]} 0) scale(-1 1)" if side == "B" else ""
        out.append(f'<g id="face{side}"><g transform="{flip}"><path class="substrate" d="{outline}"/>')
        for (s, width), segments in tracks.items():
            if side == s:
                out.append(f'<path class="track" stroke-width="{width}" d="{"".join(segments)}"/>')
        for width, segments in vias.items():
            out.append(f'<path class="via" stroke-width="{width}" d="{"".join(segments)}"/>')
        out.extend(draw_part(c, side) for c in parts)
        out.append('<g class="silk">' + "".join(silks[side]) + '</g></g></g>')
    return "".join(out), bounds


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<title>NOVA AX16 · Interactive BOM</title>
<style>
:root{color-scheme:dark;--base:#090f18;--panel:#101924;--raised:#182534;--line:#253444;--mint:#69ebca;--text:#ecf3fa;--muted:#9aafc3;--blue:#95bcff;--gold:#ffd085;--mono:ui-monospace,'SFMono-Regular',Menlo,monospace}
*{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:#375066 transparent}
body{margin:0;background:var(--base);font:13px -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',sans-serif;color:var(--text);height:100dvh;display:flex;flex-direction:column}
h1,h2,p{margin:0}button,input,select{font:inherit;color:inherit;background:none;border:0;min-width:0}
button,select,tr[data-group]{cursor:pointer}button:hover,select:hover{color:#fff;background:#263747}
:focus-visible{outline:2px solid var(--mint);outline-offset:-2px}
button,select{border-radius:6px}button{padding:6px 10px}
svg.icon{width:16px;height:16px;fill:none;stroke:currentColor;stroke-linecap:round;stroke-linejoin:round;stroke-width:1.65;vertical-align:middle}
header,.bar,.brand,.controls,.stat,.bottom,.legend,.specTitle,.lookup{display:flex;align-items:center}
header{height:74px;flex:none;padding:0 24px;gap:24px;border-bottom:1px solid var(--line);background:#0e1621}
.brand{gap:13px;flex:1}.logo{width:40px;height:40px}
h1{font-size:21px;font-weight:730;letter-spacing:1px}h1 span{color:var(--mint)}
small,.note,.legend,.bottom{font-size:11px;color:var(--muted)}small{display:block;margin-top:4px;letter-spacing:.7px}
.stat{padding-left:24px;border-left:1px solid var(--line);gap:10px;font-size:12px;color:var(--muted)}
.stat b{font:600 18px var(--mono);color:var(--text)}.stat:last-child b{color:var(--mint)}
main{flex:1;min-height:0;display:grid;grid-template-columns:clamp(449px,37vw,630px) minmax(0,1fr)}
aside,article{display:flex;flex-direction:column;min-height:0;min-width:0}
aside{border-right:1px solid var(--line);background:#101925}
article{background:#0c1420}
.bar{justify-content:space-between;height:58px;flex:none;padding:0 18px;gap:10px}
h2{font-weight:620;font-size:15px;white-space:nowrap}h2 em{font:11px var(--mono);letter-spacing:1.2px;font-style:normal;color:var(--muted);margin-left:8px}
#reset{color:var(--muted);font-size:12px;margin-right:-8px}
.filters{padding:0 16px 15px}
.lookup,select{border:1px solid #2e4053;background:#0b1420;color:var(--muted);border-radius:7px}
.lookup{padding:0 10px;gap:8px}.lookup:focus-within{border-color:var(--mint)}
input{height:36px;font-size:13px;flex:1;color:var(--text);outline:0!important}
input::placeholder{color:#869baf}kbd{border:1px solid var(--line);padding:1px 6px;border-radius:4px}
.options{margin-top:9px;display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:7px}
select{height:31px;font-size:12px;padding:0 6px;text-overflow:ellipsis}
select.chosen{color:var(--mint);border-color:#336b66}
.list{flex:1;overflow:auto;min-height:0;border-top:1px solid var(--line)}
table{width:100%;table-layout:fixed;border-spacing:0;text-align:left}
th{position:sticky;top:0;z-index:1;background:#182534;font-size:11px;color:#adc0d2;letter-spacing:.45px;font-weight:550;height:34px}
th,td{padding:0 7px;border-bottom:1px solid var(--line)}td{height:67px}
th:first-child,td:first-child{padding-left:17px}th:last-child,td:last-child{padding-right:16px;text-align:right}
th:nth-child(2),td:nth-child(2){text-align:center}
tr[data-group]:hover{background:#182738}tr.selected{background:#113034}tr.selected td:first-child{box-shadow:inset 3px 0 var(--mint)}
.name{font:600 13px var(--mono);text-overflow:ellipsis;overflow:hidden;white-space:nowrap;display:block}
.refs{margin-top:5px;white-space:nowrap;overflow:hidden;display:flex;gap:4px;align-items:center}
.refs button,#chips button{font:11px var(--mono);color:#b4c6d6;background:#1a2938;padding:3px 5px;border-radius:4px;flex-shrink:0}
.refs button:hover,#chips button:hover,#chips button.current,.refs button.current{background:var(--mint);color:#042023}
.refs .more{color:var(--mint);background:transparent}
.code,.unit,.qty{font:12px var(--mono)}
.unit{white-space:nowrap}.code{color:var(--blue)}.qty{font-size:13px}
.library{font-size:11px;margin-top:5px;display:block;color:var(--muted)}
.library.Basic{color:var(--mint)}.library.Extended{color:var(--blue)}.warn{color:var(--gold)}
.bottom{height:36px;justify-content:space-between;gap:8px;border-top:1px solid var(--line);padding:0 16px;font:11px var(--mono)}
.controls{gap:6px}.controls button{font-size:12px;color:var(--muted);height:31px}
.switch{display:flex;background:#070e17;padding:3px;border-radius:8px;border:1px solid #223141}
.switch button{height:26px;padding:0 12px}.switch button.on{background:#22433f;color:var(--mint);font-weight:600}
.controls button.on:not(.switch button){color:var(--mint)}
#viewport{position:relative;min-height:0;flex:1;overflow:hidden;background-color:#080f1a;background-image:radial-gradient(#203146 0.9px,transparent 1px);background-size:21px 21px;border-block:1px solid var(--line)}
#pcb{width:100%;height:100%;display:block;touch-action:none;cursor:grab;user-select:none}
#pcb.dragging,#pcb.dragging *{cursor:grabbing}
.substrate{fill:url(#boardF);stroke:#5081a1;stroke-width:.23}
#faceB .substrate{fill:url(#boardB);stroke:#547ca8}
.track,.via{fill:none;stroke-linecap:round;stroke:#62acca;opacity:.25}
.via{stroke:#80bada;opacity:.33}
.silk{color:#c1e7f4;fill:currentColor;opacity:.88;pointer-events:none;font-family:Arial,sans-serif;font-weight:600;text-anchor:middle;dominant-baseline:central}
.noSilk .silk{display:none}
.chip{cursor:pointer}.body{fill:#061623;fill-opacity:.44;stroke:#75a8c3;stroke-width:.088}
.mark{stroke:#ddfaff;stroke-width:.13}.pad{fill:#edc27d}.finger{fill:url(#gold)}.hole{fill:#080f1a;stroke:#c1d3e3;stroke-width:.08}
.chip:hover .body,.chip.active .body{fill:#04b597;fill-opacity:.48;stroke:var(--mint);stroke-width:.25}
.chip:hover .pad,.chip.active .pad{fill:#71ffe5;stroke:#b4fff3;stroke-width:.08}
.chip.active .pad{animation:pulse .62s ease-in-out 4 alternate}
.chip.active .hole,.chip:hover .hole{stroke:var(--mint);stroke-width:.35}
.locator{pointer-events:none;fill:none;stroke:none}
.chip.active .locator{stroke:var(--mint);stroke-width:1.25;vector-effect:non-scaling-stroke}
@keyframes pulse{from{fill:white}to{fill:#06c5a2}}
@media(prefers-reduced-motion:reduce){.chip.active .pad{animation:none}}
.legend{height:37px;justify-content:space-between;padding:0 18px;gap:12px}
.legend div{display:flex;align-items:center;gap:12px}
.dot:before{content:"";display:inline-block;width:7px;height:7px;border-radius:2px;margin-right:6px;background:var(--gold)}
.dot.active:before{background:var(--mint)}
#scale{font:11px var(--mono);color:var(--text)}
#tip{position:absolute;pointer-events:none;background:#02070ef5;color:white;box-shadow:0 4px 20px #0005;border:1px solid #32485b;font:12px var(--mono);border-radius:6px;padding:8px 10px;max-width:95%}
#details{background:var(--panel);border-top:1px solid var(--line);padding:14px 18px;height:145px;flex:none;overflow:auto}
.specTitle{gap:10px;margin-bottom:8px;flex-wrap:wrap}
.specTitle strong{font-size:15px}.specTitle .code{margin-left:auto}
#spec{font-size:12px;line-height:1.6;color:#b8c7d6;overflow-wrap:anywhere}
#chips{margin-top:9px;display:flex;gap:5px;flex-wrap:wrap}
#chips button{font-size:12px;padding:4px 7px}
#chips .all{color:var(--mint)}
.badge{color:var(--gold);border-radius:4px;padding:3px 6px;font:11px var(--mono);background:#392f22}
.badge.ok{color:var(--mint);background:#113631}
#empty{text-align:center;margin:45px 0;color:var(--muted)}
@media(max-width:1100px){.stat{padding-left:13px}.bar{padding:0 13px}header{gap:14px;padding:0 14px}h2 em,.hint{display:none}.switch button{padding:0 8px}}
@media(max-width:930px){.stat:nth-child(3),.viewerTitle,.legend .dot{display:none}article .bar{justify-content:center}.controls{gap:3px}.controls>button{padding:5px 7px}}
@media(max-width:820px){
 header{height:57px}.logo{width:30px;height:30px}h1{font-size:17px}small{font-size:9px}.stat{font-size:10px;flex-direction:column;gap:3px}.stat b{font-size:14px}.stat:nth-child(2){display:none}
 main{grid-template-columns:1fr;grid-template-rows:minmax(290px,52%) minmax(245px,48%);overflow:auto}
 article{grid-row:1}.bar{height:42px}.legend{height:22px}#details{height:clamp(86px,14vh,118px);padding:7px 12px}.specTitle{margin-bottom:4px}.specTitle strong{font-size:13px}
 aside{border-top:1px solid var(--line)}.filters{padding:0 9px 7px}.options{margin-top:5px}input{height:29px}.bottom{height:25px}
 th,td{padding:0 3px}td{height:58px}th:first-child,td:first-child{padding-left:10px}th:last-child,td:last-child{padding-right:9px}
 .unit,.code{font-size:11px}.name{font-size:12px}.refs{overflow-x:auto;scrollbar-width:none}.refs button{font-size:10px}.brand{gap:7px}
}
</style>
</head>
<body>
<header>
 <div class="brand">
 <svg class="logo" viewBox="0 0 42 42" aria-hidden="true"><path d="M2 34 16 8h6L8 34Zm10 0L26 8h6L18 34Zm10 0L36 8h5L27 34Z" fill="#69ebca"/></svg>
 <div><h1>NOVA <span>AX16</span></h1><small>INTERACTIVE BOM · A0 / 20L</small></div>
 </div>
 <div class="stat">位号<b id="total"></b></div>
 <div class="stat">立创匹配<b id="matches"></b></div>
 <div class="stat">单板通用件<b id="cost"></b></div>
</header>
<main>
<aside>
 <div class="bar"><h2>物料清单<em>COMPONENTS</em></h2><button id="reset">清除筛选 ↺</button></div>
 <div class="filters">
  <label class="lookup"><svg class="icon" viewBox="0 0 20 20"><circle cx="8" cy="8" r="5.7"/><path d="m12.2 12.2 5.5 5.5"/></svg>
  <input id="query" type="search" placeholder="搜索位号、型号、参数或料号" aria-label="搜索物料"><kbd>/</kbd></label>
  <div class="options">
   <select id="value" aria-label="值"><option value="">全部值</option></select>
   <select id="fp" aria-label="封装"><option value="">全部封装</option></select>
   <select id="code" aria-label="立创料号"><option value="">LCSC</option></select>
   <select id="status" aria-label="状态"><option value="">全部状态</option></select>
  </div>
 </div>
 <div class="list">
  <table><colgroup><col style="width:46%"><col style="width:11%"><col style="width:23%"><col style="width:20%"></colgroup>
  <thead><tr><th>值 / 封装 · 位号</th><th>数量</th><th>LCSC · 库别</th><th>单价 USD</th></tr></thead><tbody id="rows"></tbody></table>
  <p id="empty" hidden>没有匹配项 · 试试清除筛选</p>
 </div>
 <div class="bottom"><span id="count"></span><span id="subtotal"></span></div>
</aside>
<article>
 <div class="bar">
  <h2 class="viewerTitle">板图<em>PCB VIEW</em></h2>
  <div class="controls">
   <div class="switch"><button data-side="F">顶层</button><button data-side="B">底层</button><button data-side="FB">双面</button></div>
   <button id="silk" class="on" aria-pressed="true">丝印</button>
   <button id="out" aria-label="缩小"><svg class="icon" viewBox="0 0 20 20"><path d="M3 10h14"/></svg></button>
   <button id="in" aria-label="放大"><svg class="icon" viewBox="0 0 20 20"><path d="M3 10h14M10 3v14"/></svg></button>
   <button id="fit" aria-label="适应窗口" title="适应窗口 (F)"><svg class="icon" viewBox="0 0 20 20"><path d="M2 7V2h5m6 0h5v5m0 6v5h-5m-6 0H2v-5"/></svg></button>
  </div>
 </div>
 <div id="viewport">
 <svg id="pcb" xmlns="http://www.w3.org/2000/svg" aria-label="NOVA AX16 PCB">
  <defs>
   <linearGradient id="boardF" x2="1" y2="1"><stop stop-color="#123f54"/><stop offset="1" stop-color="#0d304a"/></linearGradient>
   <linearGradient id="boardB" x2="1" y2="1"><stop stop-color="#132e4c"/><stop offset="1" stop-color="#173d5b"/></linearGradient>
   <linearGradient id="gold" x2="0" y2="1"><stop stop-color="#f8cf76"/><stop offset=".5" stop-color="#ffdf93"/><stop offset="1" stop-color="#d89c43"/></linearGradient>
  </defs>
  @@SVG@@
 </svg>
 <div id="tip" hidden></div>
 </div>
 <div class="legend"><div><span class="dot">焊盘</span><span class="dot active">选中</span><span id="viewLabel"></span></div>
 <div><span class="hint">滚轮缩放 · 拖动平移 · 双击复位</span><span id="scale"></span></div></div>
 <section id="details" aria-live="polite">
  <div class="specTitle" id="title"></div><div id="spec"></div><div id="chips"></div>
 </section>
</article>
</main>
<script>
'use strict';
const {groups,items,bounds:[W,H],summary} = @@DATA@@;
const $ = id => document.getElementById(id);
const all = q => [...document.querySelectorAll(q)];
const esc = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const pcb=$('pcb'), query=$('query'), filters=all('.options select');
const refMap=new Map(), drawing=new Map();
const dollars=x=>'$'+Number(x).toFixed(4);
groups.forEach((g,i)=>g.refs.forEach(r=>refMap.set(r,i)));
for(const el of all('.chip')){
 const r=el.dataset.ref;
 if(!drawing.has(r))drawing.set(r,[]);
 drawing.get(r).push(el);
}
$('total').textContent=Object.keys(items).length;
$('matches').textContent=summary.matched+' · '+summary.percent.toFixed(1)+'%';
$('cost').textContent=dollars(summary.cost);
let side='',active=-1,focusRef='',view,full,drag;
const gap=7;
function renderView(){
 pcb.setAttribute('viewBox',view.join(' '));
 $('scale').textContent=Math.round(100*full[2]/view[2])+'%';
}
function fit(){
 full=[-4,-3,W+8,(side==='FB'?2*H+gap:H)+6];
 view=full.slice(); renderView();
}
function changeSide(next){
 side=next;
 $('faceF').style.display=side.includes('F')?'':'none';
 $('faceB').style.display=side.includes('B')?'':'none';
 $('faceB').setAttribute('transform','translate(0 '+(side==='FB'?H+gap:0)+')');
 $('viewLabel').textContent=({F:'顶层 · F.Cu',B:'底层 · B.Cu 镜像',FB:'上图 F.Cu  /  下图 B.Cu 镜像'})[side];
 for(const b of all('[data-side]')){
  const on=b.dataset.side===side;
  b.classList.toggle('on',on);b.setAttribute('aria-pressed',on);
 }
 fit();
}
function zoom(factor,x=view[0]+view[2]/2,y=view[1]+view[3]/2){
 const ratio=Math.max(1/36,Math.min(1.8,view[2]/full[2]/factor))*full[2]/view[2];
 view=[x+(view[0]-x)*ratio,y+(view[1]-y)*ratio,view[2]*ratio,view[3]*ratio];renderView();
}
function locate(ref){
 const el=drawing.get(ref).find(n=>n.getClientRects().length);
 if(!el)return;
 const rect=el.getBoundingClientRect();
 const p=new DOMPoint(rect.x+rect.width/2,rect.y+rect.height/2).matrixTransform(pcb.getScreenCTM().inverse());
 const scale=pcb.getScreenCTM().a;
 const factor=Math.max(1,Math.min(5,W*scale/(rect.width*1.45),H*scale/(rect.height*1.45)));
 view=[p.x-full[2]/(factor*2),p.y-full[3]/(factor*2),full[2]/factor,full[3]/factor];renderView();
}
all('[data-side]').forEach(b=>b.onclick=()=>changeSide(b.dataset.side));
$('fit').onclick=fit;$('in').onclick=()=>zoom(1.4);$('out').onclick=()=>zoom(1/1.4);
$('silk').onclick=e=>{
 const visible=e.currentTarget.classList.toggle('on');
 pcb.classList.toggle('noSilk',!visible);e.currentTarget.setAttribute('aria-pressed',visible);
};
function chipButton(r){
 return '<button data-pick="'+esc(r)+'" class="'+(r===focusRef?'current':'')+'">'+esc(r)+'</button>';
}
function details(){
 const g=groups[active];
 $('details').scrollTop=0;
 if(!g){
  $('title').innerHTML='<strong>装配审阅</strong><span class="badge">A0 · 概念板</span><span class="code">'+W+' × '+H+' mm</span>';
  $('spec').textContent='点击物料行高亮整组，点击位号放大定位。也可直接在板上选择器件。价格为 '+summary.date+' 的单板物料快照，未含 DNP 与装配。';
  $('chips').innerHTML=['U1','J2','Y1','C1','L1','U8'].filter(r=>refMap.has(r)).map(chipButton).join('');
  return;
 }
 const c=items[focusRef];
 const label=c?focusRef:g.refs.length+' ×';
 const coord=c?'  ·  '+c.layer+'  ·  CPL '+c.x+', '+(-c.y)+' mm / '+c.rotation+'°':'';
 $('title').innerHTML='<strong>'+esc(label+'  '+g.value)+'</strong><span class="badge '+(g.code?'ok':'')+'">'+esc(g.status)+'</span><span class="code">'+esc(g.code)+'</span>';
 $('spec').textContent=[g.maker,g.mpn,g.spec,g.price?dollars(g.price)+' × '+g.refs.length+' = '+dollars(g.price*g.refs.length):''].filter(Boolean).join('  ·  ')+coord;
 $('chips').innerHTML='<button class="all" data-entire>整组 '+g.refs.length+'</button>'+g.refs.map(chipButton).join('');
 if(c)$('chips').querySelector('.current').scrollIntoView({block:'nearest'});
}
function selectGroup(i,ref='',fromBoard=false){
 active=i;focusRef=ref;
 const g=groups[i];
 for(const el of all('.chip.active'))el.classList.remove('active');
 if(g){
  const refs=ref?[ref]:g.refs;
  if(!fromBoard){
   const needed=new Set(refs.map(r=>items[r].layer==='Top'?'F':'B'));
   if(needed.size>1)changeSide('FB');
   else if(!side.includes([...needed][0]))changeSide([...needed][0]);
   else fit();
   if(ref)locate(ref);
  }
  for(const r of refs)for(const el of drawing.get(r))el.classList.add('active');
 }
 all('tr[data-group]').forEach(row=>{
  row.classList.toggle('selected',Number(row.dataset.group)===i);
  row.setAttribute('aria-selected',row.classList.contains('selected'));
 });
 all('.refs [data-pick]').forEach(b=>b.classList.toggle('current',b.dataset.pick===ref));
 if(fromBoard)document.querySelector('tr.selected')?.scrollIntoView({block:'nearest'});
 details();
}
function choose(ref,fromBoard=false){
 const i=refMap.get(ref);
 if(!document.querySelector('tr[data-group="'+i+'"]'))resetFilters();
 selectGroup(i,ref,fromBoard);
}
for(const f of filters){
 if(f.id==='fp'||f.id==='value'){
  const shortcuts=new Set();
  for(const g of groups){
   const match=g.fp.match(/^([^_]+)_(0402|0603|0805)(?:_|$)/);
   if(match)shortcuts.add(f.id==='fp'?match[2]:match[1]);
  }
  for(const v of [...shortcuts].sort((a,b)=>a.localeCompare(b,'en',{numeric:true})))f.add(new Option(v,v));
 }
 const choices=[...new Set(groups.map(g=>g[f.id]))].filter(Boolean).sort((a,b)=>a.localeCompare(b,'en',{numeric:true}));
 for(const value of choices)f.add(new Option(value,value));
 if(f.id==='status')for(const lib of ['Basic','Extended'])f.add(new Option(lib,lib));
 f.onchange=renderList;
}
function accepts(f,g){
 const value=f.value;
 if(!value||value===g[f.id])return true;
 if(f.id==='status')return value===g.library;
 if(f.id==='fp')return g.fp.split('_').includes(value);
 if(f.id==='value')return g.value.split('_')[0]===value;
 return false;
}
function renderList(){
 const term=query.value.toLowerCase().trim(), exactRef=refMap.get(term.toUpperCase());
 let sum=0,num=0,count=0,html='',single;
 for(const f of filters)f.classList.toggle('chosen',!!f.value);
 groups.forEach((g,i)=>{
  if(exactRef!==undefined&&i!==exactRef)return;
  if(!filters.every(f=>accepts(f,g)))return;
  const text=[g.value,g.fp,g.maker,g.mpn,g.code,g.status,g.library,g.spec].join(' ').toLowerCase();
  const exact=g.refs.find(r=>r.toLowerCase()===term);
  const refs=exact?[exact]:text.includes(term)?g.refs:g.refs.filter(r=>r.toLowerCase().includes(term));
  if(!refs.length)return;
  count++;single=i;num+=refs.length;sum+=refs.length*Number(g.price);
  const n=refs.length, preview=refs.slice(0,3).map(chipButton).join('');
  const note=g.library?g.library+(g.status==='THT review'?' · THT':''):g.status.includes('Concept')?'概念占位':g.status.startsWith('DNP')?'工程复核':'板内特征';
  html+='<tr data-group="'+i+'" tabindex="0" title="'+esc(g.fp+' · '+g.spec)+'"><td><span class="name">'+esc(g.value)+'</span>'+
   '<div class="refs">'+preview+(n>3?'<button class="more" title="显示全部位号">+'+(n-3)+'</button>':'')+'</div></td>'+
   '<td class="qty">'+n+'</td><td><span class="code '+(g.code?'':'warn')+'">'+esc(g.code||(g.status.startsWith('DNP')?'DNP':'—'))+'</span>'+
   '<span class="library '+g.library+'">'+note+'</span></td><td class="unit">'+(g.price?dollars(g.price):'—')+'</td></tr>';
 });
 $('rows').innerHTML=html;$('empty').hidden=count!==0;
 $('count').textContent=count+' 组  /  '+num+' 位号';
 $('subtotal').textContent='匹配件小计  '+dollars(sum);
 const exact=term.toUpperCase();
 if(count===1 && num===1 && refMap.get(exact)===single)selectGroup(single,exact);
 else if(count===1)selectGroup(single);
 else selectGroup(-1);
}
function resetFilters(){
 query.value='';for(const f of filters)f.value='';renderList();
}
query.oninput=renderList;
$('reset').onclick=()=>{resetFilters();fit()};
function pick(e){
 const b=e.target.closest('[data-pick]'),row=e.target.closest('[data-group]');
 if(b)choose(b.dataset.pick);
 else if(row)selectGroup(Number(row.dataset.group));
 else if(e.target.closest('[data-entire]'))selectGroup(active);
}
$('rows').onclick=pick;$('chips').onclick=pick;
$('rows').onkeydown=e=>{if(e.key==='Enter'&&e.target.matches('tr'))pick(e)};
document.onkeydown=e=>{
 if(e.key==='Escape'){resetFilters();fit();query.blur();return}
 if(e.metaKey||e.ctrlKey||e.altKey||e.target.matches('input,select'))return;
 if(e.key==='/'){e.preventDefault();query.focus()}
 if(e.key.toLowerCase()==='f')fit();
};
const tip=$('tip');
pcb.addEventListener('wheel',e=>{
 e.preventDefault();tip.hidden=true;
 const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(pcb.getScreenCTM().inverse());
 zoom(Math.exp(-Math.sign(e.deltaY)*.18),p.x,p.y);
},{passive:false});
pcb.onpointerdown=e=>{
 if(e.button!==0||drag)return;
 tip.hidden=true;
 drag={id:e.pointerId,x:e.clientX,y:e.clientY,v:view.slice(),ref:e.target.closest('.chip')?.dataset.ref,scale:pcb.getScreenCTM().a};
 pcb.setPointerCapture(e.pointerId);
};
pcb.onpointermove=e=>{
 if(drag){
  if(drag.id!==e.pointerId)return;
  const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
  if(!drag.moved&&Math.hypot(dx,dy)<4)return;
  drag.moved=true;pcb.classList.add('dragging');
  view=[drag.v[0]-dx/drag.scale,drag.v[1]-dy/drag.scale,...drag.v.slice(2)];renderView();return;
 }
 const ref=e.target.closest('.chip')?.dataset.ref;
 tip.hidden=!ref;if(!ref)return;
 const g=groups[refMap.get(ref)],rect=pcb.getBoundingClientRect();
 tip.textContent=ref+'  ·  '+g.value+(g.code?'  ·  '+g.code:'');
 tip.style.left=Math.min(e.clientX-rect.x+13,rect.width-tip.offsetWidth-5)+'px';
 tip.style.top=Math.min(e.clientY-rect.y+14,rect.height-tip.offsetHeight-6)+'px';
};
pcb.onpointerleave=()=>tip.hidden=true;
pcb.onpointerup=e=>{
 if(!drag||e.pointerId!==drag.id)return;
 const {ref,moved}=drag;
 drag=null;pcb.classList.remove('dragging');
 if(!moved && ref)choose(ref,true);
 else if(!moved)selectGroup(-1);
};
pcb.onpointercancel=()=>{drag=null;pcb.classList.remove('dragging')};
pcb.ondblclick=fit;
changeSide(innerWidth<=820?'F':'FB');
renderList();
</script>
</body>
</html>
"""


def make_html(parts, gfx, report):
    svg, bounds = draw_board(parts, gfx)
    data = dict(groups=group_parts(parts), bounds=bounds,
                items={c["ref"]: {k: c[k] for k in ("x", "y", "layer", "angle", "rotation")} for c in parts},
                summary=dict(matched=report["matched_lcsc_count"], percent=report["matched_lcsc_percent"],
                             cost=report["common_bom_usd"], date=AS_OF))
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return HTML.replace("@@DATA@@", encoded).replace("@@SVG@@", svg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smt-only", action="store_true", help="limit CSVs to matched SMD candidates")
    args = parser.parse_args()
    raw = BOARD.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    parts, gfx = read_board(raw.decode("utf-8"))
    selected = [p for p in parts if p["attr"] == "smd" and p["part"].code] if args.smt_only else parts
    report, qty, prices = audit(parts, digest, len(selected))
    page = make_html(parts, gfx, report)
    analysis = costs(report, qty, prices)
    for folder in ("docs", "audit"):
        (ROOT / folder).mkdir(exist_ok=True)
    write_assembly(selected)
    (ROOT / "docs/ibom.html").write_text(page, encoding="utf-8")
    (ROOT / "docs/COST_ANALYSIS.md").write_text(analysis, encoding="utf-8")
    (ROOT / "audit/bom_summary.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{digest}  {BOARD.name}")
    print(f'{len(parts)} footprints, {report["total_pads"]} pads, {len(selected)} CSV entries '
          f'in {len(group_parts(selected))} groups. Review only.')
    print(f'{report["matched_lcsc_count"]} catalog matches, {len(qty)} SKUs. '
          f'USD {prices[1]:.4f} / CNY {money(prices[1]*FX)} per board.')


if __name__ == "__main__":
    main()
