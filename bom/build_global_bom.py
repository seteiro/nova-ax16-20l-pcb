#!/usr/bin/env python3
"""Build an offline, placement-complete sourcing review for NOVA AX16.

Python 3.9+ standard library. From the project root run
    python3 bom/build_global_bom.py
    python3 bom/build_global_bom.py --pcb hardware/rev06/pcie_accel_20l_rev06.kicad_pcb

The frozen Rev 0.6 digest enables JLCPCB BOM/CPL, U1 pinout checks and offline iBOM.
Use --viewer for copper overlays (KiCad 10) and the embedded GLB, --package for ZIP,
--check for read-only verification.
For other boards only the global CSV and summary are regenerated.
Filter by Status and perform engineering review BEFORE distributor import. Map
MPN, Manufacturer, Quantity and Designator explicitly in the destination tool.
No row, substitute, price or distributor listing is an assembly authorization.
"""
import argparse
import base64
import csv
import gzip
import hashlib
import io
import json
import math
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import quote

# Reuse the existing KiCad tokenizer without invoking its A0-specific lookup or writers.
sys.dont_write_bytecode = True
if __package__:
    from .extract_bom_cpl import CPL_HEADER, HTML, at, child, children, draw_board, forms, xy
else:
    from extract_bom_cpl import CPL_HEADER, HTML, at, child, children, draw_board, forms, xy


ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "hardware/rev06/pcie_accel_20l_rev06.kicad_pcb"
RELEASE = ROOT / "releases/rev06"
FAB = RELEASE / "manufacturing"
CSV = ROOT / "bom/bom_global_mpn.csv"
SUMMARY = ROOT / "audit/global_bom_summary.json"
HEADER = ("Designator Quantity Value Footprint Package Category Manufacturer MPN "
          "DigiKey_PN Mouser_PN LCSC_PN Alternate_Manufacturer Alternate_MPN Status Notes").split()
FX = Decimal("7.20")  # Fixed budget rate consistent with docs/COST_ANALYSIS.md
CATALOG_REVIEW = "2026-12-16"


@dataclass(frozen=True)
class Part:
    package: str
    category: str
    manufacturer: str = ""
    mpn: str = ""
    digikey: str = ""
    mouser: str = ""
    lcsc: str = ""
    alt_maker: str = ""
    alt_mpn: str = ""
    notes: str = ""
    status: str = "CANDIDATE_REVIEW"


