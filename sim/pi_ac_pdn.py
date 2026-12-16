#!/usr/bin/env python3
"""Distributed, two-node 0.85 V PDN with placement-aware mounted MLCC branches.

Example components, not BOM claims. RLC equivalents reduced from Murata GRM
v79 small-signal SPICE models (25 C, 0 V bias). For each two-port ladder sum
the impedances of successive parallel RLC stages. Cs = -1/(w Im Z) at 10 kHz,
f0 = first Im Z zero, ESR = Re Z(f0), ESL = 1/((2*pi*f0)^2 Cs).
This reduction cannot reproduce the complete frequency-dependent behavior.
Use the full supplier models, measured converter and field extraction for signoff.
"""
import sys
sys.dont_write_bytecode = True
from collections import Counter, defaultdict
import re
import numpy as np
import shapely as sh
from scipy.constants import epsilon_0, mu_0, c
from scipy.optimize import brentq, minimize_scalar
from scipy.signal import find_peaks
from scipy.spatial import cKDTree
from dfm_copper_balance import (Board, CORE, DDR, BLUE, CYAN, AMBER, RED, DIM,
                                WHITE, MONO, BG, sheet, save, record)

LIBRARY = "https://www.murata.com/en-global/tool/data/spicedata/netlist-mlcc"
GRM_HASH = "dca681edf75f5e06c124d821632c3cb44e88cbd31d88504a0263754f3f960200"
# Reference part, dielectric, effective C (µF), ESR (mΩ), ESL (nH).
PARTS = {
    "47u_0805": ("GRM219R60J476ME44", "X5R", 31.932077, 3.05301, .87849),
    "10u_0805": ("GRM219R61E106KA12", "X5R", 5.542215, 4.97772, .63822),
    "100n_0402": ("GRM155R71C104KA88", "X7R", .094838, 20.73733, .36236),
    "220n_0402": ("GRM155R71A224KE01", "X7R", .125467, 23.27029, .35108),
    "1u_0402": ("GRM155R61E105KA12", "X5R", .505773, 14.41796, .33941),
}
REG_R_MOHM, REG_L_NH = .35, .85  # effective closed-loop source, not phase inductance
DELTA_V_MV, STEP_A = 25.5, 10.
ZT = DELTA_V_MV / STEP_A  # mΩ
PLATING = .02  # mm, assumed
LOCAL = ["100n_0402", "220n_0402", "1u_0402"]
BULK = ["47u_0805", "10u_0805"]


def verify_grm(blob):
    """Optional independent reduction from a user-supplied GRM v79 ZIP."""
    import hashlib
    import io
    import zipfile
    if hashlib.sha256(blob).hexdigest() != GRM_HASH:
        raise ValueError("Expected the GRM v79 archive identified in the metrics")
    with zipfile.ZipFile(io.BytesIO(blob)) as lib:
        for part, dielectric, *expected in PARTS.values():
            name, = (n for n in lib.namelist() if n.endswith("/"+part+".mod"))
            stages = defaultdict(list)
            for line in lib.read(name).decode("ascii", errors="replace").splitlines():
                if line.startswith(("R", "L", "C")):
                    element, a, b, magnitude = line.split()
                    stages[a, b].append((element[0], float(magnitude)))
            assert len(stages) == len({a for a, b in stages}) == len({b for a, b in stages})

            def impedance_at(f):
                jw = 2j*np.pi*f
                return sum(1/sum({"R": 1/v, "L": 1/(jw*v), "C": jw*v}[kind]
                                 for kind, v in group) for group in stages.values())

            f0 = brentq(lambda f: impedance_at(f).imag, 1e4, 1e9)
            cs = -1/(2*np.pi*1e4*impedance_at(1e4).imag)
            r = impedance_at(f0).real
            l = 1/((2*np.pi*f0)**2*cs)
            assert np.allclose([cs*1e6, r*1e3, l*1e9], expected, rtol=0,
                               atol=[5.1e-7, 5.1e-6, 5.1e-6])
            print(part, dielectric, f"{f0/1e6:.5f} MHz SRF")


