#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Extract frozen Rev 0.5 differential via launches and emit a local openEMS template.

Only Python 3.9+ is needed for extraction. Run the generated script with --check
before installing the optional solver bindings. This is a local transition model,
not a full channel, CAM extraction or a sign-off simulation.
"""
import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PCB = ROOT / "hardware/pcie_accel_20l_rev05.kicad_pcb"
DRILLS = ROOT / "releases/rev05/manufacturing/BACKDRILL_TABLE.csv"
# The patterns below intentionally follow the frozen KiCad writer and U1 orientation.
BOARD_SHA = "90b9ac7ad349201c67c77f478d86bf69ef9c7d37b8a5b1f6ec9ff36e76cb0536"
SERIAL = re.compile(r"(PCIE_(?:[RT]X\d{2}(?:_AC)?|REFCLK_100M)|QSFP[12]_[RT]X[1-4])_([PN])")


def stackup(header, zones):
    stack = []
    z = 0.0
    for block in header.split("(stackup", 1)[1].split('(layer "')[1:]:
        name = block.split('"')[0]
        thickness = re.search(r"\(thickness ([.\d]+)\)", block)
        if not thickness:  # silk and paste
            continue
        t = float(thickness[1])
        layer = dict(name=name, thickness_mm=t, z0_mm=z, z1_mm=round(z + t, 7),
                     center_mm=round(z + t / 2, 7))
        if name.startswith("dielectric"):
            layer.update(material=re.search(r'\(material "([^"]+)"\)', block)[1],
                         epsilon_r=float(re.search(r"\(epsilon_r ([.\d]+)\)", block)[1]),
                         loss_tangent=float(re.search(r"\(loss_tangent ([.\d]+)\)", block)[1]))
        stack.append(layer)
        z = layer["z1_mm"]
    cu = {l["name"]: l for l in stack if l["name"].endswith(".Cu")}
    for zone in zones:
        match = re.search(r'\(net_name "([^"]+)"\) \(layer "(In\d+.Cu)"\).*?'
                          r'\(connect_pads yes \(clearance ([.\d]+)\)', zone.split("\n", 1)[0])
        if match:
            net, layer, clearance = match.groups()
            plane = cu[layer]
            plane.setdefault("plane_nets", []).append(net)
            if plane.setdefault("clearance_mm", float(clearance)) != float(clearance):
                raise ValueError(f"mixed clearances in {layer}")
    total = float(re.search(r"\(general \(thickness ([.\d]+)\)", header)[1])
    planes = [l for l in cu.values() if "plane_nets" in l]
    if (z != total or len(cu) != 20 or len(planes) != 10 or
            sum("epsilon_r" in l for l in stack) != 19):
        raise ValueError("unexpected stackup or plane count")
    return stack, cu, total


def contacts(front):
    """Index trace endpoints and the unrotated, top-side U1 via-in-pad balls."""
    layers = defaultdict(set)
    for start, end, layer, net in re.findall(
            r'\(segment \(start ([^)]*)\) \(end ([^)]*)\) \(width [.\d]+\) '
            r'\(layer "([^"]+)"\) \(net (\d+)\)', front):
        for xy in (start, end):
            x, y = map(float, xy.split())
            layers[net, x, y].add(layer)
    u1 = front.split('(property "Reference" "U1"', 1)
    origin = u1[0].rsplit("(footprint ", 1)[1]
    cx, cy = map(float, re.search(r'\(layer "F.Cu"\) \(at ([.\d]+) ([.\d]+)\)', origin).groups())
    balls = {}
    for pin, dx, dy, net in re.findall(
            r'\(pad "(\w+)" smd circle \(at ([-.\d]+) ([-.\d]+)\).*?\(net (\d+) ',
            u1[1].split("\n\t(footprint ", 1)[0]):
        key = net, round(cx + float(dx), 6), round(cy + float(dy), 6)
        balls[key] = pin
        layers[key].add("F.Cu")
    return layers, balls


def drill_table():
    cuts = {}
    with DRILLS.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            key = row.pop("net"), float(row.pop("X_mm")), float(row.pop("Y_down_mm"))
            if key in cuts:
                raise ValueError(f"duplicate cut {key}")
            cuts[key] = {k: float(v) if k.endswith("_mm") else v for k, v in row.items()}
    if len(cuts) != 102:
        raise ValueError("expected all 102 Rev 0.5 cuts")
    return cuts


def validate_cut(via, cu, thickness):
    z = {name: layer["center_mm"] for name, layer in cu.items()}
    first, last = via["contacts"]
    stub = round(z["B.Cu"] - z["F.Cu"] - (z[last] - z[first]), 7)
    via["initial_stub_mm"] = stub
    cut = via["backdrill"]
    if bool(cut) != (stub >= 0.3):
        raise ValueError(f"unexpected cut assignment for {via['net']}")
    if cut:
        top = first != "F.Cu"
        retain = first if top else last
        residual = cut["target_residual_mm"]
        stop = round(z[retain] + (-residual if top else residual), 7)
        depth = round(stop if top else thickness - stop, 7)
        if (cut["entry_side"] != ("F" if top else "B") or cut["retain_layer"] != retain
                or cut["hole_mm"] != via["hole_mm"] or cut["tool_mm"] != 0.4
                or cut["initial_stub_mm"] != stub or cut["depth_from_mask_mm"] != depth
                or residual != 0.1):
            raise ValueError(f"drill/stack mismatch for {via['net']} at {via['xy_mm']}")
        cut["stop_z_mm"] = stop


def extract():
    raw = PCB.read_bytes()
    if sha256(raw).hexdigest() != BOARD_SHA:
        raise ValueError("expected the frozen Rev 0.5 PCB")
    front, *zones = raw.decode("utf-8").split("\n\t(zone ")
    header = front.split("(footprint ", 1)[0]
    nets = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', header))
    stack, cu, thickness = stackup(header, zones)
    layers, balls = contacts(front)
    cuts = drill_table()
    cases = {}
    for x, y, pad, hole, net in re.findall(
            r'\(via \(at ([.\d]+) ([.\d]+)\) \(size ([.\d]+)\) \(drill ([.\d]+)\) '
            r'\(layers "F.Cu" "B.Cu"\) \(net (\d+)\)', front):
        name = nets[net]
        match = SERIAL.fullmatch(name)
        if not match:
            continue
        pair, polarity = match.groups()
        x, y, pad = float(x), float(y), float(pad)
        key = net, x, y
        pin = balls.get(key)
        ends = sorted(layers[key], key=lambda k: cu[k]["center_mm"])
        if len(ends) != 2:
            raise ValueError(f"unresolved contacts for {name} at {x}, {y}")
        # Nominal clearance circles, before pour tessellation and void merging.
        diameters = {k: round(pad + 2 * l["clearance_mm"], 7)
                     for k, l in cu.items() if "clearance_mm" in l}
        via = dict(net=name, xy_mm=[x, y], u1_pin=pin, contacts=ends, pad_mm=pad,
                   hole_mm=float(hole), antipad_diameter_mm=diameters,
                   backdrill=cuts.pop((name, x, y), None))
        validate_cut(via, cu, thickness)
        case_id = pair + ("-U1" if pin else "-remote")
        case = cases.setdefault(case_id, dict(pair=pair,
                                differential_ohm=85 if pair.startswith("PCIE") else 100))
        if polarity in case:
            raise ValueError(f"duplicate {name} in {case_id}")
        case[polarity] = via
    if cuts or len(cases) != 80:
        raise ValueError(f"unmatched cuts or missing differential pairs: {len(cuts)}, {len(cases)}")
    for key, case in cases.items():
        p, n = case["P"], case["N"]
        if p["contacts"] != n["contacts"] or sum(a != b for a, b in zip(p["xy_mm"], n["xy_mm"])) != 1:
            raise ValueError(f"expected an axis-aligned matched launch for {key}")
        case["pitch_mm"] = round(math.dist(p["xy_mm"], n["xy_mm"]), 7)
    return dict(revision="0.5", pcb=PCB.name, pcb_sha256=BOARD_SHA,
                backdrill_source=DRILLS.name, backdrill_sha256=sha256(DRILLS.read_bytes()).hexdigest(),
                coordinates="mm from CAD origin, +X right, +Y down, +Z from F.Mask into board",
                thickness_mm=thickness, stackup=stack, cases=dict(sorted(cases.items())),
                assumptions=["Antipad diameter = via pad + twice zone clearance, not a measured void.",
                             "Local planes continuous, In9 split omitted. No traces, packages or neighbours.",
                             "PEC with 20 um wall, laminate bore fill and air in full-diameter drill cuts.",
                             "Mask Dk 3.5 and loss reference 13 GHz per IMPEDANCE_COUPON_TABLE.md.",
                             "Differential pad-edge ports. Check mesh, return path and de-embedding."])


TEMPLATE = r'''#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rev 0.5 isolated differential transition, generated from via_geometry.json.

--check needs only Python. Default constructs a CSX preview. --run invokes FDTD.
Inspect geometry, boundaries, mesh convergence and differential ports before use.
This template makes no channel, crosstalk or sign-off prediction.
"""
import argparse
import json
from math import pi
from pathlib import Path