# Distributor fields identify the primary MPN only. Alternatives are engineering
# candidates from another maker. Distinct reel/packing suffixes stay separate.
PARTS = {
    "PCA9540BDP,118": Part(
        "TSSOP-8", "I2C multiplexer", "NXP Semiconductors", "PCA9540BDP,118",
        "568-1845-1-ND", "771-PCA9540BDP-T", "C2652901",
        "Texas Instruments", "TCA9543APWR",
        "U17 at 0x70. Single-channel selection. Alternate is a multi-select switch. "
        "Requires new footprint, addressing, firmware and hardware exclusion review."),
    "TPS3808G01DBVR": Part(
        "SOT-23-6 DBV", "Voltage supervisor", "Texas Instruments", "TPS3808G01DBVR",
        "296-17188-1-ND", "595-TPS3808G01DBVR", "C19653",
        "Analog Devices", "MAX16052AUT+T",
        "U18/U19. Verify 0.405 V threshold, CT, MR and open-drain timing. "
        "Alternate is a redesign study. Recalculate dividers, polarity and sequencing."),
    "SN74LVC1G08DBVR": Part(
        "SOT-23-5 DBV", "2-input AND", "Texas Instruments", "SN74LVC1G08DBVR",
        "296-11601-1-ND", "595-SN74LVC1G08DBVR", "C7666",
        "Diodes Incorporated", "74LVC1G08W5-7",
        "U20-U22 on main 3V3. Check thresholds, indicator load, Ioff and reset glitches."),
    "TPD1E05U06DYAR": Part(
        "SOD-523 DYA", "TVS ESD", "Texas Instruments", "TPD1E05U06DYAR",
        "296-TPD1E05U06DYARCT-ND", "595-TPD1E05U06DYAR", "C3702980",
        "Nexperia", "PESD5V0U1UB,115",
        "D5-D17. Pad 1 signal, pad 2 GND. Check polarity, capacitance, clamping and return path."),
    "470p_0402": Part(
        "0402", "MLCC", "Murata", "GRM1555C1H471JA01D",
        "490-1297-1-ND", "81-GRM1555C1H471JA01", "C76971",
        "Samsung Electro-Mechanics", "CL05C471JB5NNNC",
        "470 pF 50 V C0G 5%. C499/C500. Verify CT delay across tolerance and leakage."),
    "255K_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-07255KL",
        "YAG3074CT-ND", "603-RC0402FR-07255KL", "C327361",
        "UNI-ROYAL", "0402WGF2553TCE",
        "1% 1/16 W. R29. Check 12 V sense divider error and input leakage."),
    "16K2_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-0716K2L",
        "311-16.2KLRCT-ND", "603-RC0402FR-0716K2L", "C138050",
        "UNI-ROYAL", "0402WGF1622TCE",
        "1% 1/16 W. R31. Check VDDQ threshold with R32 over tolerance."),
    "47K_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-0747KL",
        "311-47.0KLRCT-ND", "603-RC0402FR-0747KL", "C93943",
        "UNI-ROYAL", "0402WGF4702TCE",
        "1% 1/16 W. R36. Verify local PERST pull-down under leakage."),
    "100n_0402": Part(
        "0402", "MLCC", "Samsung Electro-Mechanics", "CL05B104KO5NNNC",
        "1276-1001-1-ND", "187-CL05B104KO5NNNC", "C1525",
        "Murata", "GRM155R71C104KA88D",
        "16 V X7R. Check bootstrap and bypass bias."),
    "10n_0201": Part(
        "0201", "MLCC", "Murata", "GRM033R61C103MA12D",
        "490-GRM033R61C103MA12DCT-ND", "81-GRM033R61C103MA2D", "C2183908",
        "TDK", "C0603X5R1C103K030BA",
        "16 V X5R. Review PDN impedance."),
    "47n_0201": Part(
        "0201", "MLCC", "Murata", "GRM033R61C473ME84D",
        "490-9990-1-ND", "81-GRM33R61C473ME84D", "C426042",
        "Taiyo Yuden", "MLASE063SB5473KFNA01",
        "16 V X5R. Review tolerance."),
    "100n_0201": Part(
        "0201", "MLCC", "Samsung Electro-Mechanics", "CL03A104KQ3NNNC",
        "1276-1013-1-ND", "187-CL03A104KQ3NNNC", "C160831",
        "Murata", "GRM033R60J104KE19D",
        "6.3 V X5R. Check effective capacitance."),
    "10p_0402": Part(
        "0402", "MLCC", "Samsung Electro-Mechanics", "CL05C100JB5NNNC",
        "1276-1139-1-ND", "187-CL05C100JB5NNNC", "C32949",
        "Murata", "GRM1555C1H100JA01D",
        "50 V C0G. Match crystal load including stray capacitance."),
    "220n_0402": Part(
        "0402", "MLCC", "Samsung Electro-Mechanics", "CL05A224KP5NNNC",
        "1276-1049-1-ND", "187-CL05A224KP5NNNC", "C160829",
        "Murata", "GRM155R61A224KE19D",
        "10 V X5R. Core only. Recheck temperature range versus A0 X7R."),
    "1u_0402": Part(
        "0402", "MLCC", "Samsung Electro-Mechanics", "CL05A105KA5NQNC",
        "1276-1445-1-ND", "187-CL05A105KA5NQNC", "C52923",
        "Murata", "GRM155R61E105KA12D",
        "25 V X5R. Check DC bias."),
    "2.2u_0402": Part(
        "0402", "MLCC", "Samsung Electro-Mechanics", "CL05A225MQ5NNNC",
        "1276-1469-1-ND", "187-CL05A225MQ5NNNC", "C107371",
        "TDK", "C1005X5R1A225M050BC",
        "6.3 V X5R. Alternate 10 V. Check thickness."),
    "4.7u_0402": Part(
        "0402", "MLCC", "Samsung Electro-Mechanics", "CL05A475MP5NRNC",
        "1276-1482-1-ND", "187-CL05A475MP5NRNC", "C23733",
        "Murata", "GRM155R60J475ME87D",
        "10 V X5R. Alternate 6.3 V for 0.85 V core only."),
    "470n_0306": Part(
        "0306 reverse", "Low ESL MLCC", "Taiyo Yuden", "MSRLE165SB7474MTNA01",
        "587-MSRLE165SB7474MTNA01CT-ND", "963-MSRLE165SB7474MT", "C5784745",
        "TDK", "C0816X5R0J474M050AC",
        "16 V X7R. Alternate 6.3 V X5R for core only. Verify wide terminals and ESL."),
    "1u_0306": Part(
        "0306 reverse", "Low ESL MLCC", "Taiyo Yuden", "MSRLJ165SB5105MTNA01",
        "587-MSRLJ165SB5105MTNA01TR-ND", "963-MSRLJ165SB5105MT", "C6600619",
        "Samsung Electro-Mechanics", "CL01Y105MR5NLNC",
        "6.3 V X5R. Alternate 4 V X7S on core only. Check wide terminals and ESL. DigiKey reel price only."),
    "100n_0603": Part(
        "0603", "MLCC", "Samsung Electro-Mechanics", "CL10B104KB8NNNC",
        "1276-1000-1-ND", "187-CL10B104KB8NNNC", "C1591",
        "Murata", "GRM188R71H104KA93D",
        "50 V X7R. C411/412 nominal equals TI VCAP minimum. Verify worst-case capacitance or resize."),
    "10u_0603": Part(
        "0603", "MLCC", "Samsung Electro-Mechanics", "CL10A106KP8NNNC",
        "1276-1192-1-ND", "187-CL10A106KP8NNNC", "C19702",
        "Murata", "GRM188R61A106KE69D",
        "10 V X5R. Verify module inrush."),
    "22u_0603": Part(
        "0603", "MLCC", "Murata", "GRM188R61C226ME01D",
        "490-GRM188R61C226ME01DCT-ND", "81-GRM188R61C226ME1D", "C5116073",
        "Taiyo Yuden", "EDK107BBJ226MA-T",
        "16 V X5R. Hold 12 V sites pending surge and DC bias review."),
    "1u_0805": Part(
        "0805", "MLCC", "Samsung Electro-Mechanics", "CL21B105KBFNNNE",
        "1276-1029-1-ND", "187-CL21B105KBFNNNE", "C28323",
        "Murata", "GRM21BR71H105KA12L",
        "50 V X7R. Check effective C at 12 V."),
    "10u_0805": Part(
        "0805", "MLCC", "Samsung Electro-Mechanics", "CL21A106KAYNNNE",
        "1276-2891-1-ND", "187-CL21A106KAYNNNE", "C15850",
        "Murata", "GRM21BR61E106KA73L",
        "25 V X5R. Core decoupling."),
    "22u_0805": Part(
        "0805", "MLCC", "Murata", "GRM21BR61E226ME44L",
        "490-10749-1-ND", "81-GRM21BR61E226ME4L", "C86816",
        "Samsung Electro-Mechanics", "CL21A226MAQNNNE",
        "25 V X5R. Check effective C at 12 V and H4 clearance."),
    "47u_0805": Part(
        "0805", "MLCC", "Samsung Electro-Mechanics", "CL21A476MQYNNNE",
        "1276-1852-1-ND", "187-CL21A476MQYNNNE", "C16780",
        "Murata", "GRM21BR60J476ME15L",
        "6.3 V X5R. Core decoupling."),
    "220u_polyB": Part(
        "EIA-3528 B", "Polymer tantalum", "Panasonic Industry", "2R5TPE220MUB",
        "10-2R5TPE220MUBTR-ND", "667-2R5TPE220MUB", "C2972126",
        "KEMET", "T520B227M2R5ATE035",
        "2.5 V 30 mOhm. Alternate 35 mOhm. Positive pad 1. Verify PDN, surge and back height. DigiKey reel only."),
    "0R_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402JR-070RL",
        "311-0.0JRCT-ND", "603-RC0402JR-070RL", "C60485",
        "UNI-ROYAL", "0402WGF0000TCE",
        "Sense links. Verify current and Kelvin pickup."),
    "680_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-07680RL",
        "311-680LRCT-ND", "603-RC0402FR-07680RL", "C137948",
        "UNI-ROYAL", "0402WGF6800TCE",
        "1% 1/16 W. R10 indicator now driven by PWR_READY. Check gate loading."),
    "1K_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-071KL",
        "311-1.00KLRCT-ND", "603-RC0402FR-071KL", "C106235",
        "UNI-ROYAL", "0402WGF1001TCE",
        "1% 1/16 W. DDR alert pull-up."),
    "2K2_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-072K2L",
        "311-2.20KLRCT-ND", "603-RC0402FR-072K2L", "C114762",
        "UNI-ROYAL", "0402WGF2201TCE",
        "1% 1/16 W. Check rise time and sink current."),
    "10K_0402": Part(
        "0402", "Resistor", "Yageo", "RC0402FR-0710KL",
        "311-10.0KLRCT-ND", "603-RC0402FR-0710KL", "C60490",
        "UNI-ROYAL", "0402WGF1002TCE",
        "1% 1/16 W. Verify pull-up domains."),
    "GREEN_0603": Part(
        "0603", "LED", "Lite-On", "LTST-C190KGKT",
        "160-1435-1-ND", "859-LTST-C190KGKT", "C125094",
        "Everlight", "19-217/GHC-YR1S2/3T",
        "Green. Check colour bin, low-current output and anode at pad 1."),
    "BLUE_0603": Part(
        "0603", "LED", "Lite-On", "LTST-C190TBKT",
        "160-1646-1-ND", "859-LTST-C190TBKT", "C125096",
        "Everlight", "19-217/BHC-ZL1M2RY/3T",
        "Blue. Verify forward voltage and anode at pad 1."),
    "AMBER_0603": Part(
        "0603", "LED", "Broadcom", "HSMA-C191",
        "516-2487-1-ND", "630-HSMA-C191", "C6631511",
        "Lite-On", "LTST-C190KYKT",
        "Amber. Check PWR_READY gate current and anode at pad 1."),
    "WHITE_0603": Part(
        "0603", "LED", "Lite-On", "LTW-C191TS5",
        "160-1724-1-ND", "859-LTW-C191TS5", "C125123",
        "KENTO", "KT-0603W",
        "White. Verify forward voltage and anode at pad 1."),
    "XTAL_25MHz_3225": Part(
        "3225 4-pad", "Crystal", "Abracon", "ABM8AIG-25.000MHZ-8-T",
        "535-ABM8AIG-25.000MHZ-8-TCT-ND", "815-ABM8AIG25-8T", "C5565088",
        "YXC", "XL2EL89CKI-111YLC-25M",
        "25 MHz 8 pF. Compare tolerance, stability, ESR and startup with final PLL."),
    "CSD17577Q3A": Part(
        "VSON-8 3.3x3.3", "N-channel MOSFET", "Texas Instruments", "CSD17577Q3A",
        "296-39995-1-ND", "595-CSD17577Q3A", "C201632",
        "Alpha & Omega Semiconductor", "AON7534",
        "30 V. Alternate requires land, SOA, Qg, Rds(on) and thermal review."),
    "LM74700QDBVRQ1": Part(
        "SOT-23-6 DBV", "Ideal diode controller", "Texas Instruments", "LM74700QDBVRQ1",
        "296-LM74700QDBVRQ1CT-ND", "595-LM74700QDBVRQ1", "C2941042",
        "Diodes Incorporated", "AP74700QW6-7",
        "Check VCAP, EN, reverse delay, pinout and FET drive. No current sharing guarantee."),
    "JTAG_2x5_1P27": Part(
        "THT 2x5 1.27 mm", "Header", "Samtec", "FTSH-105-01-L-D-K",
        "SAM8798-ND", "200-FTSH10501LDK", "C19191796",
        "HCTL", "PZ127-2-05-Z",
        "Check key, contact diagonal, finished 0.56 mm holes, pin 1 and tails."),
    "PCIe_AUX_8P_4P2": Part(
        "THT 2x4 4.2 mm", "Power connector", "Molex", "0455860005",
        "0455860005-ND", "538-45586-0005", "C17693884",
        "HCTL", "HC-5557-2*4AW",
        "Right angle. Molex alias 45586-0005 / 455860005. Check PCB pegs, keying, sense and current. HCTL is a pitch reference only.", "DNP_REDESIGN"),
    "QSPI_NOR_256M_SO8": Part(
        "SO8 custom", "QSPI NOR", "Macronix", "MX25L25673GM2I-08G",
        "1092-1239-ND", "95-25L25673GM2I0TB", "C2938771",
        "BOYAMICRO", "BY25FQ256ESSIG",
        "256 Mbit. SOP-8 200 mil exceeds drawn body. Verify span, QE and address mode. "
        "Mouser lists MX25L25673GM2I-08G-TB tube with the base MPN as an alias.", "DNP_REDESIGN"),
    "QSFP28_38_Cage": Part(
        "38 SMT + 10 shield", "QSFP28 cage", "Amphenol", "U95T1111001",
        "664-U95T1111001-ND", "523-U95-T111-1001", "C5309834",
        "CND-tek", "QSFP28 49003-00N011",
        "Cage only. Requires separate 38P host per port (Pulse QSF28-C100S-3L or CND-tek C50159077). See JSON. Redesign holes, lands and panel.", "DNP_REDESIGN"),
    "220nH_60A_8x8": Part(
        "8x8 custom", "Power inductor", "Vishay Dale", "IHLP6767GZERR22M01",
        "541-1245-1-ND", "70-IHLP6767GZERR22M0", "C499575",
        "Würth Elektronik", "7443082022",
        "DNP. 220 nH redesign references only. 80 A 17.15 mm square exceeds 11 mm phase pitch. "
        "60 A alternate 10.2x8.1 mm also needs new lands. Check saturation, ripple and temperature.",
        "DNP_REDESIGN"),
}
PARTS["100n_0402_PCIE_AC"] = replace(
    PARTS["100n_0402"], notes="16 V X7R. Recheck PCIe AC coupling limits, ESL and launch geometry.")