def inventory(board):
    by_net = defaultdict(Counter)
    excluded, all_parts, sites = Counter(), Counter(), []
    full, nominal = {}, {}
    for ref, part in board.parts.items():
        if not ref.startswith("C"):
            continue
        kind = part.value
        match = re.fullmatch(r"(\d+)([unp])_(\d{4})(?:_PCIE_AC)?", kind)
        if not match:
            raise ValueError(kind)
        nominal[kind] = int(match[1]) * {"u": 1., "n": .001, "p": 1e-6}[match[2]]
        all_parts[kind] += 1
        nets = {p.net for p in part.pads}
        rail = nets - {"GND"}
        if "GND" in nets and len(rail) == 1 and next(iter(rail)) in (CORE, DDR, "+12V", "+3V3", "3V3_AUX"):
            net = next(iter(rail))
            by_net[net][kind] += 1
            if net == CORE:
                sites.append(part)
        elif "PCIE_AC" in kind:
            excluded["PCIe series coupling"] += 1
        elif any(n.startswith("BOOT") for n in nets):
            excluded["bootstrap"] += 1
        else:
            excluded["oscillator or other"] += 1
    for net, counts in by_net.items():
        total = sum(n*nominal[k] for k, n in counts.items())
        full[net] = dict(count=sum(counts.values()), values=counts, nominal_uF=round(total, 6))
    report = dict(capacitor_count=sum(all_parts.values()), all_values=all_parts, nominal_uF=nominal, by_rail=full,
                  decoupler_count=sum(c["count"] for c in full.values()), excluded=excluded,
                  core_decoupler_count=len(sites))
    assert report["capacitor_count"] == report["decoupler_count"] + sum(excluded.values())
    return report, sites


def model(board, sites):
    """Equivalent transmission line along board X, with open tails beyond each bank.

    Effective widths, return division, straight two-wire mounting loops and
    current path length are approximations. Project the neighboring GND fills
    through the intervening signal layers, ignoring signal shielding.
    """
    top = board.layers[0]
    thickness = list(board.cu.values())
    heights = np.cumsum([0.] + [d[0] + (thickness[i]+thickness[i+1])/2
                               for i, d in enumerate(board.dielectric)])
    h = dict(zip(board.layers, heights))
    power = board.plane("In3.Cu")
    overlap, capacitance, spacings = {}, 0., []
    for ref in ("In1.Cu", "In5.Cu"):
        i, j = sorted([board.layers.index("In3.Cu"), board.layers.index(ref)])
        area = power.intersection(board.plane(ref)).area
        gap = abs(h[ref]-h["In3.Cu"]) - (thickness[i]+thickness[j])/2
        spacings.append(gap)
        er = np.mean([s[1] for s in board.dielectric[i:j]])
        cap = epsilon_0*er*area*1e-6/(gap*1e-3)
        overlap[ref] = dict(area_mm2=area, gap_mm=gap, C_pF=cap*1e12)
        capacitance += cap
    trees = {}
    for rail in ("GND", CORE):
        vs = [v for v in board.vias if v.net == rail]
        trees[rail] = (cKDTree([v.pos for v in vs]), vs)
    groups = defaultdict(list)
    for part in sites:
        posts = {}
        for pad in part.pads:
            tree, vias = trees[pad.net]
            dist, idx = tree.query(pad.pos)
            assert dist < 1e-6, "Expected via-in-pad on the core capacitors"
            posts[pad.net] = vias[idx]
        side = part.layer
        pitch = np.linalg.norm(np.subtract(posts[CORE].pos, posts["GND"].pos))
        bore = posts[CORE].drill
        via_depth = abs(h[side]-h["In3.Cu"])
        ground_depth = abs(h[side]-h["In1.Cu" if side == top else "In5.Cu"])
        # Equivalent two-wire line (mean active length), plus straight barrel R.
        length = (via_depth+ground_depth)/2
        via_l = mu_0/np.pi * length*1e-3 * np.arccosh(pitch/bore)
        via_r = 2*length*1e-3/(5.8e7*np.pi*bore*PLATING*1e-6)
        local = board.u1_box.covers(sh.Point(part.pos))
        groups[(part.value, side, local)].append((part.pos, via_l*1e9, via_r*1e3, pitch))
    mounted = {}
    for (kind, side, local), entries in groups.items():
        pos, ls, rs, pitches = zip(*entries)
        assert kind not in mounted and kind in PARTS and local == (kind in LOCAL)
        assert np.ptp(ls) < 1e-8 and np.ptp(rs) < 1e-8
        mounted[kind] = dict(count=len(entries), layer=side, node="U1" if local else "VRM",
                             via_pair_nH=np.mean(ls), via_pair_mohm=np.mean(rs),
                             pitch_mm=np.mean(pitches), centroid_mm=np.mean(pos, axis=0).tolist())
    local_xy = [p.pos for p in sites if p.value in LOCAL]
    bulk_xy = [p.pos for p in sites if p.value in BULK]
    xmin, _, xmax, _ = power.bounds
    span = xmax - xmin
    u1_x, vrm_x = [float(np.mean(positions, axis=0)[0]) for positions in (local_xy, bulk_xy)]
    fractions = np.diff([xmin, u1_x, vrm_x, xmax])/span
    assert np.all(fractions > 0) and np.isclose(fractions.sum(), 1)
    width = np.mean([o["area_mm2"] for o in overlap.values()])/span
    squares = span/width
    # First-order sheet and return estimates, two parallel ground paths.
    plane_r = (1/board.cu["In3.Cu"] + 1/(board.cu["In1.Cu"]+board.cu["In5.Cu"]))*1e3/5.8e7*squares
    plane_l = mu_0*squares*1e-3/sum(1/d for d in spacings)
    flimit = c/((xmax-xmin)*1e-3*10*np.sqrt(er))
    return dict(mounted=mounted, overlap=overlap, plane_C_pF=capacitance*1e12,
                plane_L_nH=plane_l*1e9, plane_R_mohm=plane_r*1e3, tan_delta=board.dielectric[2][2],
                assumed_barrel_plating_mm=PLATING, path_length_mm=vrm_x-u1_x, effective_width_mm=width,
                span_mm=span, sections=fractions.tolist(), plane_thickness_mm=board.cu["In3.Cu"],
                lambda_over_10_Hz=flimit, reg_R_mohm=REG_R_MOHM, reg_L_nH=REG_L_NH)


