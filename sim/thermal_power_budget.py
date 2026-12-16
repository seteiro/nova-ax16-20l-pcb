#!/usr/bin/env python3
"""PCIe slot and auxiliary-input envelopes plus a lumped heatsink sensitivity study.

CEM 3.0 table 4-1 and section 4.2 for the configured slot, Intel ATX12VO
section 3 for a 2x4 auxiliary connection. No claim of card or cable compliance.
The 60 A labels are arithmetic maxima only. All theta, load, allocation,
efficiency and temperature-limit assumptions are explicit below.
"""
import sys
sys.dont_write_bytecode = True
from collections import Counter
import re
import numpy as np
from dfm_copper_balance import (Board, CYAN, BLUE, AMBER, RED, DIM, WHITE, GRID,
                                MONO, sheet, save, record)
from pi_ir_drop_fem import RAILS

SLOT_W, SLOT_12_A, SLOT_33_A = 75., 5.5, 3.
AUX_8_W = 150.
EFF, OTHER_33_W = .90, 8.
AMBIENT, LIMIT = 45., 100.
JC, TIM, HS400, EXPONENT = .12, .06, .46, .65
FLOW = [200, 400, 600]
CEM = "https://forums.developer.nvidia.com/uploads/short-url/4ERQj5sznwwmtCOkHFKBSFeAuko.pdf#page=44"
ATX = "https://cdrdv2-public.intel.com/613768/613768_2.11.pdf#page=25"


def audit(board):
    connectors = {r: dict(value=p.value, xy_mm=p.pos, power_pads=dict(Counter(
        pad.net for pad in p.pads if pad.net in ("+12V", "+3V3", "GND"))))
        for r, p in board.parts.items() if r.startswith("J") and any(x.net == "+12V" for x in p.pads)}
    slot, = [r for r in connectors if "CEM" in connectors[r]["value"]]
    aux, = [r for r in connectors if "AUX_8P" in connectors[r]["value"]]
    assert connectors[aux]["power_pads"] == {"+12V": 3, "GND": 5}
    stages = {r: int(re.search(r"DrMOS_(\d+)A", p.value)[1]) for r, p in board.parts.items()
              if p.value.startswith("DrMOS_")}
    _, vcore, icore = RAILS["In3.Cu"]
    _, vddq, iddr = RAILS["In7.Cu"]
    core_example = vcore*icore
    stage_max = sum(stages.values())*vcore
    ddr_in = vddq*iddr/EFF
    assert OTHER_33_W <= 3.3*SLOT_33_A
    required = stage_max/EFF + ddr_in + OTHER_33_W
    budgets = {}
    for name, extra in (("slot_only", 0.), ("slot_plus_8pin", AUX_8_W)):
        # Upper bound assumes ideal allocation. Common net does not enforce it.
        avail_12 = min(SLOT_W - OTHER_33_W, 12*SLOT_12_A) + extra
        core_max = (avail_12 - ddr_in) * EFF
        budgets[name] = dict(total_input_limit_W=SLOT_W+extra, usable_12V_W=avail_12,
                             optimistic_core_output_W=core_max, optimistic_core_current_A=core_max/vcore,
                             input_shortfall_at_stage_max_W=max(0., required-SLOT_W-extra),
                             output_shortfall_at_stage_max_W=max(0., stage_max-core_max))
    thermal = []
    for flow in FLOW:
        hs = HS400*(400/flow)**EXPONENT
        theta = JC + TIM + hs
        thermal_limit = (LIMIT-AMBIENT)/theta
        thermal.append(dict(airflow_LFM=flow, theta_HS_C_W=hs, theta_total_C_W=theta,
                            core_W_at_assumed_limit=thermal_limit,
                            Tj_C_at_example=AMBIENT+core_example*theta,
                            Tj_C_at_stage_max_extrapolated=AMBIENT+stage_max*theta,
                            joint_limit_W={k: min(thermal_limit, v["optimistic_core_output_W"])
                                           for k, v in budgets.items()}))
    case_12 = core_example/EFF + ddr_in
    result = dict(
        input_connectors=connectors, slot_ref=slot, aux_8pin_ref=aux, shared_12V_net=True,
        aux_warning="J1 and J5 share +12V. Verify source isolation, current sharing, pinout, sense logic, cable and backfeed before use. Auxiliary budget assumes a valid 150 W supply and controlled allocation.",
        slot_configured_W=SLOT_W, initial_x16_W=25, slot_12V_max_A=SLOT_12_A, slot_3V3_max_A=SLOT_33_A,
        slot_nominal_12V_max_W=12*SLOT_12_A, assumed_8pin_W=AUX_8_W,
        references=[CEM, ATX], drmos_nameplate_A=stages, phase_count=len(stages),
        theoretical_current_A=sum(stages.values()), core_voltage_V=vcore,
        theoretical_stage_output_W=stage_max, required_input_at_stage_max_W=required,
        assumed_efficiency=EFF, assumed_3V3_load_W=OTHER_33_W, assumed_vddq_input_W=ddr_in,
        budgets=budgets, example=dict(core_output_W=core_example, input_W=case_12+OTHER_33_W,
                                      input_12V_A=case_12/12, slot_12V_excess_W=case_12-12*SLOT_12_A),
        ambient_C=AMBIENT, assumed_Tj_limit_C=LIMIT, theta_JC_C_W=JC, theta_TIM_C_W=TIM,
        theta_HS_400_C_W=HS400, airflow_exponent=EXPONENT, junction=thermal,
        limitations="Illustrative steady state only. Treat core output as heat in U1. Ignore distribution drop, other die rails, mutual heating, airflow bypass and leakage feedback. No measured heatsink or ASIC data. The 204 W extrapolation is not a qualified operating point.")
    x, y = board.parts["U1"].pos
    hotspots = [dict(x=x, y=y, layer="F.Cu", type="thermal", severity="high",
                     detail=f"U1 at 45 °C inlet and 200 LFM reaches the assumed 100 °C limit at {thermal[0]['core_W_at_assumed_limit']:.1f} W in the illustrative model."),
                dict(x=board.parts[aux].pos[0], y=board.parts[aux].pos[1], layer="F.Cu",
                     type="power_budget", severity="high",
                     detail=f"{aux} 8-pin and {slot} share +12V. Validate sharing, sense wiring and backfeed. {required:.1f} W modeled input at the phase-label sum.")]
    return result, hotspots