# Frozen unit-price ladders (USD) for a ONE-board comparison. First break is
# the purchasing floor in this model. Values above the captured range are
# deliberately not extrapolated to volume. The crystal uses Mouser pricing.
# MPN -> (DigiKey product path, LCSC tiers, DigiKey tiers or Mouser for Y1)
SOURCES = {
    # Eight additional MPNs reviewed for Rev 0.6. Older tiers are retained
    # at their original snapshot for comparability with the Rev 0.5 basket.
    "PCA9540BDP,118": ("nxp-usa-inc/PCA9540BDP-118/789977",
        "1:1.6374 10:1.6077", "1:2.58000 10:1.91800"),
    "TPS3808G01DBVR": ("texas-instruments/TPS3808G01DBVR/666712",
        "1:1.7761 10:1.5146", "1:1.96000 10:1.43700"),
    "SN74LVC1G08DBVR": ("texas-instruments/SN74LVC1G08DBVR/1243366",
        "10:0.0491 100:0.0389", "1:0.12000"),
    "TPD1E05U06DYAR": ("texas-instruments/TPD1E05U06DYAR/16341513",
        "5:0.2294 50:0.1816", "1:0.58000 10:0.36000 50:0.26140"),
    "GRM1555C1H471JA01D": ("murata-electronics/GRM1555C1H471JA01D/587210",
        "50:0.0097 500:0.0077", "1:0.10000 10:0.02500"),
    "RC0402FR-07255KL": ("yageo/RC0402FR-07255KL/5280934",
        "100:0.0017 1000:0.0016", "1:0.10000 10:0.02100"),
    "RC0402FR-0716K2L": ("yageo/RC0402FR-0716K2L/726545",
        "100:0.0010 1000:0.0008", "1:0.10000 10:0.02100"),
    "RC0402FR-0747KL": ("yageo/RC0402FR-0747KL/729563",
        "100:0.0028 1000:0.0021", "1:0.10000 10:0.02100"),
    "CL05B104KO5NNNC": ("samsung-electro-mechanics/CL05B104KO5NNNC/3889087",
        "100:0.0021 1000:0.0016", "1:0.10000 10:0.02100 50:0.01360 100:0.01150"),
    "GRM033R61C103MA12D": ("murata-electronics/GRM033R61C103MA12D/16706610",
        "100:0.0026 1000:0.0020", "1:0.10000 10:0.01400 50:0.00880 100:0.00730"),
    "GRM033R61C473ME84D": ("murata-electronics/GRM033R61C473ME84D/4904723",
        "100:0.0089 1000:0.0071", "1:0.11000 10:0.04500 50:0.03060 100:0.02620"),
    "CL03A104KQ3NNNC": ("samsung-electro-mechanics/CL03A104KQ3NNNC/3886671",
        "100:0.0037 1000:0.0029", "1:0.10000 10:0.01900 50:0.01220 100:0.01030"),
    "CL05C100JB5NNNC": ("samsung-electro-mechanics/CL05C100JB5NNNC/3889225",
        "50:0.0050 500:0.0039", "1:0.10000 10:0.03300 50:0.02200 100:0.01880"),
    "CL05A224KP5NNNC": ("samsung-electro-mechanics/CL05A224KP5NNNC/3886707",
        "50:0.0123 500:0.0097", "1:0.11000 10:0.04800 50:0.03300 100:0.02830"),
    "CL05A105KA5NQNC": ("samsung-electro-mechanics/CL05A105KA5NQNC/3887103",
        "100:0.0047 1000:0.0037", "1:0.19000 10:0.10900 50:0.07720 100:0.06750"),
    "CL05A225MQ5NNNC": ("samsung-electro-mechanics/CL05A225MQ5NNNC/3887127",
        "50:0.0123 500:0.0097", "1:0.10000 10:0.03300 50:0.02220 100:0.01890"),
    "CL05A475MP5NRNC": ("samsung-electro-mechanics/CL05A475MP5NRNC/3889568",
        "50:0.0064 500:0.0050", "1:0.11000 10:0.06000 50:0.04160 100:0.03600"),
    "MSRLE165SB7474MTNA01": ("taiyo-yuden/MSRLE165SB7474MTNA01/22252246",
        "1:0.0584 200:0.0234", "1:0.28000 10:0.16500 50:0.11920 100:0.10510"),
    "MSRLJ165SB5105MTNA01": ("taiyo-yuden/MSRLJ165SB5105MTNA01/16668257",
        "1:0.1583 200:0.0632", "44000:0.06159"),
    "CL10B104KB8NNNC": ("samsung-electro-mechanics/CL10B104KB8NNNC/3886658",
        "100:0.0056 1000:0.0043", "1:0.10000 10:0.03200 50:0.02160 100:0.01850"),
    "CL10A106KP8NNNC": ("samsung-electro-mechanics/CL10A106KP8NNNC/3886850",
        "20:0.0100 200:0.0077", "1:0.21000 10:0.12000 50:0.08540 100:0.07470"),
    "GRM188R61C226ME01D": ("murata-electronics/GRM188R61C226ME01D/26264814",
        "5:0.3966 50:0.3107", "1:0.48000 10:0.28900 50:0.21480 100:0.19200"),
    "CL21B105KBFNNNE": ("samsung-electro-mechanics/CL21B105KBFNNNE/3886687",
        "10:0.0234 100:0.0188", "1:0.14000 10:0.07600 50:0.05320 100:0.04620"),
    "CL21A106KAYNNNE": ("samsung-electro-mechanics/CL21A106KAYNNNE/3888549",
        "20:0.0223 200:0.0168", "1:0.21000 10:0.12200 50:0.08720 100:0.07640"),
    "GRM21BR61E226ME44L": ("murata-electronics/GRM21BR61E226ME44L/4905535",
        "5:0.1726 50:0.1326", "1:0.36000 10:0.21600 50:0.15820 100:0.14050"),
    "CL21A476MQYNNNE": ("samsung-electro-mechanics/CL21A476MQYNNNE/3887510",
        "10:0.0379 100:0.0304", "1:0.36000 10:0.21600 50:0.15780 100:0.14000"),
    "2R5TPE220MUB": ("panasonic-industry/2R5TPE220MUB/14645846",
        "1:0.7378 10:0.6022", "2000:0.57304"),
    "RC0402JR-070RL": ("yageo/RC0402JR-070RL/726406",
        "100:0.0024 1000:0.0018", "1:0.10000 10:0.01000 25:0.00640 50:0.00560"),
    "RC0402FR-07680RL": ("yageo/RC0402FR-07680RL/729601",
        "100:0.0026 1000:0.0020", "1:0.10000 10:0.02100 25:0.01520 50:0.01200"),
    "RC0402FR-071KL": ("yageo/RC0402FR-071KL/726513",
        "100:0.0011 1000:0.0008", "1:0.10000 10:0.02100 25:0.01520 50:0.01200"),
    "RC0402FR-072K2L": ("yageo/RC0402FR-072K2L/729500",
        "100:0.0014 1000:0.0011", "1:0.11000 10:0.02200 25:0.01600 50:0.01280"),
    "RC0402FR-0710KL": ("yageo/RC0402FR-0710KL/726523",
        "100:0.0011 1000:0.0009", "1:0.10000 10:0.02100 25:0.01520 50:0.01200"),
    "LTST-C190KGKT": ("liteon/LTST-C190KGKT/386815",
        "50:0.0179 500:0.0133", "1:0.15000 10:0.10400 100:0.07150"),
    "LTST-C190TBKT": ("lite-on-inc/LTST-C190TBKT/388529",
        "20:0.0278 200:0.0231", "1:0.26000 10:0.17600 100:0.12340"),
    "HSMA-C191": ("broadcom-limited/HSMA-C191/2744913",
        "1:0.5936 10:0.4828", "1:0.51000 10:0.35100 100:0.25130"),
    "LTW-C191TS5": ("liteon/LTW-C191TS5/726332",
        "20:0.0327 200:0.0258", "1:0.50000 10:0.34500 100:0.24760"),
    "ABM8AIG-25.000MHZ-8-T": ("abracon-llc/ABM8AIG-25-000MHZ-8-T/9818400",
        "1:1.2597", "1:0.87 10:0.745 25:0.708 100:0.643"),
    "CSD17577Q3A": ("texas-instruments/CSD17577Q3A/4965736",
        "1:0.5626 10:0.4666", "1:1.02000 10:0.63900 50:0.47040 100:0.41590"),
    "LM74700QDBVRQ1": ("texas-instruments/LM74700QDBVRQ1/10434692",
        "1:2.1784 10:1.8672", "1:2.40000 10:1.77700 25:1.62240 100:1.45220"),
    "FTSH-105-01-L-D-K": ("samtec-inc/FTSH-105-01-L-D-K/2649979",
        "1:1.8417 10:1.5857", "1:2.34000 100:1.84000"),
    "0455860005": ("molex/0455860005/9352784",
        "", ""),
    "MX25L25673GM2I-08G": ("macronix/MX25L25673GM2I-08G/7914983",
        "", ""),
    "U95T1111001": ("amphenol-cs-commercial-products/U95T1111001/5721564",
        "", ""),
    "IHLP6767GZERR22M01": ("vishay-dale/IHLP6767GZERR22M01/2025085",
        "", ""),
}