def ports(case, cu):
    """Two P-to-N ports, one on each routed contact layer, from land edge to edge."""
    p, n = case["P"], case["N"]
    a, b = p["xy_mm"].copy(), n["xy_mm"].copy()
    axis = 0 if a[0] != b[0] else 1
    direction = 1 if a[axis] < b[axis] else -1
    a[axis] += direction * p["pad_mm"] / 2
    b[axis] -= direction * n["pad_mm"] / 2
    if direction * (b[axis] - a[axis]) <= 0:
        raise ValueError("nonpositive port span")
    for layer in p["contacts"]:
        z = cu[layer]["center_mm"]
        yield [*a, z], [*b, z], "xy"[axis]


def build(data, case, cu):
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    csx = ContinuousStructure()
    fdtd = openEMS(NrTS=50000, EndCriteria=1e-5)
    fdtd.SetCSX(csx)
    fdtd.SetGaussExcite(0, 20e9)
    fdtd.SetBoundaryCond(["PML_8"] * 6)
    grid = csx.GetGrid()
    grid.SetDeltaUnit(1e-3)
    vias = [case["P"], case["N"]]
    xs, ys = zip(*(v["xy_mm"] for v in vias))
    x0, x1, y0, y1 = min(xs)-2, max(xs)+2, min(ys)-2, max(ys)+2
    height = data["thickness_mm"]
    lines = [[x0-2, x0, x1, x1+2], [y0-2, y0, y1, y1+2], [-2, height+2]]
    metal = csx.AddMetal("PEC")
    air = csx.AddMaterial("drill_air", epsilon=1)
    mask = csx.AddMaterial("solder_mask", epsilon=3.5)
    # All 19 extracted gaps share one laminate. Approximate tan(delta) at 13 GHz.
    (dk, df), = {(l["epsilon_r"], l["loss_tangent"]) for l in data["stackup"] if "epsilon_r" in l}
    resin = csx.AddMaterial("laminate", epsilon=dk, kappa=2*pi*13e9*8.8541878128e-12*dk*df)
    for layer in data["stackup"]:
        z0, z1 = layer["z0_mm"], layer["z1_mm"]
        lines[2].extend([z0, z1])
        medium = mask if layer["name"].endswith(".Mask") else resin
        medium.AddBox([x0, y0, z0], [x1, y1, z1], priority=1)
        if "plane_nets" in layer:
            metal.AddBox([x0, y0, z0], [x1, y1, z1], priority=5)

    for via in vias:
        x, y = via["xy_mm"]
        bore, land = via["hole_mm"] / 2, via["pad_mm"] / 2
        wall = bore + 0.020
        radii = {0, bore, wall, land}
        for name, layer in cu.items():
            a, b = [x, y, layer["z0_mm"]], [x, y, layer["z1_mm"]]
            if "plane_nets" in layer:
                clearance = via["antipad_diameter_mm"][name] / 2
                radii.add(clearance)
                resin.AddCylinder(a, b, radius=clearance, priority=10)
            metal.AddCylinder(a, b, radius=land, priority=15)
        a, b = [x, y, cu["F.Cu"]["z0_mm"]], [x, y, cu["B.Cu"]["z1_mm"]]
        metal.AddCylinder(a, b, radius=wall, priority=20)
        resin.AddCylinder(a, b, radius=bore, priority=25)
        cut = via["backdrill"]
        if cut:
            z0 = 0 if cut["entry_side"] == "F" else height
            stop, tool = cut["stop_z_mm"], cut["tool_mm"] / 2
            lines[2].append(stop)
            radii.add(tool)
            air.AddCylinder([x, y, z0], [x, y, stop], radius=tool, priority=30)
        for axis, center in enumerate((x, y)):
            for radius in radii:
                lines[axis].extend([center-radius, center+radius])
            # Resolve the 20 um wall and circular edges locally.
            lines[axis].extend(center+i*0.01 for i in range(-25, 26))
    for number, (start, stop, axis) in enumerate(ports(case, cu), 1):
        lines[2].append(start[2])
        fdtd.AddLumpedPort(number, case["differential_ohm"], start, stop, axis,
                           excite=1 if number == 1 else 0, priority=40)
    for axis, values in zip("xyz", lines):
        grid.AddLine(axis, sorted({round(v, 7) for v in values}))
    grid.SmoothMeshLines("all", 0.1, 1.4)
    return csx, fdtd