def plot(r):
    budgets = r["budgets"]
    only, both = [b["optimistic_core_output_W"] for b in budgets.values()]
    full = r["theoretical_stage_output_W"]
    fig = sheet("04    /    THERMAL", "What the slot and airflow can support",
                f"{r['slot_ref']} x16 edge    +    {r['aux_8pin_ref']} 8-pin present    /    Shared +12 V net    /    "
                f"{len(r['drmos_nameplate_A'])} × 60 A at 0.85 V gives {full:.0f} W of theoretical converter output")
    fig.text(.045, .752, "01    Junction temperature   /   °C", weight="bold", size=16)
    fig.text(.592, .752, "45 °C INLET", ha="right", color=CYAN, family=MONO, size=12)
    ax = fig.add_axes([.082, .234, .51, .471])
    ax.set(xlim=(0, 210), ylim=(40, 246), xticks=np.arange(0, 201, 25), yticks=np.arange(40, 241, 40))
    ax.set_xlabel("Assumed heat dissipated in U1   /   W", labelpad=9)
    ax.grid()
    ax.axhspan(LIMIT, 240, color=RED, alpha=.048)
    ax.axvspan(0, only, color=CYAN, alpha=.055)
    ax.axvline(only, color=WHITE, lw=1.2, ls=":")
    ax.text(only-3, 228, f"{only:.1f} W", color=WHITE, ha="right", weight="bold")
    ax.text(only-3, 216, "Slot ceiling¹", color=DIM, ha="right", size=10)
    ax.axhline(LIMIT, color=RED, ls="--", lw=1.45)
    ax.text(4, LIMIT+6, "100 °C screen", color=RED, size=10, weight="bold")
    for item, col in zip(r["junction"], (AMBER, BLUE, CYAN)):
        flow = item["airflow_LFM"]
        theta = item["theta_total_C_W"]
        max_w = item["core_W_at_assumed_limit"]
        ax.plot([0, max_w], [AMBIENT, LIMIT], color=col, lw=2.6)
        ax.plot([max_w, full], [LIMIT, AMBIENT+full*theta], color=col, lw=1.85, ls=(0, (4, 2)))
        ax.scatter(max_w, LIMIT, color=col, s=62, zorder=5, edgecolors="#0e1d30")
        ax.text(202, AMBIENT+full*theta+(-20 if flow == 600 else 5), f"{flow} LFM", ha="right", color=col, weight="bold")
    fig.text(.045, .136, "At 100 °C", size=12, weight="bold")
    for i, (item, col) in enumerate(zip(r["junction"], (AMBER, BLUE, CYAN))):
        fig.text(.141+i*.155, .136, f"{item['airflow_LFM']} LFM   {item['core_W_at_assumed_limit']:.1f} W",
                 color=col, weight="bold", size=11.7)
    fig.text(.045, .093, "θJC + θTIM = 0.18 °C/W     •     θHS = 0.46 × (400 / LFM)⁰·⁶⁵ °C/W     •     Dashed lines extrapolate.", color=DIM)
    fig.text(.635, .752, "02    Input power   /   W", weight="bold", size=16)
    bx = fig.add_axes([.636, .477, .316, .23])
    bx.set(xticks=[], yticks=[], xlim=(0, 285), ylim=(-.5, 2.57))
    for spine in bx.spines.values():
        spine.set_visible(False)
    required = r["required_input_at_stage_max_W"]
    for i, (label, w, c) in enumerate([("Configured x16 slot", SLOT_W, BLUE),
                                        ("Slot + 8-pin ceiling¹", SLOT_W+AUX_8_W, CYAN),
                                        (f"Input for {full:.0f} W core¹", required, RED)]):
        pos = 2-i
        bx.text(8, pos+.2, label, color=WHITE, weight="bold")
        bx.text(275, pos+.2, f"{w:g} W" if i < 2 else f"{w:.1f} W", color=c, ha="right", weight="bold")
        bx.barh(pos-.17, 269, left=8, color=GRID, height=.25)
        bx.barh(pos-.17, w, left=8, color=c, height=.25)
    fig.text(.635, .414, f"{required-SLOT_W-AUX_8_W:.1f} W input deficit", color=RED,
             fontsize=20, weight="bold")
    fig.text(.635, .366, "Even with J5 at its assumed 150 W allocation,", color=DIM, size=12)
    fig.text(.635, .328, f"core output tops out at {both:.1f} W before plane loss.", color=DIM, size=12)
    fig.text(.635, .249, "The 12 V rail binds first", size=16, weight="bold")
    fig.text(.635, .201, "5.5 A gives 66 W from the slot at nominal 12 V.", size=11.5, color=DIM)
    fig.text(.635, .161, f"A {r['example']['core_output_W']:.0f} W core needs {r['example']['input_12V_A']:.2f} A with VDDQ included.", size=11.5, color=DIM)
    fig.text(.635, .095, "Review J1 / J5 sharing and backfeed.", size=12.5, color=AMBER, weight="bold")
    save(fig, "thermal_pcie75w_audit.png",
         "¹ Assumed 90% conversion, 8.8 W VDDQ output, 8 W on 3.3 V and ideal input allocation. Thermal resistance and the junction limit are illustrative.")


if __name__ == "__main__":
    result, alerts = audit(Board())
    plot(result)
    record("thermal", result, alerts)
    print(result["input_connectors"], result["budgets"], result["junction"], sep="\n")