# Additional catalog evidence for second-source studies. These links identify
# the alternate, never the primary. Match the exact MPN before using a source.
ALT_LCSC = {
    "CL05C471JB5NNNC": "C307449",
    "0402WGF2553TCE": "C270623",
    "0402WGF1622TCE": "C27176",
    "0402WGF4702TCE": "C25792",
    "74LVC1G08W5-7": "C176929",
    "GRM155R71C104KA88D": "C71629",
    "MLASE063SB5473KFNA01": "C7301867",
    "GRM033R60J104KE19D": "C76928",
    "GRM1555C1H100JA01D": "C76946",
    "GRM155R61E105KA12D": "C77009",
    "CL01Y105MR5NLNC": "C16193039",
    "GRM188R71H104KA93D": "C77055",
    "GRM188R61A106KE69D": "C77044",
    "EDK107BBJ226MA-T": "C2880349",
    "GRM21BR71H105KA12L": "C77083",
    "GRM21BR61E106KA73L": "C84416",
    "CL21A226MAQNNNE": "C45783",
    "GRM21BR60J476ME15L": "C77072",
    "0402WGF0000TCE": "C17168",
    "0402WGF6800TCE": "C25130",
    "0402WGF1001TCE": "C11702",
    "0402WGF2201TCE": "C25879",
    "0402WGF1002TCE": "C25744",
    "19-217/GHC-YR1S2/3T": "C72043",
    "19-217/BHC-ZL1M2RY/3T": "C72041",
    "KT-0603W": "C2290",
    "XL2EL89CKI-111YLC-25M": "C53454381",
    "AON7534": "C115844",
    "AP74700QW6-7": "C5381661",
    "PZ127-2-05-Z": "C5372809",
    "HC-5557-2*4AW": "C2845789",
    "BY25FQ256ESSIG": "C46638715",
    "QSFP28 49003-00N011": "C50159078",
}
DK = "https://www.digikey.com/en/products/detail/"
ALT_SOURCES = {
    "TCA9543APWR": DK + "texas-instruments/TCA9543APWR/4811480",
    "MAX16052AUT+T": DK + "analog-devices-inc-maxim-integrated/MAX16052AUT-T/1938118",
    "PESD5V0U1UB,115": DK + "nexperia-usa-inc/PESD5V0U1UB-115/1992976",
    "C0603X5R1C103K030BA": DK + "tdk/C0603X5R1C103K030BA/4712642",
    "GRM155R61A224KE19D": DK + "murata-electronics/GRM155R61A224KE19D/675946",
    "C1005X5R1A225M050BC": "https://www.digikey.com/en/products/result?keywords=445-7393-1-ND",
    "GRM155R60J475ME87D": DK + "murata-electronics/GRM155R60J475ME87D/2175194",
    "C0816X5R0J474M050AC": "https://www.mouser.com/datasheet/2/400/lcc_commercial_lwreverse_en-520028.pdf#page=7",
    "T520B227M2R5ATE035": DK + "kemet/T520B227M2R5ATE035/754720",
    "LTST-C190KYKT": DK + "liteon/LTST-C190KYKT/386820",
    "7443082022": DK + "w%C3%BCrth-elektronik/7443082022/8134362",
}
ALT_SOURCES.update({part: f"https://www.lcsc.com/product-detail/{code}.html"
                    for part, code in ALT_LCSC.items()})

# Exact catalog pages for packing suffixes and variant aliases.
MOUSER_DETAILS = {
    "MX25L25673GM2I-08G": ("Macronix/MX25L25673GM2I-08G-TB"
                            "?qs=mELouGlnn3eIwLWwuBK%252B5Q%3D%3D"),
    "0455860005": "Molex/45586-0005",
    "U95T1111001": "Amphenol-Commercial-Products/U95-T111-1001",
    "IHLP6767GZERR22M01": "Vishay-Dale/IHLP6767GZERR22M01",
    "ABM8AIG-25.000MHZ-8-T": "ABRACON/ABM8AIG-25.000MHZ-8-T",
}

# No ordering codes for the invented interfaces, including the generic buck.
# An architectural example in an earlier BOM is not a solderable substitute.
CONCEPTS = {
    "NOVA_AX16_BGA400": ("BGA400", "ASIC", "Fictional silicon and ball map."),
    "DDR5_x8_FBGA": ("FBGA140", "DDR5", "Concept ball map. Redesign memory power, escape and training."),
    "LowJitter_PLL_2OUT_QFN20": ("QFN20+EP", "PLL", "Synthetic outputs, rails and clock pins."),
    "I2C_IO16_QFN24": ("QFN24+EP", "I2C expander", "Custom pin map. Address not strapped or confirmed."),
    "VDDQ_Buck_12A_LGA": ("LGA18+EP", "Buck converter", "No selected module, EN or VDDQ-ready pin."),
    "VDDQ_12A_EN_LGA": ("LGA18+EP", "Buck converter", "Concept EN on U9.5. U19 senses VDDQ externally."),
    "DIGITAL_PWM_4PH_QFN32": ("QFN32+EP", "PWM controller", "Unverified PWM, sense and SMBus pins."),
    "DrMOS_60A_6x6": ("6x6 custom", "Power stage", "Unverified VIN, SW, drive and thermal pads."),
}
for value, (package, category, note) in CONCEPTS.items():
    PARTS[value] = Part(package, category, status="CONCEPT_PLACEHOLDER", notes=note)
PARTS["Mount_M3_NPTH"] = Part("NPTH 3.18 mm", "Mount", status="PCB_FEATURE",
                              notes="Integral mounting hole. No separate hardware specified.")
PARTS["PCIe_CEM_x16_HHHL"] = Part("164 contacts", "Card edge", status="PCB_FEATURE",
                                 notes="Integral fingers. Check CEM revision, plating and bevel.")

# Only known NOVA library names and generated variants qualify for matching.
LANDS = {
    "PCA9540BDP,118": "TSSOP8", "TPS3808G01DBVR": "SOT23_6",
    "SN74LVC1G08DBVR": "SOT23_5", "TPD1E05U06DYAR": "SOD523",
    "VDDQ_12A_EN_LGA": "VDDQ_Buck_12A_LGA",
    "100n_0603": "C_0603_1608Metric",
    "LM74700QDBVRQ1": "SOT-23-6_DBV",
    "CSD17577Q3A": "VSON8_Q3A_3.3x3.3_P0.65",
}
VARIANTS = {
    "100n_0402": {"5bee65b6", "ab2bcc3f"},
    "100n_0603": {"eb966984"},
    "10n_0201": {"99d47b03"},
    "47n_0201": {"99d47b03"},
    "1u_0306": {"1ac39ad3"},
    "470n_0306": {"1ac39ad3"},
    "1u_0402": {"5bee65b6", "6035498d", "ab2bcc3f", "afec4370"},
    "220n_0402": {"6035498d"},
    "CSD17577Q3A": {"7222459a"},
}
PAD_COUNTS = {
    "PCA9540BDP,118": 8, "TPS3808G01DBVR": 6, "SN74LVC1G08DBVR": 5,
    "VDDQ_12A_EN_LGA": 19,
    "NOVA_AX16_BGA400": 400, "DDR5_x8_FBGA": 140, "LowJitter_PLL_2OUT_QFN20": 21,
    "I2C_IO16_QFN24": 25, "VDDQ_Buck_12A_LGA": 19, "DIGITAL_PWM_4PH_QFN32": 33,
    "DrMOS_60A_6x6": 17, "PCIe_CEM_x16_HHHL": 164, "Mount_M3_NPTH": 1,
    "XTAL_25MHz_3225": 4, "CSD17577Q3A": 13, "LM74700QDBVRQ1": 6,
    "QSPI_NOR_256M_SO8": 8, "QSFP28_38_Cage": 48, "PCIe_AUX_8P_4P2": 8,
    "JTAG_2x5_1P27": 10,
}
EXTRA_LANDS = {
    "1u_0306": {"C0306"}, "470n_0306": {"C0306"},
    "100n_0402": {"C0402", "C0402_a14cdb55"}, "470p_0402": {"C0402_a14cdb55"},
    "2K2_0402": {"R0402"}, "255K_0402": {"R0402"}, "47K_0402": {"R0402"},
    "10K_0402": {"R0402_dafed42a"}, "16K2_0402": {"R0402_dafed42a"},
}


def match_part(value, tree):
    fp = tree[1]
    lib, _, name = fp.partition(":")
    name = re.sub(r"^rev0[456]_", "", name)
    if value in {"LM74700QDBVRQ1", "100n_0603"}:
        name = name.removesuffix("_B")
    base = LANDS.get(value, value)
    allowed = {base} | {base + "_" + v for v in VARIANTS.get(value, ())}
    if lib == "rev06":
        allowed.update(EXTRA_LANDS.get(value, ()))
    if (lib not in {"NOVA04", "NOVA05", "rev06"} or value not in PARTS or name not in allowed
            or len(list(children(tree, "pad"))) != PAD_COUNTS.get(value, 2)):
        return Part("", "Unknown", status="UNMAPPED_REVIEW",
                    notes="Unreviewed value, library, footprint or pad count. Do not order.")
    part = PARTS[value]
    attrs = child(tree, "attr")
    if part.mpn and ("dnp" in attrs or "exclude_from_bom" in attrs):
        return replace(part, status="DNP_BOARD", notes="Excluded by PCB. " + part.notes)
    return part


