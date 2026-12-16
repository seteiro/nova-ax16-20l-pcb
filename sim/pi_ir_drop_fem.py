#!/usr/bin/env python3
"""DC, single positive plane, P1 triangular FEM in KiCad coordinates.

The voltage unknown is drop from the ideal supply. For a homogeneous sheet
K u = I, where K_ij = integral grad(N_i).grad(N_j) dA. Divide u by sigma*t
to obtain volts. The same sheet solution gives all six material cases exactly.
No return, package, regulator, outer-layer, barrel or contact resistance.
"""
import sys
sys.dont_write_bytecode = True
import matplotlib
matplotlib.use("Agg")
import matplotlib.tri as tri
from matplotlib import colors
from matplotlib.collections import PatchCollection
from matplotlib.patches import Circle, Rectangle
import numpy as np
from scipy.spatial import Delaunay, cKDTree
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.linalg import spsolve
import shapely as sh

from dfm_copper_balance import (Board, CORE, DDR, CYAN, BLUE, DIM, AMBER,
                                WHITE, BG, MONO, sheet, save, record)

# Independent engineering scenarios. Currents and 3% budget are assumptions.
RAILS = {"In3.Cu": (CORE, 0.85, 60.), "In7.Cu": (DDR, 1.1, 8.)}
SIGMA = {20: 5.8e7, 85: 4.62e7}
BUDGET = .03


def terminals(board, net, total):
    """Use only vias inside real pads. Equal current per ball, distributed
    over the vias on each top-side connected pad/trace cluster. This includes
    balls escaping via adjacent balls. Buck/inductor via rims are equipotential.
    """
    sources, sinks, by_ref = [], [], {}
    loads = ["U1"]
    if net == DDR:
        loads += [r for r, p in board.parts.items() if "DDR5" in p.value]
    feeds = [r for r, p in board.parts.items() if
             (net == CORE and r.startswith("L")) or (net == DDR and "VDDQ_Buck" in p.value)]
    for ref in feeds + loads:
        pads = [p for p in board.parts[ref].pads if p.net == net]
        lands = sh.union_all([p.copper() for p in pads])
        vias = [v for v in board.vias if v.net == net and lands.covers(sh.Point(v.pos))]
        by_ref[ref] = dict(pad_count=len(pads), pad_xy_mm=[p.pos for p in pads],
                           via_xy_mm=[v.pos for v in vias])
        assert pads and vias
        if ref in feeds:
            sources.extend(vias)
            continue
        tracks = [sh.LineString([a, b]).buffer(w/2) for a, b, w, n in board.tracks["F.Cu"]
                  if n == net and sh.box(*lands.bounds).intersects(sh.LineString([a, b]))]
        clusters = sh.union_all([lands] + tracks + [v.copper() for v in vias])
        for piece in sh.get_parts(clusters):
            pins = sum(piece.covers(sh.Point(p.pos)) for p in pads)
            if pins:
                posts = [v for v in vias if piece.covers(sh.Point(v.pos))]
                assert posts, f"No plane access for {ref}"
                sinks.extend((v, pins/len(posts)) for v in posts)
    count = sum(by_ref[r]["pad_count"] for r in loads)
    assert np.isclose(sum(w for v, w in sinks), count)
    contacts = sources + [v for v, w in sinks]
    currents = np.array([0.] * len(sources) + [total*w/count for v, w in sinks])
    return contacts, currents, by_ref


