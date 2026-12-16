#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""NOVA AX16 Rev 0.5 host diagnostics. POWER HOLD. No BAR or selector writes."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SYS = Path("/sys/bus")
NOTICE = "POWER HOLD. Concept addresses and provisional limits. No power-on authorization."


class Unavailable(Exception):
    """A measurement cannot be established."""


def read_map():
    lines = Path(__file__).with_name("register_map.yaml").read_text(encoding="utf-8").splitlines()
    return json.loads("\n".join(line for line in lines if not line.startswith("#")))


def command(*args):
    try:
        return subprocess.run(args, check=True, capture_output=True, text=True,
                              env={**os.environ, "LC_ALL": "C"}, timeout=5).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unavailable(f"{args[0]} unavailable or failed ({type(exc).__name__})") from exc


def parse_lspci(output):
    link = {}
    for tag in ("LnkCap", "LnkSta"):
        match = re.search(rf"^\s*{tag}:.*?Speed +([\d.]+) *GT/s.*?Width +x(\d+)", output, re.M)
        if not match:
            raise Unavailable(f"{tag} missing in lspci -vv")
        link[tag] = (float(match[1]), int(match[2]))
    return link


def link_state(args):
    if args.mock:
        return "mock", parse_lspci("LnkCap: Port #0, Speed 32GT/s, Width x16\n"
                                   "LnkSta: Speed 32GT/s (ok), Width x16 (ok)")
    if not args.bdf:
        raise Unavailable("specify --bdf DOMAIN:BUS:DEVICE.FUNCTION")
    root = SYS / "pci/devices" / args.bdf
    try:
        link = {}
        for tag, prefix in (("LnkCap", "max"), ("LnkSta", "current")):
            speed = (root / f"{prefix}_link_speed").read_text().split()
            width = (root / f"{prefix}_link_width").read_text()
            if len(speed) < 2 or speed[1] != "GT/s":
                raise ValueError("unrecognized link speed")
            link[tag] = (float(speed[0]), int(width))
        return "sysfs", link
    except (OSError, ValueError):
        return "lspci", parse_lspci(command("lspci", "-D", "-s", args.bdf, "-vv"))


def probe(args, bus, address):
    if args.mock:
        return True, "mock ACK"
    if bus is None or not args.probe_i2c:
        raise Unavailable("requires a dedicated bus and explicit --probe-i2c")
    # One receive-byte probe per reservation. Never scan the segment or force a driver.
    table = command("i2cdetect", "-y", "-r", str(bus), address, address)
    row = f"{int(address, 16) & 0xf0:02x}:"
    for line in table.splitlines():
        if line.startswith(row):
            cell = line[len(row):].strip().lower()
            if cell == "uu":
                raise Unavailable("UU (claimed by kernel driver, ACK untested)")
            if cell in ("--", address[2:]):
                return cell != "--", "ACK" if cell != "--" else "no ACK"
    raise Unavailable("unrecognized i2cdetect result")


def mock_eeprom(ref):
    data = bytearray(256)
    data[128] = 0x11  # QSFP28
    data[148:152] = b"NOVA"
    data[196:198] = ref.encode("ascii")
    data[191] = sum(data[128:191]) & 0xff
    data[223] = sum(data[192:223]) & 0xff
    return data


def check_eeprom(data):
    # SFF-8636 upper page 00h. Each code is the low byte of the preceding sum.
    if len(data) < 224:
        return False, f"truncated EEPROM ({len(data)} bytes)"
    base = sum(data[128:191]) & 0xff == data[191]
    ext = sum(data[192:223]) & 0xff == data[223]
    return (data[128] == 0x11 and base and ext,
            f"identifier=0x{data[128]:02x} CC_BASE={base} CC_EXT={ext}")


def module(args, device):
    if args.mock:
        data = mock_eeprom(device["ref"])
    else:
        if not args.selected or args.qsfp_bus is None:
            raise Unavailable("requires external exclusive selection, --selected and --qsfp-bus")
        client = f"{args.qsfp_bus}-{int(device['address'], 16):04x}"
        with (SYS / "i2c/devices" / client / "eeprom").open("rb") as stream:
            data = stream.read(224)
    return check_eeprom(data)


def sample(path, option):
    if path is None:
        raise Unavailable(f"map {option} to a verified hwmon input")
    return int(path.read_text().strip())