def rows_from_pcb(raw):
    groups = defaultdict(list)
    seen = set()
    source = raw.decode("utf-8-sig")
    if not re.match(r"\s*\(kicad_pcb\s", source):
        raise ValueError("Expected a KiCad PCB")
    for tree in forms(source):
        if tree[0] != "footprint":
            continue
        props = {p[1]: p[2] for p in children(tree, "property")}
        ref, value = props["Reference"], props["Value"]
        if not re.fullmatch(r"[A-Za-z]+\d+", ref) or ref in seen:
            raise ValueError(f"Invalid or duplicate designator {ref!r}")
        seen.add(ref)
        groups[value, tree[1], match_part(value, tree)].append(ref)
    if not seen:
        raise ValueError("No footprints found")

    def natural(ref):
        prefix, digits = re.fullmatch(r"([A-Za-z]+)(\d+)", ref).groups()
        return prefix, int(digits), ref

    rows = []
    for (value, fp, p), refs in groups.items():
        fields = [",".join(sorted(refs, key=natural)), len(refs), value, fp, p.package,
                  p.category, p.manufacturer, p.mpn, p.digikey, p.mouser, p.lcsc,
                  p.alt_maker, p.alt_mpn, p.status, p.notes]
        if len(fields) != len(HEADER):
            raise ValueError("CSV schema mismatch")
        rows.append(dict(zip(HEADER, fields)))
    return sorted(rows, key=lambda r: natural(r["Designator"].split(",")[0]))


def coverage(rows, columns):
    matching = [r for r in rows if all(r[k] for k in columns)]
    key = "Alternate_MPN" if "Alternate_MPN" in columns else "MPN"
    count = sum(r["Quantity"] for r in matching)
    total = sum(r["Quantity"] for r in rows)
    return {
        "placements": count,
        "percent": round(100 * count / total, 3) if total else None,
        "csv_rows": len(matching),
        "unique_mpns": len({r[key] for r in matching if r[key]}),
        "missing_designators": [ref for r in rows if r not in matching
                                for ref in r["Designator"].split(",")],
    }


def tier_cost(tiers, required, multiple=1):
    breaks = [item.split(":") for item in tiers.split()]
    order_qty = max(required, int(breaks[0][0]))
    order_qty = (order_qty + multiple - 1) // multiple * multiple
    threshold, unit = max((int(n), Decimal(p)) for n, p in breaks if int(n) <= order_qty)
    return {"qty_at_least": threshold, "modeled_qty": order_qty,
            "unit_usd": str(unit), "extended_usd": str(unit * order_qty)}


def totals(amount):
    return {"USD": float(amount.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)),
            "CNY": float((amount * FX).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))}


def sourcing(rows):
    buy = Counter()
    links = {}
    for r in rows:
        mpn = r["MPN"]
        if not mpn:
            continue
        if r["Status"] == "CANDIDATE_REVIEW":
            buy[mpn] += r["Quantity"]
        path = SOURCES[mpn][0]
        mouser = "https://www.mouser.com/c/?q=" + quote(r["Mouser_PN"], safe="")
        if mpn in MOUSER_DETAILS:
            mouser = "https://www.mouser.com/en/ProductDetail/" + MOUSER_DETAILS[mpn]
        links[mpn] = {
            "DigiKey": DK + path,
            "Octopart_search": "https://octopart.com/search?q=" + quote(mpn, safe=""),
            "Mouser": mouser if r["Mouser_PN"] else None,
            "LCSC": (f'https://www.lcsc.com/product-detail/{r["LCSC_PN"]}.html'
                     if r["LCSC_PN"] else None),
            "alternate_mpn": r["Alternate_MPN"],
            "alternate_source": ALT_SOURCES[r["Alternate_MPN"]],
        }
    lines = {}
    for mpn, qty in sorted(buy.items()):
        _, cn, overseas = SOURCES[mpn]
        lines[mpn] = {
            "required": qty,
            "domestic": tier_cost(cn, qty, 5 if mpn == "TPD1E05U06DYAR" else 1),
            "overseas": tier_cost(overseas, qty),
            "overseas_source": "Mouser" if mpn == "ABM8AIG-25.000MHZ-8-T" else "DigiKey",
        }
    # For a one-off prototype also show the cost impact of avoiding full reels.
    # Keep these engineering options out of the identical-MPN comparisons.
    options = {
        "2R5TPE220MUB": ("T520B227M2R5ATE035", "399-3469-1-ND", "1:1.15 10:0.743",
                         "kemet/T520B227M2R5ATE035/754720", "35 vs 30 mOhm. Recheck ESR and height."),
        "MSRLJ165SB5105MTNA01": ("MSRLJ165SC7105MTNA01", "587-MSRLJ165SC7105MTNA01CT-ND",
                                "1:0.32 10:0.188", "taiyo-yuden/MSRLJ165SC7105MTNA01/16668767",
                                "Same maker, X7S vs X5R. Recheck ESL, DC bias and lead time."),
    }
    small = {m: v for m, v in lines.items() if m not in options}
    mixed = dict(lines)
    substitutions = {}
    for mpn in sorted(set(lines) & set(options)):
        other, sku, tiers, path, note = options[mpn]
        price = tier_cost(tiers, lines[mpn]["required"])
        mixed[mpn] = dict(lines[mpn], overseas=price)
        substitutions[mpn] = {"replacement_mpn": other, "DigiKey_PN": sku, "source": DK + path,
                              "review": note, **price}

    def basket(items):
        return {"mpns": len(items), "placements": sum(v["required"] for v in items.values()),
                **{region: totals(sum((Decimal(v[region]["extended_usd"]) for v in items.values()),
                                      Decimal(0))) for region in ("domestic", "overseas")}}

    return links, {
        "boards": 1, "budget_cny_per_usd": float(FX),
        "basis": "Static catalog observations, not quotations. Aggregate identical primary MPNs. "
                 "Domestic LCSC and overseas DigiKey except Mouser Y1. Use the first captured "
                 "quantity break as a floor, then the applicable USD tier. Round C3702980 up to "
                 "multiples of five. Ignore other order multiples, "
                 "availability, tax, freight, assembly, tooling, PCB, optics and attrition.",
        "scope": "CANDIDATE_REVIEW only. No budget for PCB features, concepts, unmapped or DNP "
                 "redesign references. These subtotals cannot price a working accelerator.",
        "comparable_small_lot": basket(small),
        "reel_only_omitted_from_small_lot": sorted(set(lines) - set(small)),
        "cut_tape_scenario": {
            "basis": "Domestic originals vs overseas cut-tape substitutions. Pending engineering review.",
            "comparison": basket(mixed), "overseas_substitutions": substitutions,
        },
        "including_reel_purchase_floors": basket(lines),
        "by_mpn": lines,
    }


def summary(pcb, raw, rows, output):
    counts = Counter()
    for r in rows:
        counts[r["Status"]] += r["Quantity"]
    generic = [r for r in rows if r["Status"] not in {"PCB_FEATURE", "CONCEPT_PLACEHOLDER"}]
    links, cost = sourcing(generic)
    ports = [ref for r in rows if r["Category"] == "QSFP28 cage"
             for ref in r["Designator"].split(",")]
    details = {}
    if ports:
        details["qsfp_host"] = {
            "paired_with": ports, "quantity": len(ports), "status": "DNP_REDESIGN",
            "reason": "The PCB merges cage and socket in one footprint. CSV codes denote the "
                      "cage. Add one 38-contact receptacle per port after matching drawings.",
            "Manufacturer": "Pulse Electronics", "MPN": "QSF28-C100S-3L",
            "DigiKey_PN": "553-QSF28-C100S-3LCT-ND", "Mouser_PN": "673-QSF28-C100S-3L",
            "LCSC_PN": None,
            "source": "https://www.digikey.com/en/products/detail/pulse-electronics/QSF28-C100S-3L/29796953",
            "Alternate_Manufacturer": "CND-tek", "Alternate_MPN": "QSFP28 38PIN 49091-01M311",
            "alternate_lcsc": "C50159077", "alternate_cage_lcsc": "C50159078",
            "amphenol_drawing": "https://www.amphenol-cs.com/product/u95t1111001.html",
        }
    distributor = {}
    for vendor in ("DigiKey", "Mouser", "LCSC"):
        column = vendor + "_PN"
        distributor[vendor] = coverage(generic, [column])
        distributor[vendor]["unique_pns"] = len({r[column] for r in generic if r[column]})
    return {
        "board": pcb.name, "board_sha256": hashlib.sha256(raw).hexdigest(),
        "bom": "bom/bom_global_mpn.csv", "bom_sha256": hashlib.sha256(output).hexdigest(),
        "catalog_review_date": CATALOG_REVIEW, "release": "FAB_HOLD",
        "catalog_basis": "2026-12-15 base tiers plus eight new MPNs reviewed on 2026-12-16. "
                         "Reference pricing even where stock was zero. Confirm inventory separately.",
        "production_ready": False,
        "placements": sum(counts.values()), "csv_rows": len(rows),
        "status_placements": dict(sorted(counts.items())),
        "generic_placements": sum(r["Quantity"] for r in generic),
        "generic_csv_rows": len(generic),
        "scope": "Each PCB reference occurs once. Generic coverage includes redesign candidates "
                 "and unknowns, excludes integral PCB features and fictional pin maps. Percent by "
                 "placement, not SKU. No discrete LDO or EEPROM added by assumption.",
        "generic_mpn_coverage": coverage(generic, ["Manufacturer", "MPN"]),
        "second_source_coverage": coverage(generic, ["Alternate_Manufacturer", "Alternate_MPN"]),
        "distributors": distributor,
        "all_three": coverage(generic, ["DigiKey_PN", "Mouser_PN", "LCSC_PN"]),
        "qualified_substitutes": 0,
        "review_rules": [
            "No approved substitutes. Requalify pinout, fit, voltage, bias, thermal limits and stock.",
            "Codes can include listed packaging aliases. Blank means no verified primary match.",
            "All-three coverage concerns primary CSV rows, not additional host sockets in combined_footprints.",
            "DNP_REDESIGN rows are functional comparisons only. Do not place them on the current PCB.",
            "In a distributor import map Quantity, Designator, Manufacturer, MPN and the chosen SKU. "
            "Vendor-specific or KitSpace exports may require column mapping. Keep CAD variants apart.",
        ],
        "combined_footprints": details, "reference_cost": cost,
        "catalog_links": dict(sorted(links.items())),
    }