def main():
    data = json.loads(Path(__file__).with_name("via_geometry.json").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=data["cases"], default="QSFP2_RX1-remote")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify all port definitions without openEMS")
    mode.add_argument("--run", action="store_true", help="also run the optional solver")
    args = parser.parse_args()
    cu = {l["name"]: l for l in data["stackup"] if l["name"].endswith(".Cu")}
    if args.check:
        for case in data["cases"].values():
            if len(list(ports(case, cu))) != 2:
                raise ValueError("missing port")
        print(f"Checked {len(data['cases'])} differential launches. No field solve.")
        return
    csx, fdtd = build(data, data["cases"][args.case], cu)
    out = Path.cwd() / args.case
    out.mkdir()  # preserve previous solver results
    csx.Write2XML(str(out / "preview.xml"))
    if args.run:
        fdtd.Run(str(out))


if __name__ == "__main__":
    main()
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "build/openems")
    out = parser.parse_args().out_dir
    data = extract()
    compile(TEMPLATE, "openems_via.py", "exec")
    out.mkdir(parents=True, exist_ok=True)
    (out / "via_geometry.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n",
                                          encoding="utf-8")
    (out / "openems_via.py").write_text(TEMPLATE, encoding="utf-8")
    print(f"Rev 0.5: {len(data['cases'])} differential launches, 102 cuts, "
          "20 copper layers. Wrote via_geometry.json and openems_via.py.")


if __name__ == "__main__":
    main()