def branches(freq, params):
    w = 2*np.pi*np.asarray(freq)
    jw = 1j*w
    # Uniform equivalent line. Use the finite-thickness slab resistance
    # multiplier for copper and keep the external inductance separate.
    shunt = (jw+w*params["tan_delta"]) * params["plane_C_pF"]*1e-12
    skin = (1+1j) * params["plane_thickness_mm"]*1e-3 * np.sqrt(w*mu_0*5.8e7/2)
    series = params["plane_R_mohm"]*1e-3*(skin/np.tanh(skin)).real + jw*params["plane_L_nH"]*1e-9
    y0 = np.sqrt(shunt/series)
    gamma_l = np.sqrt(series*shunt)
    left, center, right = [np.tanh(gamma_l*part) for part in params["sections"]]
    y_source = 1/(params["reg_R_mohm"]*1e-3 + jw*params["reg_L_nH"]*1e-9) + y0*right
    y = {}
    for kind, (_, _, uF, r, l) in PARTS.items():
        mount = params["mounted"].get(kind, params["mounted"][LOCAL[0]])
        y[kind] = 1/((r+mount["via_pair_mohm"])*1e-3 + jw*(l+mount["via_pair_nH"])*1e-9
                     + 1/(jw*uF*1e-6))
    bulk = sum(params["mounted"][k]["count"]*y[k] for k in BULK)
    termination = y_source + bulk
    feed = y0*(termination+y0*center)/(y0+termination*center) + y0*left
    return feed, [y[k] for k in LOCAL]


def impedance(bank, mix):
    feed, y = bank
    return 1000/abs(feed+sum(n*yi for n, yi in zip(mix, y)))


def optimize(params):
    # Keep all footprints and bulk positions. Minimize the largest pre-cavity
    # impedance up to 30 MHz with at least one local bypass of each original kind.
    original = tuple(params["mounted"].get(k, {}).get("count", 0) for k in LOCAL)
    n = sum(original)
    freq = np.geomspace(1e4, 30e6, 3001)
    bank = branches(freq, params)
    candidates = [(a, b, n-a-b) for a in range(1, n) for b in range(1, n-a+1)]
    def score(mix):
        return float(impedance(bank, mix).max())
    best = min(candidates, key=score)
    return original, best, dict(candidate_count=len(candidates), objective="Minimize maximum |Z| at 10 kHz to 30 MHz over 3001 log samples. Preserve 80 bulk and 17 local sites. Keep >=1 of each original 0402 value.",
                                before_max_mohm=score(original), after_max_mohm=score(best),
                                reduction_pct=100*(1-score(best)/score(original)))