REV06 = "c4d12155c0fea09c8331923563179463b254e6e4d38de32a03b1f8cdc459c93a"


def csv_bytes(header, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def assembly_geometry(source):
    """Keep PCB anchors in top view. Correct only the axes of symmetric R/C lands."""
    parts, gfx = {}, []
    for tree in forms(source):
        if tree[0] != "footprint":
            gfx.append(tree)
            continue
        props = {p[1]: p[2] for p in children(tree, "property")}
        ref, value = props["Reference"], props["Value"]
        x, y, angle = at(tree)
        layer = {"F.Cu": "Top", "B.Cu": "Bottom"}[child(tree, "layer")[1]]
        rotation = angle
        if ref.startswith(("C", "R")) and value != "220u_polyB":
            a, b = children(tree, "pad")
            ax, ay, _ = at(a)
            bx, by, _ = at(b)
            rotation += math.degrees(math.atan2(ay-by, bx-ax)) % 180
        parts[ref] = dict(ref=ref, x=x, y=y, angle=angle, rotation=rotation % 360,
                          layer=layer, tree=tree)
    return parts, gfx


def adapt(template, edits):
    """Fail loudly on a template mismatch instead of silently publishing stale A0 labels."""
    for old, new in edits:
        if old not in template:
            raise ValueError(f"Missing template fragment {old!r}")
        template = template.replace(old, new)
    return template


def payload(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).replace("<", r"\u003c")


def reconcile(rows, parts):
    """Check every placement against the release inventory and every U1 ball against XML."""
    refs = {ref: row for row in rows for ref in row["Designator"].split(",")}
    with (FAB / "BOM_REVIEW_rev06.csv").open(encoding="utf-8", newline="") as stream:
        for record in csv.DictReader(stream):
            ref = record["Designator"]
            row, part = refs.pop(ref), parts[ref]
            candidate = row["MPN"] if row["Status"] == "CANDIDATE_REVIEW" else ""
            expected = (row["Value"], row["Footprint"], row["Status"], candidate,
                        part["x"], part["y"], "F.Cu" if part["layer"] == "Top" else "B.Cu")
            actual = (record["Comment"], record["Footprint"], record["Status"],
                      record["Candidate_MPN"], float(record["X_mm"]), float(record["Y_down_mm"]),
                      record["Side"])
            if expected != actual:
                raise ValueError(f"Inventory mismatch at {ref}: {expected} vs {actual}")
    if refs:
        raise ValueError(f"Missing release placements: {sorted(refs)}")
    # The normalized IPC package references do not resolve assembly variants.
    # Retain the observed conflict as a hold, never as an instruction to fit.
    dni = {ref for r in rows if r["Status"] == "DNP_REDESIGN" for ref in r["Designator"].split(",")}
    populated = set()
    ipc = FAB / "ipc2581/pcie_accel_20l_rev06.xml"
    for _, item in ElementTree.iterparse(ipc):
        if item.tag.endswith("}RefDes") and item.get("populate") == "true":
            populated.add(item.get("name"))
        if item.tag.endswith("}Bom"):
            break
        item.clear()
    if len(dni) != 8 or dni - populated:
        raise ValueError("Recheck the frozen DNI vs IPC population discrepancy")
    xml = ElementTree.parse(FAB / "schematic_netlist.xml")
    pins = {}
    for net in xml.findall(".//nets/net"):
        for node in net.findall("node[@ref='U1']"):
            ball = node.get("pin")
            if ball in pins:
                raise ValueError(f"Repeated U1.{ball}")
            pins[ball] = net.get("name"), node.get("pintype")
    pads = {p[1]: child(p, "net")[-1] for p in children(parts["U1"]["tree"], "pad")}
    pinout = ROOT / "docs/PINOUT_NOVA_AX16.csv"
    with pinout.open(encoding="utf-8", newline="") as stream:
        table = list(csv.DictReader(stream))
    if len(table) != 400 or len(pins) != 400 or pins.keys() != pads.keys():
        raise ValueError("Incomplete U1 pin table")
    for row in table:
        ball = row["Ball"]
        if pins.pop(ball) != (row["Net"], row["Direction"]) or pads[ball] != row["Net"]:
            raise ValueError(f"Pinout mismatch at U1.{ball}")
    return {"matched_references": len(parts), "matched_U1_balls": len(table),
            "dni_vs_ipc_populate_true": sorted(dni),
            "pinout_sha256": hashlib.sha256(pinout.read_bytes()).hexdigest()}


def review_files(rows, report, parts, gfx):
    report["reconciliation"] = reconcile(rows, parts)
    prices = report["reference_cost"]["by_mpn"]
    groups, jlc, cpl, items = [], [], [], {}
    consumed = Decimal(0)
    for r in rows:
        candidate = r["Status"] == "CANDIDATE_REVIEW"
        # No orderable code for board features, fictional silicon or redesign-only examples.
        code = r["LCSC_PN"] if candidate else ""
        price = prices[r["MPN"]]["domestic"]["unit_usd"] if candidate else ""
        if candidate:
            consumed += Decimal(price) * r["Quantity"]
        refs = r["Designator"].split(",")
        jlc.append([r["Value"], r["Designator"], r["Footprint"], code,
                    r["Manufacturer"] if candidate else "", r["MPN"] if candidate else "",
                    r["Status"], price, r["Notes"]])
        spec = " · ".join(s for s in (
            "DNI · IPC 仍为 populate=true，禁止装配" if r["Status"] == "DNP_REDESIGN" else "",
            "HOLD · PCB ESR 15 mΩ / BOM 30 mΩ / ALT 35 mΩ" if r["Value"] == "220u_polyB" else "",
            f'备选待复核 {r["Alternate_Manufacturer"]} {r["Alternate_MPN"]}' if r["Alternate_MPN"] else "",
            r["Package"], f'DigiKey {r["DigiKey_PN"]}' if r["DigiKey_PN"] else "",
            f'Mouser {r["Mouser_PN"]}' if r["Mouser_PN"] else "",
            f'LCSC {r["LCSC_PN"]} (DNP)' if not candidate and r["LCSC_PN"] else "",
            r["Notes"], r["Footprint"]) if s)
        groups.append(dict(refs=refs, value=r["Value"], fp=r["Footprint"], maker=r["Manufacturer"],
                           mpn=r["MPN"], status=r["Status"], code=code, library="候选" if code else "",
                           price=price, spec=spec))
        for ref in refs:
            p = parts[ref]
            items[ref] = {k: p[k] for k in ("x", "y", "angle", "rotation", "layer")}
            cpl.append([ref, f'{p["x"]:.6f}mm', f'{-p["y"]:.6f}mm', p["layer"], f'{p["rotation"]:g}'])
    if items.keys() != parts.keys() or len(cpl) != len(parts) or len(parts) != 524:
        raise ValueError("Rev 0.6 placement reconciliation failed")
    count = report["status_placements"]["CANDIDATE_REVIEW"]
    svg, bounds = draw_board(parts.values(), gfx)
    if set(re.findall(r'data-ref="(\w+)"', svg)) != parts.keys():
        raise ValueError("Missing iBOM locator")
    data = dict(items=items, groups=groups, bounds=bounds, summary=dict(
        matched=count, percent=100*count/len(parts), date=CATALOG_REVIEW,
        cost=float(consumed), board_sha256=REV06, production_ready=False))
    page = adapt(HTML, [
        ("<title>", '<link rel="icon" href="data:,">\n<title>'),
        ("<h1>NOVA <span>AX16</span></h1>", '<h1><a style="color:inherit;text-decoration:none" '
         'href="index.html" title="返回概览">NOVA <span>AX16</span></a></h1>'),
        ("Interactive BOM</title>", "Rev 0.6 · Interactive BOM</title>"),
        ("A0 / 20L", "REV 0.6 / FAB HOLD"),
        ("A0 · 概念板", "0.6 · 暂停投产"),
        ("立创匹配", "LCSC 候选"), ("单板通用件", "用量估值"),
        ("LCSC · 库别", "LCSC · 状态"), ("匹配件小计", "用量估值"),
        ("搜索位号、型号、参数或料号", "位号、MPN、LCSC、DigiKey 或 Mouser"),
        ("也可直接在板上选择器件。价格为 ", "8 个 DNI 与 IPC 装配标志冲突，禁止直接下单。"),
        ("' 的单板物料快照，未含 DNP 与装配。'", "' 目录用量估值，不含起购余量和装配。'"),
        ("'U1','J2','Y1','C1','L1','U8'", "'U17','U18','U22','D5','C475','U1'"),
        ("g.status.includes('Concept')", "g.status.startsWith('CONCEPT')"),
        ("'工程复核'", "'改板 DNP'"),
        ("if(f.id==='status')for(const lib of ['Basic','Extended'])f.add(new Option(lib,lib));", ""),
        ("g.fp.match(/^([^_]+)_(0402|0603|0805)", "g.value.match(/^([^_]+)_(0201|0306|0402|0603|0805)"),
        ("if(f.id==='fp')return g.fp.split", "if(f.id==='fp')return g.value.split"),
        ("Number(x).toFixed(4)", "Number(x).toFixed(5).replace(/0$/, '')"),
        ("</style>", "#spec{overflow-wrap:anywhere}.options select{min-width:0}"
         "@media(max-width:600px){.stat:nth-child(4){display:none}.stat:nth-child(2){display:flex}#details{height:130px}.bottom{padding:0 6px;font-size:10px}"
         "th{letter-spacing:0}td:last-child,th:last-child{padding-right:4px}.unit,.code{font-size:10px}}"
         "</style>"),
        ("@@DATA@@", payload(data)), ("@@SVG@@", svg)
    ])
    outputs = {
        "bom/bom_jlcpcb_rev06.csv": csv_bytes(
            ["Comment", "Designator", "Footprint", "LCSC Part #", "Manufacturer", "MPN",
             "Status", "Unit Price USD", "Specs"], jlc),
        "bom/cpl_jlcpcb_rev06.csv": csv_bytes(CPL_HEADER, cpl),
        "docs/ibom_rev06.html": page.encode("utf-8"),
    }
    report["revision"] = "0.6"
    report["review_rules"].append(
        "All eight DNI placements still carry IPC populate=true. Seven have a total of 92 "
        "front paste openings. Reconcile schematic, IPC, stencil and assembly variant before release.")
    report["review_rules"].append(
        "C448-C451: PCB model ESR 15 mOhm differs from candidate 30 and alternate 35 mOhm. "
        "Hold for PDN review before ordering.")
    report["assembly_review"] = {
        "sha256": {path: hashlib.sha256(data).hexdigest() for path, data in outputs.items()},
        "candidate_lcsc_count": count, "candidate_consumption": totals(consumed),
        "layer_counts": dict(Counter(p["layer"] for p in parts.values())),
        "rotations_corrected": sorted(r for r, p in parts.items() if p["rotation"] != p["angle"]),
        "basis": "Full inventory for reconciliation only. X and negated Y in mm from KiCad origin. "
                 "CCW angles in top view with symmetric R/C pad-axis corrections. "
                 "Unit cost times usage excludes excess quantities purchased at price floors.",
    }
    return outputs


# The viewer reuses the same parsed board and the frozen A0 display engine only.
# All layer geometry, audit coordinates and annotations come from Rev 0.6.
LAYERS = ["F.Cu", *(f"In{i}.Cu" for i in range(1, 19)), "B.Cu"]
VIEW = [-0.05, -0.05, 167.75, 69.0]  # mm, top view, including edge stroke
HS = re.compile(r"PCIE_(?:(?:TX|RX)\d+(?:_AC)?|REFCLK_100M)_[PN]|QSFP[12]_[RT]X\d_[PN]"
                r"|DDR5_.*|REF(?:156M25|125M)_[PN]")


def layer_svgs(source):
    """Isolate KiCad's .prl, remove plot dates and avoid rounded page dimensions."""
    cli = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
    names = LAYERS + ["Edge.Cuts"]
    blocks = []
    with tempfile.TemporaryDirectory() as folder:
        pcb = Path(folder) / DEFAULT.name
        pcb.write_bytes(source.encode("utf-8"))
        shutil.copyfile(DEFAULT.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_pro"))
        subprocess.run([cli, "pcb", "export", "svg", "--mode-multi", "--page-size-mode", "2",
                        "--exclude-drawing-sheet", "--black-and-white", "-l", ",".join(names),
                        "-o", folder, str(pcb)], check=True, stdout=subprocess.DEVNULL)
        for name in names:
            file = pcb.stem + "-" + name.replace(".", "_") + ".svg"
            xml = (pcb.parent / file).read_text(encoding="utf-8")
            xml = xml[xml.index("<svg"):]
            xml = re.sub(r"<title>.*?</title>", f"<title>Rev 0.6 · {name}</title>", xml)
            x, y, w, h = map(float, ElementTree.fromstring(xml).attrib["viewBox"].split())
            if (x or y or abs(w-167.65) > .03 or abs(h-68.9) > .03
                    or re.search(r"</?script|href\s*=", xml, re.I)):
                raise ValueError(f"Check SVG alignment and resources on {name}")
            xml = re.sub(r'width="[^"]+mm" height="[^"]+mm" viewBox="[^"]+"',
                         f'width="{VIEW[2]}mm" height="{VIEW[3]}mm" viewBox="'
                         + " ".join(map(str, VIEW)) + '"', xml, count=1)
            if list(map(float, ElementTree.fromstring(xml).attrib["viewBox"].split())) != VIEW:
                raise ValueError(file)
            blocks.append(f'<script type="image/svg+xml" data-file="{file}">{xml}</script>')
    return "\n".join(blocks)


def overlay_data(source, parts, gfx):
    rev = json.loads((ROOT / "audit/rev06_comparison.json").read_text(encoding="utf-8"))["rev06"]
    if rev["board_sha256"] != REV06:
        raise ValueError("Incompatible simulation")
    nets = dict(re.findall(r'\(net (\d+) "([^"]+)"\)', source))
    plane = defaultdict(list)
    for net, layer in re.findall(r'\(zone \(net \d+\) \(net_name "([^"]+)"\) \(layer "(In\d+\.Cu)"\)', source):
        plane[layer].append(net)
    vias = {}
    dq = set()
    segments = defaultdict(set)
    for t in gfx:
        if t[0] not in {"segment", "via"}:
            continue
        net = nets[child(t, "net")[1]]
        if t[0] == "via":
            vias[xy(t, "at")] = net
        else:
            layer = child(t, "layer")[1]
            if net.startswith("DDR5_DQ"):
                dq.add(layer)
            for key in ("start", "end"):
                segments[net, xy(t, key)].add(layer)
    layers = []
    for layer in LAYERS:
        info = rev["dfm"]["layers"][layer]
        kind = "gnd" if plane[layer] == ["GND"] else "power" if plane[layer] else "signal"
        layers.append(dict(name=layer, kind=kind, net=" / ".join(plane[layer]), dq=layer in dq,
                           stack=layer in dq or kind == "gnd",
                           um=info["thickness_um"], copper=info["copper_pct"]))
    if Counter(l["kind"] for l in layers) != {"gnd": 6, "power": 4, "signal": 10}:
        raise ValueError("Unexpected stack")
    points, cards = [], []

    def mark(kind, pos, layer, label, zh, en, value=None):
        x, y = pos
        if layer not in LAYERS or not (0 <= x <= 167.65 and 0 <= y <= 68.9):
            raise ValueError((layer, pos))
        if value:
            cards.append(dict(index=len(points), net=label, value=value))
        points.append(dict(type=kind, x=round(x, 6), y=round(y, 6), layer=layer,
                           net=label, zh=zh, detail=en))

    grounds = [p for p, n in vias.items() if n == "GND"]
    distances = sorted((min(math.dist(p, g) for g in grounds), p, n)
                       for p, n in vias.items() if HS.fullmatch(n))
    ref = rev["si_summary"]["return_vias"]
    if len(distances) != ref["total"] or not math.isclose(distances[-1][0], ref["max_mm"]):
        raise ValueError("Return-via check mismatch")
    for i, (distance, pos, net) in enumerate(reversed(distances)):
        layer = min(segments[net, pos], key=LAYERS.index)
        mark("return_via", pos, layer, net,
             f"距最近地孔 {distance:.5f} mm。筛查半径 1.2 mm，仍需验证回流路径。",
             f"Nearest ground via {distance:.5f} mm. Screen radius 1.2 mm. Verify return continuity.",
             f"{distance:.3f} mm" if not i else None)

    with (FAB / "VIPPO_TABLE.csv").open(encoding="utf-8", newline="") as stream:
        contacts = {(float(r["X_mm"]), float(r["Y_down_mm"])): r["contacts"]
                    for r in csv.DictReader(stream) if r["backdrill_entry"]}
    with (FAB / "BACKDRILL_TABLE.csv").open(encoding="utf-8", newline="") as stream:
        for r in csv.DictReader(stream):
            pos = float(r["X_mm"]), float(r["Y_down_mm"])
            net, entry, layer = r["net"], r["entry_side"], r["retain_layer"]
            if vias[pos] != net:
                raise ValueError(r)
            pad = contacts.get(pos, "")
            depth = r["depth_from_mask_mm"]
            loss = rev["serial"]["QSFP2_RX1"]["IL_15p25GHz_dB"]
            featured = net == "QSFP2_RX1_N" and pos[0] < 50
            mark("vippo" if pad else "backdrill", pos, layer, net,
                 f"{entry} 面背钻至 {depth} mm，目标残桩 0.10 mm。"
                 + (f"核验盖帽 {pad}。" if pad else "")
                 + ("卡片为整对 15.25 GHz 模型插损。" if featured else ""),
                 f"Drill from {entry}, depth {depth} mm. Target stub 0.10 mm. "
                 + (f"Verify cap at {pad}. " if pad else "")
                 + ("Card shows modeled pair loss at 15.25 GHz." if featured else ""),
                 f"{loss:.4f} dB" if featured else None)

    for ref in ("U1", "U2", "U3", "U4", "U5"):
        u = parts[ref]
        if u["angle"] != 0 or u["layer"] != "Top":
            raise ValueError(f"Check {ref} pad transform")
        for pad in children(u["tree"], "pad"):
            net = child(pad, "net")[-1]
            if net not in {"VCCINT_0V85", "VDDQ_DDR5_1V1"}:
                continue
            ball = f"{ref}.{pad[1]}"
            core = net == "VCCINT_0V85"
            dc = rev["pi"]["DC" if core else "VDDQ"]
            value = f'{dc["drop_mV"][pad[1] if core else ball]:.3f} mV'
            a, b, _ = at(pad)
            conditions = f'85 °C · {dc["load_A"]} A · {value} / {dc["limit_mV"]} mV'
            mark("ir_drop" if core else "vddq", (u["x"]+a, u["y"]+b), "F.Cu", ball,
                 f"{conditions}。正线压降与预算，未计地回路与封装。",
                 f"{conditions}. Positive-rail drop vs budget. Excludes ground and package.",
                 value if ball == dc["worst_ball"] else None)
    for h in ("H1", "H2", "H3", "H4"):
        mark("mount", (parts[h]["x"], parts[h]["y"]), "F.Cu", h,
             "双面庭院直径 7 mm，全层禁布半径 3.53 mm。请按实选螺钉、垫圈和工具复核。",
             "7 mm courtyard on both sides. Check fastener and washer against the 3.53 mm keepout.")
    counts = Counter(p["type"] for p in points)
    if len(cards) != 4 or counts != dict(return_via=332, backdrill=46, vippo=56,
                                         ir_drop=67, vddq=238, mount=4):
        raise ValueError(counts)
    return dict(digest=REV06, production_ready=False, layers=layers, view=VIEW, cards=cards, points=points)


def viewer(source, parts, gfx):
    data = overlay_data(source, parts, gfx)
    html = (ROOT / "sim/layer_viewer.html.in").read_text(encoding="utf-8")
    html = adapt(html, [
        ("<title>", '<link rel="icon" href="data:,">\n<title>'),
        ('<div class="brand">', '<a class="brand" href="index.html" style="color:inherit;text-decoration:none">'),
        ("NOVA <b>AX16</b></div>", "NOVA <b>AX16</b></a>"),
        ("Copper X-Ray", "Rev 0.6 · Copper X-Ray"),
        ("REV 0.1 &nbsp; / &nbsp; A0", "REV 0.6 &nbsp; / &nbsp; FAB HOLD"),
        ("1.60 mm", "1.57 mm"), ("A0 ", "Rev 0.6 "),
        ("⚠ 审计缺陷叠加层|⚠ Audit Overlay", "审计热区|Review points"),
        ("DQ / DQS", "DQ + GND"),
        ("l.net==='VCCINT_0V85'", "l.net.includes(' / ')?'SPLIT':l.net==='VCCINT_0V85'"),
        ("const groups={"+html.split("const groups={")[1].split("};")[0], """const groups={
 return_via:['高速孔回流','Return via','#ff9981'],backdrill:['背钻','Backdrill','#9ac1ff'],
 vippo:['盘中孔 + 背钻','VIPPO + drill','#d5a0ff'],ir_drop:['核心压降','Core drop','#ffd265'],
 vddq:['VDDQ 压降','VDDQ drop','#50f2da'],mount:['紧固区','Fastener','#edb4bc']
"""),
        (html[html.index("function chinese("):html.index("function popup()")], ""),
        ("en?p.detail:chinese(p)", "en?p.detail:p.zh"),
        (html[html.index(" const more="):html.index("$('position').textContent")],
         " $('extra').textContent=p.net;"),
        ("g=groups[p.type],i=cards.findIndex(c=>c.index===picked);", "g=groups[p.type];"),
        ("@@DATA@@", payload(data)), ("@@SVGS@@", layer_svgs(source)),
    ])
    return html.encode("utf-8")


def model_files(check):
    """Use the same GLB for file://, online viewing and the download button."""
    mesh = (RELEASE / "mechanical/nova_ax16_20l_rev06.glb").read_bytes()
    audit = json.loads((ROOT / "audit/rev06_comparison.json").read_text(encoding="utf-8"))
    if hashlib.sha256(mesh).hexdigest() != audit["verification"]["GLB_validation"]["sha256"]:
        raise ValueError("GLB does not match the frozen assembly")
    page = "docs/viewer3d.html"
    path = "docs/models/nova_ax16_rev06.glb"
    html = (ROOT / page).read_text(encoding="utf-8")
    start = html.index('id="glb">') + len('id="glb">')
    end = html.index("</script>", start)
    if f'href="{path[5:]}"' not in html:
        raise ValueError("GLB download path mismatch")
    if check:
        if gzip.decompress(base64.b64decode(html[start:end], validate=True)) != mesh:
            raise ValueError("Embedded GLB mismatch")
        return {path: mesh}
    encoded = base64.b64encode(gzip.compress(mesh, compresslevel=9, mtime=0)).decode("ascii")
    return {path: mesh, page: (html[:start] + encoded + html[end:]).encode("utf-8")}


def release_files(check):
    """Check the frozen review ledger, then verify or package only its Rev 0.6 exports."""
    from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

    folder = ROOT / "releases"
    ledger = folder / "rev06/SHA256SUMS"
    archive = folder / "nova-ax16-20l-rev06-release.zip"
    sums = folder / "SHA256SUMS.txt"
    entries = [ledger]
    records = ledger.read_text(encoding="utf-8").splitlines()
    for line in records:
        digest, name = line.split("  ", 1)
        path = ROOT / name
        if (not path.resolve().is_relative_to(ROOT) or path.is_symlink()
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            sys.exit(f"Rev 0.6 ledger mismatch: {name}")
        if name.startswith("releases/rev06/"):
            entries.append(path)
    files = {p.relative_to(ROOT).as_posix(): p for p in sorted(entries)}
    if len(files) != len(entries) or set(entries) != {p for p in RELEASE.rglob("*") if p.is_file()}:
        sys.exit("ZIP inventory differs from the frozen Rev 0.6 release directory")
    if not check:
        with ZipFile(archive, "w") as z:
            for name, path in files.items():
                info = ZipInfo(name, (2026, 12, 16, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(archive) as z:
        if z.namelist() != list(files):
            sys.exit("Unexpected ZIP entries")
        for name, path in files.items():
            if z.read(name) != path.read_bytes():
                sys.exit(f"ZIP mismatch: {name}")
    # The repository CI runs sha256sum from the project root. Preserve the
    # earlier digest while normalizing the legacy basename to that same frame.
    line = f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  releases/{archive.name}"
    lines = sums.read_text(encoding="utf-8").splitlines() if sums.exists() else []
    retained = []
    for record in lines:
        digest, name = record.split("  ", 1)
        if name in {archive.name, "releases/" + archive.name}:
            continue
        if name == "nova-ax16-20l-rev05-release.zip":
            name = "releases/" + name
        retained.append(f"{digest}  {name}")
    if check:
        if lines != retained + [line]:
            sys.exit("Release checksum mismatch")
    else:
        sums.write_text("\n".join(retained + [line]) + "\n", encoding="utf-8")
    print(f"Verified {len(records)} ledger entries and {len(files)} ZIP members")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pcb", type=Path, default=DEFAULT, help="KiCad PCB (default Rev 0.6)")
    parser.add_argument("--viewer", action="store_true", help="also refresh copper SVGs (KiCad 10) and GLB")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="compare in memory and verify release without writing")
    mode.add_argument("--package", action="store_true", help="also rebuild the ZIP from the Rev 0.6 ledger")
    args = parser.parse_args()
    raw = args.pcb.read_bytes()
    rows = rows_from_pcb(raw)
    output = csv_bytes(HEADER, ([r[k] for k in HEADER] for r in rows))
    report = summary(args.pcb, raw, rows, output)
    outputs = {CSV.relative_to(ROOT).as_posix(): output}
    if report["board_sha256"] == REV06:
        source = raw.decode("utf-8")
        parts, gfx = assembly_geometry(source)
        outputs.update(review_files(rows, report, parts, gfx))
        if args.viewer or args.check:
            outputs.update(model_files(args.check))
        if args.viewer:
            outputs["docs/layer-viewer-rev06.html"] = viewer(source, parts, gfx)
        elif args.check:
            html = (ROOT / "docs/layer-viewer-rev06.html").read_text(encoding="utf-8")
            data = payload(overlay_data(source, parts, gfx))
            if f'id="audit">{data}</script>' not in html or html.count('type="image/svg+xml"') != 21:
                sys.exit("Rev 0.6 viewer data mismatch")
    elif args.viewer or args.package or args.check or args.pcb.resolve() == DEFAULT:
        sys.exit("Rev 0.6 PCB digest mismatch")
    encoded = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    outputs[SUMMARY.relative_to(ROOT).as_posix()] = encoded.encode("utf-8")
    for name, data in outputs.items():
        if args.check:
            if (ROOT / name).read_bytes() != data:
                sys.exit(f"Generated content mismatch: {name}")
        else:
            (ROOT / name).write_bytes(data)
        print(f"{name} • {len(data):,} bytes")
    if args.package or args.check:
        release_files(args.check)
    print(f'{report["board"]} — {report["placements"]} placements, {len(rows)} rows, FAB_HOLD')
    if report["status_placements"].get("UNMAPPED_REVIEW"):
        sys.exit("Unmapped parts retained in both outputs. Review before use.")


if __name__ == "__main__":
    main()
