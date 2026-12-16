#!/usr/bin/env python3
"""Audit actual KiCad ground fills and via neighbours.

Run either SI entry point to refresh the complete JSON and figures from the
same board in one pass. No stale partial report is reused.
"""
import sys
sys.dont_write_bytecode = True
from collections import Counter
import math

from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from scipy.spatial import cKDTree

from si_channel_audit import (BG, BLUE, FIRE, GOLD, ICE, SUB, TEXT, canvas, hot,
                              main, np, save, sh, summary)

LIMIT = 1.2



def return_corridor(board, t, plane, disks, bga_index):
    """Test plane continuity under the wider return-current footprint.

    A finite width proxy only. Keep this separate from direct centreline
    crossings. Drop the launch portion before expanding the remaining trace.
    """
    h = abs(board.z[t.layer]-board.z[plane])-(board.t[t.layer]+board.t[plane])/2
    radius = t.w/2+3*h
    if not len(bga_index.query(t.line, predicate="dwithin", distance=radius)):
        return
    trace = t.line.difference(disks) if disks is not None else t.line
    if trace.is_empty:
        return
    swath = trace.buffer(radius, cap_style="flat")
    holes = board.plane[plane]
    for j in sorted(bga_index.query(swath, predicate="intersects")):
        clip = swath.intersection(bga_index.geometries[j])
        for i in sorted(holes.tree.query(clip, predicate="intersects")):
            void = clip.intersection(holes.holes[i])
            if disks is not None:
                void = void.difference(disks)
            for region in sh.get_parts(void):
                if region.area > 1e-6:
                    yield list(board.bga)[j], region