def extrema(freq, z, params, mix):
    def extremum(i, sign):
        def obj(log_f):
            return sign*impedance(branches(np.exp(log_f), params), mix)
        opt = minimize_scalar(obj, bounds=np.log(freq[[i-1, i+1]]), method="bounded",
                              options={"xatol": 1e-12})
        assert opt.success
        return dict(frequency_Hz=float(np.exp(opt.x)), impedance_mohm=float(sign*opt.fun))
    peaks = [extremum(i, -1) for i in find_peaks(z)[0]]
    valleys = [extremum(i, 1) for i in find_peaks(-z)[0]]
    ends = [dict(frequency_Hz=float(freq[i]), impedance_mohm=float(z[i])) for i in (0,-1)]
    peak = max(peaks+ends, key=lambda x: x["impedance_mohm"])
    return dict(local_0402_mix=dict(zip(LOCAL, mix)), peaks=peaks, valleys=valleys, band_max=peak,
                antiresonance_max=max(peaks, key=lambda x: x["impedance_mohm"]),
                log_band_fraction_above_target=float(np.mean(z>ZT)))


def analyze(board):
    counts, sites = inventory(board)
    parameters = model(board, sites)
    before, after, selection = optimize(parameters)
    freq = np.geomspace(1e4, 1e9, 30001)
    bank = branches(freq, parameters)
    curves = [impedance(bank, mix) for mix in (before, after)]
    assert np.isfinite(curves).all()
    result = dict(inventory=counts, core_net=CORE, model=parameters,
                  frequency_Hz=[1e4, 1e9], samples=len(freq),
                  assumed_delta_mV=DELTA_V_MV, assumed_step_A=STEP_A, target_mohm=ZT,
                  reference_models={k: dict(part=v[0], dielectric=v[1], effective_uF=v[2],
                                            ESR_mohm=v[3], ESL_nH=v[4]) for k, v in PARTS.items()},
                  source=LIBRARY, grm_v79_archive_sha256=GRM_HASH,
                  model_basis="Murata GRM v79 SPICE at 0 V and 25 C. Series C from 10 kHz reactance. ESR at first series resonance. ESL matches that resonance. No vendor MPN specified on board.",
                  limitations="Estimated one-dimensional transmission line with two adjacent GND projections, mean via-pair length and assumed regulator RL. Neglects bias, shared vias, return discontinuities, package, die, transverse cavity modes and lateral spreading. Features above board length = lambda/10 are especially sensitive to the 1D assumption.",
                  optimization=selection,
                  before=extrema(freq, curves[0], parameters, before),
                  after=extrema(freq, curves[1], parameters, after))
    return result, freq, curves