def mesh(region, contacts, h):
    """Conforming Delaunay by bisection of missing contour edges.

    Preserve holes, refine near the via walls and check both constrained
    edges and total mesh area before assembling the stiffness matrix.
    """
    domain = sh.segmentize(region.simplify(min(.005, h/80)), h)
    sh.prepare(domain)
    rings = sh.get_rings(domain)
    coords, ids = sh.get_coordinates(rings, return_index=True)
    edge = np.flatnonzero(ids[:-1] == ids[1:])
    boundary, index = np.unique(coords, axis=0, return_inverse=True)
    index = index.ravel()
    edges = np.c_[index[edge], index[edge+1]]
    centers = np.array([v.pos for v in contacts])
    xmin, ymin, xmax, ymax = region.bounds
    gx, gy = np.meshgrid(np.arange(xmin, xmax, h), np.arange(ymin, ymax, h*.8660254))
    gx[::2] += h/2
    pts = np.c_[gx.ravel(), gy.ravel()]
    pts = pts[cKDTree(centers).query(pts)[0] > .75]
    local_h = h/6
    g = np.arange(-.78, .781, local_h)
    a, b = np.meshgrid(g, g)
    near = np.c_[a.ravel(), b.ravel()]
    near = near[np.linalg.norm(near, axis=1) < .78]
    near = (near[None, :, :] + centers[:, None, :]).reshape(-1, 2)
    pts = np.vstack([pts, np.unique(near.round(7), axis=0)])
    pts = pts[sh.contains_xy(domain, *pts.T)]
    pts = pts[cKDTree(boundary).query(pts)[0] > .025]
    # Prune near-coincident points from overlapping refinement patches.
    close = cKDTree(pts).query_pairs(local_h*.45, output_type="ndarray")
    pts = np.vstack([boundary, np.delete(pts, np.unique(close[:, 1]), axis=0)])
    for _ in range(15):
        d = Delaunay(pts)
        ptr, col = d.vertex_neighbor_vertices
        adj = csr_matrix((np.ones(len(col), dtype=bool), col, ptr), shape=(len(pts),)*2)
        present = np.asarray(adj[edges[:, 0], edges[:, 1]]).ravel()
        if present.all():
            break
        missing = edges[~present]
        mid = np.arange(len(pts), len(pts)+len(missing))
        pts = np.vstack([pts, pts[missing].mean(1)])
        edges = np.vstack([edges[present], np.c_[missing[:, 0], mid], np.c_[mid, missing[:, 1]]])
    else:
        raise ValueError("Unresolved polygon edges")
    triangles = d.simplices
    triangles = triangles[sh.contains_xy(domain, *pts[triangles].mean(1).T)]
    # Qhull can emit zero-area triangles along collinear outline samples.
    a, b, c = pts[triangles].transpose(1, 0, 2)
    triangles = triangles[np.linalg.det(np.stack((b-a, c-a), axis=1)) > 1e-12]
    used, new = np.unique(triangles, return_inverse=True)
    return pts[used], new.reshape(-1, 3), domain.area