def scan(board):
    ground = [v.xy for v in board.vias["GND"]]
    nearest = cKDTree(ground)
    drill = cKDTree([v.xy for net, vias in board.vias.items() if net != "GND" for v in vias])
    issues, neighbours, cuts, launches = [], [], [], {}
    for v in board.high_vias:
        d, idx = nearest.query(v.xy)
        x, y = v.xy
        near = ground[idx]
        d = math.dist(near, v.xy)
        adjacent = [board.ref[k] for k in v.contacts]
        far = d > LIMIT+1e-9
        neighbours.append(dict(net=v.net, x=x, y=y, layers=v.contacts, planes=adjacent,
                               gnd_xy=near, distance_mm=d, beyond_limit=far))
        if far:
            issues.append(hot(sh.Point(x, y), v.contacts[-1], "return_via", "high" if d > 2 else "warning",
                              f"{v.net}  {' to '.join(v.contacts)}, closest GND via {d:.3f} mm "
                              f"at ({near[0]:.3f}, {near[1]:.3f})"))
        # Do not classify the signal's own round antipad as a gap beyond launch.
        # 5 um covers KiCad polygon discretization on this 0.46 mm radius.
        launches.setdefault(v.net, []).append(sh.Point(x, y).buffer(v.pad/2+board.clearance+.005, quad_segs=32))
    launches = {n: sh.union_all(disks) for n, disks in launches.items()}
    by_layer = {k: dict(plane=p, segments=0, length_mm=0., uncovered_mm=0., outside_launch_mm=0.,
                        affected_segments=0) for k, p in board.ref.items()}
    bga_index = sh.STRtree(list(board.bga.values()))
    corridor, bga_launch = [], []
    for t in board.high_tracks:
        r = by_layer[t.layer]
        plane = r["plane"]
        r["segments"] += 1
        r["length_mm"] += t.mm
        for ref, region in return_corridor(board, t, plane, launches.get(t.net), bga_index):
            pt = region.representative_point()
            count = len(drill.query_ball_point((pt.x,pt.y), 1.6))
            corridor.append(dict(net=t.net,layer=t.layer,plane=plane,ref=ref,x=pt.x,y=pt.y,
                                 area_mm2=region.area,non_gnd_vias_1p6mm=count))
            if count >= 3:
                issues.append(hot(pt, t.layer, "bga_corridor", "warning" if region.area >= .01 else "info",
                                  f"{ref} {t.net} return corridor, {region.area:.4f} mm² missing on {plane}, "
                                  f"{count} nearby non-GND vias"))
        hit = False
        for gap in board.plane[plane].gaps(t.line):
            r["uncovered_mm"] += gap.length
            for j in bga_index.query(gap, predicate="intersects"):
                start = gap.centroid
                bga_launch.append(dict(net=t.net,layer=t.layer,plane=plane,ref=list(board.bga)[j],
                                       x=start.x,y=start.y,length_mm=gap.length))
            if t.net in launches:
                gap = gap.difference(launches[t.net])
            for part in sh.get_parts(gap):
                if part.length < 1e-6:
                    continue
                hit = True
                r["outside_launch_mm"] += part.length
                centre = part.centroid
                count = len(drill.query_ball_point((centre.x,centre.y), 1.6))
                ref = next((k for k, box in board.bga.items() if box.intersects(part)), None)
                dense = bool(ref and count >= 3)
                kind = "bga_void" if ref else "plane_void"
                if not ref and centre.y > 62.59:
                    kind = "edge_finger"
                cuts.append(dict(net=t.net, layer=t.layer, plane=plane, type=kind, bga=ref,
                                 non_gnd_vias_1p6mm=count, dense=dense,
                                 start=part.coords[0], end=part.coords[-1], length_mm=part.length))
                sev = "high" if dense and part.length >= .5 else ("info" if kind=="edge_finger" else "warning")
                detail = f"{t.net} over {part.length:.3f} mm gap in {plane}"
                if ref:
                    detail += f", {ref} with {count} non-GND vias within 1.6 mm"
                issues.append(hot(centre, t.layer, kind, sev, detail))
        r["affected_segments"] += int(hit)
    issues.sort(key=lambda h: ["high","warning","info"].index(h["severity"]))
    counts = dict(Counter(h["type"] for h in issues))
    assert sum(r["segments"] for r in by_layer.values()) == len(board.high_tracks)
    groups = {}
    for name, prefixes in [("pcie", ("PCIE_",)), ("qsfp28", ("QSFP",)),
                           ("ddr5_dq_dqs_ca", ("DDR5_DQ", "DDR5_CA")),
                           ("primary_buses", ("PCIE_", "QSFP", "DDR5_DQ", "DDR5_CA"))]:
        vs = [v for v in neighbours if v["net"].startswith(prefixes)]
        groups[name] = dict(segments=sum(t.net.startswith(prefixes) for t in board.high_tracks),
                            vias=len(vs), beyond_limit=sum(v["beyond_limit"] for v in vs),
                            distance_mm=summary([v["distance_mm"] for v in vs]))
    results = dict(method="2D trace centreline against saved adjacent GND filled polygons including holes. "
                          "Own signal launch disks of radius pad/2 + zone clearance + 5 um excluded from markers. "
                          "Each remaining interval is a separate marker. BGA envelopes from ball centres plus "
                          "half pitch. Dense when >=3 non-GND vias within 1.6 mm. All BGA intervals retained. "
                          "Nearest through GND via measured centre to centre, independent of reference changes. "
                          "BGA corridor checks trace half-width + 3 dielectric heights on each side, "
                          "flat ends, after launch trimming. Regions over 1 square um retained. "
                          "Dense corridor markers are proximity only. Geometry screening, not current density or DRC.",
                   scope="PCIe data, coupled AC segments and reference clock, QSFP28 lanes, all DDR5 nets "
                         "including CK and control, REF125M and REF156M25.",
                   gnd_planes=board.gnd, gnd_area_mm2={k:board.plane[k].area for k in board.gnd},
                   limit_mm=LIMIT, counts=counts, by_group=groups, by_layer=by_layer, vias=neighbours, voids=cuts,
                   reference_change_vias=sum(v["planes"][0]!=v["planes"][1] for v in neighbours),
                   reference_change_beyond_limit=sum(v["planes"][0]!=v["planes"][1] and
                                                     v["beyond_limit"] for v in neighbours),
                   bga_raw_intervals=bga_launch, bga_corridor_regions=corridor,
                   dense_bga_intervals=sum(c["dense"] for c in cuts),
                   via_distance_mm=summary([v["distance_mm"] for v in neighbours]),
                   worst_via=max(neighbours, key=lambda v:v["distance_mm"]),
                   longest_bga_gap=max((c for c in cuts if c["bga"]),key=lambda c:c["length_mm"], default=None))
    return results, issues