def plot(r, f, curves):
    stats = r["inventory"]
    fig = sheet("02    /    AC POWER", "Core impedance and the local capacitor mix",
                f"0.85 V at U1    /    {stats['capacitor_count']} capacitors    /    {stats['decoupler_count']} rail bypasses    /    "
                f"{stats['core_decoupler_count']} on VCCINT    /    {r['model']['plane_C_pF']/1000:.2f} nF plane estimate")
    fig.text(.046, .758, "01   Full band   /   |Z| in mΩ", size=15, weight="bold")
    for x, col, txt in ((.337, BLUE, "Before"), (.411, CYAN, "After"), (.483, RED, "Target  2.55 mΩ")):
        fig.text(x, .76, txt, color=col, weight="bold", size=12)
    full = fig.add_axes([.08, .476, .523, .252])
    zoom = fig.add_axes([.08, .135, .523, .216])
    for ax in (full, zoom):
        ax.grid(axis="both")
        ax.axhline(ZT, color=RED, lw=1.65, ls="--")
        for i, (key, col, z) in enumerate(zip(("before", "after"), (BLUE, CYAN), curves)):
            ax.plot(f*1e-6, z, color=col, lw=2.5 if i==0 else 1.8, ls="-" if i==0 else (0, (5, 2)))
            for field, marker in (("peaks", "^"), ("valleys", "v")):
                for e in r[key][field]:
                    ax.scatter(e["frequency_Hz"]*1e-6, e["impedance_mohm"], marker=marker,
                               s=68 if i==0 else 28, facecolors=col, edgecolors=BG, lw=.65, zorder=5)
        ax.tick_params(labelsize=10, length=0, pad=6)
    full.set(xscale="log", yscale="log", xlim=(.01, 1000), ylim=(.87, 3600))
    full.set_xticks([.01, .1, 1, 10, 100, 1000], ["10 kHz", "100 kHz", "1 MHz", "10 MHz", "100 MHz", "1 GHz"])
    full.set_yticks([1, 10, 100, 1000], ["1", "10", "100", "1,000"])
    full.axvspan(r["model"]["lambda_over_10_Hz"]*1e-6, 1000, color=AMBER, alpha=.075)
    full.text(.032, .835, "Z target   =   25.5 mV / 10 A", color=RED,
              transform=full.transAxes, weight="bold", size=12)
    full.text(.032, .687, f"Shading above {r['model']['lambda_over_10_Hz']/1e6:.0f} MHz flags model uncertainty.", color=DIM,
              transform=full.transAxes, size=10.5)
    fig.text(.045, .386, "02   Local resonances   /   |Z| in mΩ", size=15, weight="bold")
    fig.text(.603, .386, "FREQUENCY   /   MHz", ha="right", color=DIM, family=MONO)
    zoom.set(xlim=(1, 30), ylim=(0, 13), xticks=[1, 5, 10, 15, 20, 25, 30], yticks=[0, 3, 6, 9, 12])
    zoom.text(.56, .876, "0402 sites at U1", transform=zoom.transAxes, color=WHITE,
              size=12, weight="bold")
    zoom.text(.56, .73, "100 nF     /     220 nF     /     1 µF", transform=zoom.transAxes, color=DIM)
    for i, (key, col) in enumerate((("before", BLUE), ("after", CYAN))):
        counts = r[key]["local_0402_mix"]
        label = "       ".join(f"{counts[k]:2d}" for k in LOCAL)
        zoom.text(.57, .586-i*.133, label, color=col, transform=zoom.transAxes,
                  family=MONO, size=12, weight="bold")
    fig.text(.642, .758, "03   Peaks ▲ and valleys ▼", size=15, weight="bold")
    fig.text(.644, .707, "BEFORE   MHz  /  mΩ", family=MONO, color=BLUE, size=11, weight="bold")
    fig.text(.813, .707, "AFTER    MHz  /  mΩ", family=MONO, color=CYAN, size=11, weight="bold")
    for i, (key, col) in enumerate((("before", BLUE), ("after", CYAN))):
        series = sorted([(e["frequency_Hz"]/1e6, e["impedance_mohm"], symbol)
                         for k, symbol in (("peaks", "▲"), ("valleys", "▼")) for e in r[key][k]])
        for j, (mhz, z, symbol) in enumerate(series):
            x, y = .644+i*.169, .662-j*.034
            fig.text(x, y, symbol, color=col, size=10)
            fig.text(x+.017, y, f"{mhz:7.3f}  {z:7.2f}", family=MONO, size=11, color=WHITE)
    opt = r["optimization"]
    fig.text(.645, .289, f"{opt['reduction_pct']:.1f}% lower maximum", size=20, color=CYAN, weight="bold")
    fig.text(.645, .246, f"{opt['before_max_mohm']:.2f} → {opt['after_max_mohm']:.2f} mΩ    /    10 kHz to 30 MHz",
             weight="bold", size=12)
    fig.text(.645, .195, f"{opt['candidate_count']} mixes tested on the same 17 local sites.", color=DIM)
    fig.text(.645, .155, "40 × 47 µF and 40 × 10 µF stay at the VRM.", color=DIM)
    fig.text(.645, .102, "The optimized mix still exceeds target.", weight="bold", color=AMBER, size=12)
    save(fig, "pi_ac_pdn_impedance.png",
         "Murata GRM equivalents at 0 V bias with a 1D plane and assumed regulator. High-frequency peaks need 3D extraction and package data.")


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-grm", type=Path, help="verify equivalents against a local Murata GRM v79 ZIP")
    args = parser.parse_args()
    if args.check_grm:
        verify_grm(args.check_grm.read_bytes())
    result, frequencies, curves = analyze(Board())
    plot(result, frequencies, curves)
    record("ac_pdn", result)
    print(result["inventory"], result["optimization"], result["before"]["band_max"], sep="\n")