def solve(board, layer, h=.48):
    net, voltage, amps = RAILS[layer]
    contacts, demand, terminals_by_ref = terminals(board, net, amps)
    region = board.plane(layer)
    points, cells, mesh_area = mesh(region, contacts, h)
    xyz = points[cells]
    ab, ac = xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]
    twice = ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]
    assert np.all(twice > 0) and abs(twice.sum()/2 - mesh_area) < 1e-5
    # Each plated barrel is a single electrical unknown along its inner rim.
    tree = cKDTree(points)
    labels = np.arange(len(points))
    rims = []
    for v in contacts:
        idx = tree.query_ball_point(v.pos, v.drill/2 + 1e-6)
        assert len(idx) >= 8
        labels[idx] = idx[0]
        rims.append(idx[0])
    _, dof = np.unique(labels, return_inverse=True)
    terminals_dof = dof[rims]
    assert len(np.unique(terminals_dof)) == len(contacts)
    constrained = terminals_dof[demand == 0]
    free = np.ones(dof.max()+1, dtype=bool)
    free[constrained] = False
    rhs = np.zeros(len(free))
    rhs[terminals_dof] = demand
    # P1 gradients in inverse mm. Products with mm² are dimensionless.
    delta = np.roll(xyz, -1, axis=1) - np.roll(xyz, 1, axis=1)
    grad = delta[:, :, ::-1] * [1., -1.] / twice[:, None, None]
    Ke = (grad @ grad.transpose(0, 2, 1)) * (twice[:, None, None]/2)
    loc = dof[cells]
    K = coo_matrix((Ke.ravel(), (np.repeat(loc, 3, axis=1).ravel(),
                                 np.tile(loc, (1, 3)).ravel())), shape=(len(rhs),)*2).tocsr()
    u = np.zeros_like(rhs)
    u[free] = spsolve(K[free][:, free], rhs[free])
    residual = K @ u - rhs
    balance = abs(residual[constrained].sum()+amps)
    assert balance < 1e-6 and np.max(abs(residual[free])) < 1e-6
    nodal = u[dof]
    flux = np.einsum("ij,ijk->ik", nodal[cells], grad)  # sheet current A/mm
    magnitude = np.linalg.norm(flux, axis=1)
    peak = int(magnitude.argmax())
    peak_xy = xyz[peak].mean(0).round(5).tolist()
    worst = int(u[terminals_dof].argmax())
    worst_xy = contacts[worst].pos
    assert np.isfinite(flux).all() and np.isfinite(nodal).all()
    nominal = round(board.cu[layer]*1000)
    cases = {}
    for um in sorted({nominal, 35, 70}):
        for temp, sigma in SIGMA.items():
            rs = 1/(sigma*um*1e-6)
            cases[f"{um}um_{temp}C"] = dict(
                copper_um=um, temperature_C=temp, conductivity_S_m=sigma,
                sheet_mohm_sq=rs*1000, worst_load_drop_mV=1e3*u[terminals_dof[worst]]*rs,
                max_drop_mV=1e3*nodal.max()*rs, mean_load_drop_mV=1e3*np.dot(rhs,u)*rs/amps,
                peak_current_density_A_mm2=magnitude[peak]*1e3/um,
                plane_loss_W=np.dot(rhs, u)*rs)
    result = dict(net=net, supply_V=voltage, assumed_current_A=amps, board_copper_um=nominal,
                  power_plane_area_mm2=region.area, mesh_area_mm2=mesh_area, mesh_max_grid_mm=h,
                  nodes=len(points), elements=len(cells), current_balance_error_A=balance,
                  source_vias=len(constrained), sink_vias=int(sum(demand>0)),
                  foreign_through_vias=sum(v.net != net for v in board.vias),
                  u1_antipads=sum(v.net != net for v in board.bga_vias),
                  u1_connected_vias=sum(v.net == net for v in board.bga_vias),
                  terminals=terminals_by_ref, worst_load_via_mm=worst_xy, peak_J_xy_mm=peak_xy,
                  cases=cases)
    print(layer, len(points), "nodes", len(cells), "cells", "KCL error", balance, flush=True)
    for k, c in cases.items():
        print(k, f"{c['worst_load_drop_mV']:.4f} mV   {c['peak_current_density_A_mm2']:.2f} A/mm²")
    return result, (points, cells, nodal, flux)