def map_figure(b, report):
    rows = report["vias"]
    flagged = report["counts"]["return_via"]
    worst = report["worst_via"]
    gaps = report["bga_corridor_regions"]
    fig = canvas(4, "Return paths   /   Ground via distance",
                 f"{len(b.high_tracks):,} high-speed segments    /    {len(rows)} transitions    /    "
                 f"{len(b.vias['GND']):,} ground vias    /    six adjacent GND fills",
                 "BGA proximity uses trace half-width + 3 dielectric heights. The wide corridor is a screening assumption. Own launch clearances are excluded.")
    ax = fig.add_axes([.061,.26,.638,.511])
    inset = fig.add_axes([.731,.137,.212,.332])
    ax.set(xlim=(-1,169),ylim=(71,-1),xlabel="Board X (mm)",ylabel="Board Y (mm)")
    ax.set_aspect("equal")
    ax.add_collection(LineCollection(b.edges,colors=SUB,lw=1.1))
    routes = [[tr.a,tr.b] for tr in b.high_tracks]
    ax.add_collection(LineCollection(routes, color=BLUE, lw=.38, alpha=.38))
    ax.scatter(*zip(*(v.xy for v in b.vias["GND"])),color=SUB,s=1.4,alpha=.45)
    ax.add_collection(LineCollection([(q["start"],q["end"]) for q in report["voids"]], color=GOLD,lw=1.1))
    palette = LinearSegmentedColormap.from_list("stitch",[(0,ICE),(.263,ICE),(.267,GOLD),(.63,FIRE),(1,"#ff396e")])
    order = sorted(rows,key=lambda r:r["distance_mm"])
    dots = ax.scatter([r["x"] for r in order], [r["y"] for r in order], c=[r["distance_mm"] for r in order],
                      s=[29 if r["beyond_limit"] else 12 for r in order], cmap=palette, vmin=0,vmax=4.5,
                      edgecolors=BG, linewidths=.45, zorder=3)
    ax.annotate(f"{worst['net']}    /    {worst['distance_mm']:.2f} mm",
                (worst["x"],worst["y"]),(9,52), color=TEXT,
                bbox=dict(boxstyle="round,pad=.4",fc=BG,ec=FIRE),
                arrowprops=dict(arrowstyle="->",color=FIRE), zorder=6)
    ax.plot(*b.bga["U1"].exterior.xy,color=TEXT,ls="--",lw=1.1)
    ax.text(95,38,"U1",color=TEXT, weight="bold")
    cbar = fig.colorbar(dots,cax=fig.add_axes([.075,.143,.593,.023]),orientation="horizontal",
                        ticks=[0,.8,1.2,2,3,4,4.5])
    cbar.set_label("Nearest GND via (mm)     /     review above 1.2 mm")
    fig.text(.726,.734,f"{flagged} / {len(rows)}",weight="bold",color=FIRE,fontsize=25)
    fig.text(.726,.691,"Signal vias beyond 1.2 mm",weight="bold",fontsize=12)
    fig.text(.726,.632,f"{report['dense_bga_intervals']}   direct dense BGA gaps",color=ICE,weight="bold",fontsize=12)
    fig.text(.726,.588,f"{report['counts']['bga_corridor']:,}   nearby void regions",color=SUB,fontsize=11)
    fig.text(.726,.518,"U1    /    GND voids and proximity",weight="bold",fontsize=11)
    inset.set(xlim=(76,92), ylim=(41,25), xticks=[76,80,84,88,92],yticks=[25,29,33,37,41])
    inset.set_aspect("equal")
    inset.set_facecolor("#2a5165")
    inset.grid(False)
    # The six saved GND pours are identical in A0.
    assert len({id(b.plane[p]) for p in b.gnd}) == 1
    plane = b.plane[b.gnd[0]]
    for idx in plane.tree.query(b.bga["U1"], predicate="intersects"):
        inset.fill(*plane.holes[idx].exterior.xy,color=BG)
    inset.add_collection(LineCollection(routes, color=BLUE, lw=.35, alpha=.36))
    inset.scatter([r["x"] for r in gaps if r["ref"]=="U1"],
                  [r["y"] for r in gaps if r["ref"]=="U1"],c=GOLD,s=3,alpha=.82)
    fig.text(.73,.075,"Gold dots mark corridor overlaps",color=GOLD,fontsize=10)
    save(fig, "return_path_heatmap")