def rail(args, name, spec):
    mv = {"core": 848, "vddq": 1104}[name] if args.mock else sample(
        getattr(args, name + "_mv"), f"--{name}-mv")
    target, pct = spec["nominal_mv"], spec["tolerance_pct"]
    return abs(mv - target) * 100 <= target * pct, f"{mv} mV (target {target} mV +/-{pct}%)"


def temperature(args, limit):
    mc = 42500 if args.mock else sample(args.temp_mc, "--temp-mc")
    return mc <= limit, f"{mc / 1000:g} C (example max {limit / 1000:g} C)"


def run(args, config):
    checks = []

    def record(name, passed, detail):
        status = "INCOMPLETE" if passed is None else ("PASS" if passed else "FAIL")
        checks.append(dict(name=name, status=status, detail=detail))

    def measure(name, func, *params):
        try:
            record(name, *func(*params))
        except Unavailable as exc:
            record(name, None, str(exc))
        except (OSError, ValueError) as exc:
            record(name, None, f"input unavailable or invalid ({type(exc).__name__})")

    spec = config["pcie"]
    try:
        source, link = link_state(args)
        for tag, (speed, width) in link.items():
            if tag == "LnkCap":
                ok = speed >= spec["speed_gt_s"] and width >= spec["width"]
            else:
                ok = (speed, width) == (spec["speed_gt_s"], spec["width"])
            record(f"PCIe Gen5 x16 {tag}", ok, f"{source} {speed:g} GT/s x{width}")
    except (Unavailable, ValueError) as exc:
        record("PCIe Gen5 x16 LnkCap/LnkSta", None, str(exc))

    for segment, bus in (("SMB_SCL/SDA", args.smb_bus), ("QSFP_SCL/SDA", args.qsfp_bus)):
        for device in config["i2c"][segment]["devices"]:
            name = f"{segment} {device['ref']} {device['address']}"
            if "SEL1_N" in device:
                # A sysfs EEPROM read is the only live access to 0x50.
                if args.mock or not args.selected or args.selected == device["ref"]:
                    measure(name + " QSFP28 EEPROM", module, args, device)
            else:
                measure(name, probe, args, bus, device["address"])

    limits = config["screening"]
    for key, spec in limits["rails"].items():
        measure(spec["net"], rail, args, key, spec)
    measure("Temperature", temperature, args, limits["max_temp_mc"])
    statuses = {check["status"] for check in checks}
    result = next(s for s in ("FAIL", "INCOMPLETE", "PASS") if s in statuses)
    return dict(revision=config["revision"], mode="mock" if args.mock else "linux",
                concept_placeholder=config["concept_placeholder"], notice=NOTICE,
                qsfp_scope="J2 and J3 separately" if args.mock else args.selected,
                status=result, checks=checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="offline fixtures, no device access")
    parser.add_argument("--json", action="store_true", help="one JSON report on stdout")
    parser.add_argument("--bdf", type=str.lower, help="PCI address, e.g. 0000:03:00.0")
    parser.add_argument("--smb-bus", type=int, help="dedicated SMBus adapter number")
    parser.add_argument("--qsfp-bus", type=int, help="dedicated QSFP adapter number")
    parser.add_argument("--probe-i2c", action="store_true",
                        help="allow targeted receive-byte probes, which can affect devices")
    parser.add_argument("--selected", choices=("J2", "J3"),
                        help="assert EXTERNAL exclusive selection of this module on page 00h")
    for key in ("core-mv", "vddq-mv", "temp-mc"):
        parser.add_argument("--" + key, type=Path, metavar="FILE", help="verified hwmon input")
    args = parser.parse_args()
    if args.bdf is not None and not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]", args.bdf):
        parser.error("use a full PCI address such as 0000:03:00.0")
    buses = [b for b in (args.smb_bus, args.qsfp_bus) if b is not None]
    if any(b < 0 for b in buses) or len(set(buses)) != len(buses):
        parser.error("SMB and QSFP require distinct, nonnegative bus numbers")
    if args.core_mv and args.vddq_mv and args.core_mv.resolve() == args.vddq_mv.resolve():
        parser.error("supply distinct rail measurement channels")
    report = run(args, read_map())
    if args.json:
        print(json.dumps(report, allow_nan=False, indent=2))
    else:
        print(f"NOVA AX16 Rev {report['revision']} [{report['mode']}]  {NOTICE}")
        for check in report["checks"]:
            print(f"{check['status']:10} {check['name']:34} {check['detail']}")
        print("Overall", report["status"])
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