def visualize(board, rails, fields):
    r = rails["In3.Cu"]
    points, cells, u, flux = fields
    um = r["board_copper_um"]
    fig = sheet("01    /    DC POWER", "How the core plane feeds U1",
                f"In3.Cu    /    0.85 V core    /    {r['assumed_current_A']:.0f} A assumed    /    "
                f"{um} µm as drawn    /    85 °C    /    {len(cells):,} triangular elements")
    grid = tri.Triangulation(*points.T, triangles=cells)
    finder = grid.get_trifinder()
    interp = tri.LinearTriInterpolator(grid, u*1e3/(SIGMA[85]*um*1e-6), trifinder=finder)
    axes = fig.add_axes([.048, .385, .565, .365])
    axes.set_facecolor(BG)
    fig.text(.047, .766, "01   Plane drop   /   mV", fontsize=15, weight="bold")
    fig.text(.609, .766, "WHITE ARROWS    /    CURRENT FLOW", color=DIM, family=MONO,
             ha="right", size=10)
    x = np.linspace(0, 168, 2450)
    y = np.linspace(0, 61, 890)
    image = axes.imshow(interp(*np.meshgrid(x, y)), extent=(0, 168, 61, 0), cmap="magma",
                        interpolation="nearest", vmin=0, vmax=r["cases"][f"{um}um_85C"]["max_drop_mV"])
    sx, sy = np.linspace(0, 168, 840), np.linspace(0, 61, 306)
    ids = finder(*np.meshgrid(sx, sy))
    jx, jy = [np.ma.masked_where(ids < 0, component) for component in flux[ids].transpose(2, 0, 1)]
    axes.streamplot(sx, sy, jx, jy, color=(1, 1, 1, .72), linewidth=.69, density=(1.65, .9),
                    arrowsize=.8, minlength=.065)
    xmin, ymin, xmax, ymax = board.u1_box.bounds
    axes.add_patch(Rectangle((xmin-1, ymin-1), xmax-xmin+2, ymax-ymin+2, fc="none",
                             ec=CYAN, lw=1.6))
    box = dict(boxstyle="round,pad=.28", fc=BG, ec="none", alpha=.94)
    axes.text(xmin-1, ymin-3.2, "U1", size=10, weight="bold", bbox=box, color=CYAN)
    for ref, pads in r["terminals"].items():
        if ref.startswith("L"):
            xx, yy = pads["pad_xy_mm"][0]
            axes.scatter(xx, yy, s=25, marker="s", color=CYAN)
            axes.text(xx+2.4, yy+.8, ref, fontsize=9, bbox=box)
    axes.set(xlim=(0, 168), ylim=(61, 0), xticks=[], yticks=[])
    for spine in axes.spines.values():
        spine.set_visible(False)
    cb = fig.colorbar(image, cax=fig.add_axes([.052, .345, .555, .017]), orientation="horizontal")
    cb.outline.set_visible(False)
    cb.ax.tick_params(length=0, pad=4)
    fig.text(.655, .766, "02   U1 current density   /   A/mm²", fontsize=15, weight="bold")
    detail = fig.add_axes([.647, .281, .283, .457])
    detail.set_facecolor(BG)
    detail.set_xticks([])
    detail.set_yticks([])
    for spine in detail.spines.values():
        spine.set_visible(False)
    grid_x = np.linspace(xmin-1, xmax+1, 1400)
    grid_y = np.linspace(ymin-1, ymax+1, 1400)
    elem = finder(*np.meshgrid(grid_x, grid_y))
    density = np.linalg.norm(flux, axis=1)*1e3/um
    local = np.ma.masked_where(elem < 0, density[elem])
    im = detail.imshow(local, extent=(xmin-1, xmax+1, ymax+1, ymin-1),
                       norm=colors.LogNorm(1, max(1000, density.max())), cmap="inferno",
                       interpolation="nearest")
    idx = finder(*np.meshgrid(grid_x[::47], grid_y[::47]))
    v = flux[idx] / np.maximum(np.linalg.norm(flux[idx], axis=-1, keepdims=True), 1e-10)
    mask = (idx >= 0) & (density[idx] > 2)
    X, Y = np.meshgrid(grid_x[::47], grid_y[::47])
    detail.quiver(X[mask], Y[mask], *v[mask].T, angles="xy", scale=40, width=.0034,
                  alpha=.72, color=WHITE)
    # Ghost the drilled barrels inside the nonconducting via clearances.
    detail.add_collection(PatchCollection(
        [Circle(v.pos, v.drill/2) for v in board.bga_vias if v.net != CORE],
        facecolor=BG, edgecolor="#465c72", linewidth=.44, alpha=.86))
    detail.scatter(*np.array(r["terminals"]["U1"]["via_xy_mm"]).T, s=13,
                   facecolors="none", edgecolors=CYAN, linewidths=.8)
    detail.scatter(*r["peak_J_xy_mm"], s=114, marker="o", facecolors="none",
                   edgecolors=WHITE, linewidth=1.4)
    cb = fig.colorbar(im, cax=fig.add_axes([.929, .283, .009, .453]))
    cb.ax.tick_params(labelsize=10, length=0)
    cb.outline.set_visible(False)
    fig.text(.657, .237, f"{len(board.bga_vias)} vias    /    {r['u1_antipads']} antipads    /    "
             f"{r['u1_connected_vias']} core contacts", color=CYAN, size=12, weight="bold")
    fig.text(.657, .185, f"{density.max():.0f} A/mm²", fontsize=20, weight="bold", color=AMBER)
    fig.text(.657, .144, "Peak element at (%.2f, %.2f) mm" % tuple(r["peak_J_xy_mm"]), color=DIM)
    fig.text(.657, .1, "Current density varies with local mesh size.", size=10.5, color=DIM)
    fig.text(.047, .248, "03   Worst load drop   /   mV", fontsize=15, weight="bold")
    fig.text(.61, .248, f"+{(SIGMA[20]/SIGMA[85]-1)*100:.1f}%    /    HOT COPPER",
             size=11, color=AMBER, ha="right", family=MONO, weight="bold")
    for j, thick in enumerate([um, 35, 70]):
        cx = .28+.129*j
        fig.text(cx, .20, f"{thick} µm    {['PCB','1 oz','2 oz'][j]}", ha="center", color=DIM, size=11)
        for i, rail in enumerate(rails.values()):
            row = .151 - .05*i
            if j == 0:
                fig.text(.047, row, ["Core    /    60 A", "VDDQ   /    8 A"][i], weight="bold", size=12)
            for temp, offset, col in [(20, -.006, BLUE), (85, .006, AMBER)]:
                drop = rail["cases"][f"{thick}um_{temp}C"]["worst_load_drop_mV"]
                fig.text(cx+offset, row, f"{drop:.2f}", color=col, size=12, weight="bold",
                         family=MONO, ha="right" if temp == 20 else "left")
    fig.text(.047, .039, "20 °C", color=BLUE, weight="bold")
    fig.text(.093, .039, "85 °C", color=AMBER, weight="bold")
    save(fig, "pi_ir_drop_swiss_cheese.png",
         " " * 32 + "Single-plane model with ideal sources and equal load per ball. Return, package, via barrel and regulator losses are excluded.")