def flight_figure(timing):
    ddr = timing["ddr5"]
    groups = timing["groups_ps"]
    fig = canvas(5, "Flight time   /   Matched length, different delay",
                 "KiCad nominal Dk 3.50    /    outer microstrip + inner stripline + active barrels    /    timing in ps",
                 "Centreline estimate excludes packages, components and loading. PCIe TX includes AC-side traces. CA delay includes only the two barrels on each tap path.")
    a, q, d, c = [fig.add_axes([x, y, .389, .217]) for y in (.554,.154) for x in (.082,.566)]
    a.set_title("PCIe   /   32 data pairs + REFCLK",loc="left")
    for tag, color in [("TX",ICE),("RX",FIRE)]:
        y = [r["flight_ps"] for r in timing["pcie"] if tag in r["name"]]
        a.plot(range(16),y,color=color,marker="o",ms=4,label=tag)
    ref = next(r["flight_ps"] for r in timing["pcie"] if "REFCLK" in r["name"])
    a.axhline(ref,color=GOLD,lw=1.,ls="--",label="REFCLK")
    a.set(xticks=range(16),xlabel="Lane index",ylabel="Mean flight (ps)",ylim=(115,485))
    a.legend(ncol=3,loc="upper left",fontsize=9)
    q.set_title("QSFP28   /   lane-to-lane spread",loc="left")
    for j, prefix in enumerate(["QSFP1","QSFP2"]):
        y = [r["flight_ps"] for r in timing["qsfp28"] if r["name"].startswith(prefix)]
        q.scatter(np.arange(8)+(-.1 if not j else .1),y,c=[ICE,BLUE][j],s=38,marker=["o","D"][j],label=prefix)
    q.set_xticks(range(8),[f"{tag}{i}" for tag in ("RX","TX") for i in range(1,5)])
    q.set(ylabel="Mean flight (ps)",ylim=(347,393),xlabel="Direction and lane")
    q.legend(loc="lower right",ncol=2,fontsize=9)
    fig.text(.082,.443,"PCIe and QSFP28    /    modelled P–N skew below 0.001 ps across all 49 pairs",
             color=SUB, fontsize=10.4)
    d.set_title("DDR5   /   DQ minus DQS by byte",loc="left")
    diff = [r["dq_minus_dqs_ps"] for r in ddr["dq"]]
    d.bar(range(32),diff,width=.78,color=[(ICE,BLUE,ICE,BLUE)[i//8] for i in range(32)])
    d.set(xticks=range(0,32,2),xlabel="DQ index",ylabel="Signed skew (ps)",ylim=(-36,2),xlim=(-1,32))
    for i in (7.5,15.5,23.5):
        d.axvline(i,color=SUB,lw=.9,ls=":")
    c.set_title("DDR5   /   CA fly-by arrival times",loc="left")
    for i, color in enumerate([BLUE,ICE,GOLD,FIRE]):
        y = [r["taps"][i]["flight_ps"] for r in ddr["ca"]]
        c.plot(range(14), y, color=color, marker="o",ms=3.5,label=f"Tap {i+1}")
    c.set(xticks=range(14),xlabel="CA index",ylabel="Flight (ps)",ylim=(250,830))
    c.legend(ncol=4,loc="upper right",fontsize=9)
    fig.text(.565,.443,f"Peak DQ–DQS   {max(map(abs,diff)):.2f} ps      /      CA spread   {groups['CA_tap4']['spread']:.2f} ps",
             color=GOLD,fontsize=10.4)
    save(fig, "flight_time_skew")


def returns(board, timing):
    report, hotspots = scan(board)
    print("Return path:",report["counts"],"nearest GND, mm:",report["via_distance_mm"])
    map_figure(board,report)
    flight_figure(timing)
    return report, hotspots


if __name__ == "__main__":
    sys.modules["si_return_path_audit"] = sys.modules[__name__]
    main()