def run():
    board = Board()
    rails, hotspots = {}, []
    for layer in RAILS:
        coarse, _ = solve(board, layer, .48)
        r, fields = solve(board, layer, .30)
        if layer == "In3.Cu":
            core_fields = fields
        key = f"{r['board_copper_um']}um_85C"
        hot = r["cases"][key]
        r["mesh_check"] = dict(coarse_grid_mm=.48, coarse_elements=coarse["elements"],
                               coarse_85C=coarse["cases"][key], change_pct={
                                   k: (hot[k]/coarse["cases"][key][k]-1)*100
                                   for k in ("worst_load_drop_mV", "peak_current_density_A_mm2")})
        rails[layer] = r
        drop = hot["worst_load_drop_mV"]
        pct = drop/(10*r["supply_V"])
        amps = r["assumed_current_A"]
        context = f"{r['net']} at {amps:g} A, 85 °C, {r['board_copper_um']} µm"
        for kind, pos, severity, detail in [
            ("ir_drop", r["worst_load_via_mm"], "high" if pct > 100*BUDGET else "info",
             f"{context} — worst load drop {drop:.2f} mV ({pct:.2f}%)"),
            ("current_density", r["peak_J_xy_mm"], "warning",
             f"{context} — local FEM maximum {hot['peak_current_density_A_mm2']:.1f} A/mm², mesh sensitive")]:
            hotspots.append(dict(x=pos[0], y=pos[1], layer=layer, type=kind, severity=severity, detail=detail))
    visualize(board, rails, core_fields)
    stages = {r: p.pos for r, p in board.parts.items() if "DrMOS" in p.value}
    result = dict(method="2D P1 sparse FEM. Cached pours include foreign antipads. Same-net drill walls at sources are ideal voltage clamps. All other edges insulated except load contacts. Equal current per ball split across F.Cu cluster vias. Single positive sheet only.",
                  limitations="No package, return, trace, barrel or converter losses. Uniform temperature. Peak J is element-local and mesh sensitive. Currents and alert budget are illustrative.",
                  assumed_budget_pct=100*BUDGET, drmos_xy_mm=stages, u1_vias=len(board.bga_vias),
                  resistance_rise_pct=(SIGMA[20]/SIGMA[85]-1)*100, rails=rails)
    record("ir_drop", result, hotspots)


if __name__ == "__main__":
    run()
