#!/usr/bin/env python3
"""NOVA AX16 copper audit and common board/plot helpers for the four PI studies.

Run the four .py entry points in any order. Requires Python 3.9+, Shapely 2,
SciPy, NumPy and Matplotlib. All geometry is in KiCad mm. This parser targets
the hashed A0 file with axis-aligned pads, through vias and cached solid fills.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import shapely as sh
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
PCB = ROOT / "hardware/pcie_accel_20l.kicad_pcb"
DIGEST = "bac63a8cb2502cf093310ad6825a22fb73a96d86a88fddc82339bacf557f8c51"
METRICS = ROOT / "audit/pi_dfm_metrics.json"
FIGURES = ROOT / "docs/figures"
CORE, DDR = "VCCINT_0V85", "VDDQ_DDR5_1V1"
QUADS = 48  # segments per quadrant for analytic arcs, not the stored fills
BG, PANEL, GRID = "#08121f", "#0e1d30", "#294057"
WHITE, DIM = "#edf6ff", "#a4bcd3"
CYAN, AMBER, RED, BLUE = "#46e1c2", "#ffc56d", "#ff7386", "#78aaff"
MONO = "DejaVu Sans Mono"


def sheet(number, title, subtitle):
    plt.rcParams.update({"figure.facecolor": BG, "axes.facecolor": PANEL,
                         "text.color": WHITE, "axes.labelcolor": DIM,
                         "xtick.color": DIM, "ytick.color": DIM, "axes.edgecolor": GRID,
                         "font.family": "DejaVu Sans", "font.size": 11,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "grid.color": GRID, "grid.alpha": .72, "axes.axisbelow": True,
                         "legend.frameon": False, "savefig.facecolor": BG})
    fig = plt.figure(figsize=(16, 9))
    fig.text(.045, .942, f"NOVA    /    AX16    +    A0     •     20 LAYERS     /     {number}    ", 
             family=MONO, color=CYAN, size=12, weight="bold")
    fig.text(.954, .942, f"PCB   SHA256   {DIGEST[:12]}", family=MONO, color=DIM,
             size=10, ha="right")
    fig.text(.043, .871, title, fontsize=29, weight="bold")
    fig.text(.045, .824, subtitle, fontsize=13, color=DIM)
    return fig


def save(fig, filename, note):
    fig.text(.045, .038, note, color=DIM, size=11)
    FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURES / filename, dpi=300)
    plt.close(fig)


def record(key, result, hotspots=()):
    """Refresh one study, keeping the viewer array stable across reruns."""
    METRICS.parent.mkdir(exist_ok=True)
    with METRICS.open("a+", encoding="utf8") as fp:
        try:
            import fcntl
            fcntl.flock(fp, fcntl.LOCK_EX)
        except ImportError:  # Windows: invoke scripts sequentially
            pass
        fp.seek(0)
        data = json.loads(fp.read() or "{}")
        if data.get("board_sha256") != DIGEST:
            data = {"board_sha256": DIGEST, "board": str(PCB.relative_to(ROOT)),
                    "coordinates": "KiCad mm, +x right, +y down"}
        data[key] = result
        data[key]["hotspots"] = list(hotspots)
        data["hotspots"] = [h for k in ("ir_drop", "thermal", "ac_pdn", "dfm")
                            for h in data.get(k, {}).get("hotspots", [])]
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2,
                             sort_keys=True) + "\n"
        fp.seek(0)
        fp.truncate()
        fp.write(payload)


def parse(text):
    # Keep ~630k coordinate pairs compact and honor parentheses in strings.
    tree = []
    stack = [tree]
    for m in re.finditer(r'\(xy\s+([-\d.]+)\s+([-\d.]+)\)|"(?:\\.|[^"\\])*"|[()]|[^\s()"]+', text):
        t = m[0]
        if m[1]:
            stack[-1].append((float(m[1]), float(m[2])))
        elif t == "(":
            node = []
            stack[-1].append(node)
            stack.append(node)
        elif t == ")":
            stack.pop()
        else:
            stack[-1].append(t.strip('"'))
    if len(stack) != 1 or len(tree) != 1 or tree[0][0] != "kicad_pcb":
        raise ValueError("Invalid KiCad S-expression")
    return tree[0]


def children(node, key):
    return (c for c in node if isinstance(c, list) and c[0] == key)


def child(node, key):
    return next(children(node, key))


def prop(node, key, default=None):
    return next(children(node, key), [key, default])[1]


def xy(node, key="at"):
    x, y = child(node, key)[1:]
    return float(x), float(y)


def outline(tree):
    # Chain the straight edges and sample the circular key notch through its mid point.
    pts = []
    for g in tree:
        if g[0] not in ("gr_line", "gr_arc") or prop(g, "layer") != "Edge.Cuts":
            continue
        a, b = xy(g, "start"), xy(g, "end")
        if pts and pts[-1] != a:
            raise ValueError("Edge.Cuts is not an ordered chain")
        if not pts:
            pts.append(a)
        if g[0] == "gr_arc":
            q = np.array([a, xy(g, "mid"), b])
            center = np.linalg.solve(2 * (q[1:] - q[0]), (q[1:]**2 - q[0]**2).sum(1))
            angles = np.unwrap(np.arctan2(*(q - center).T[::-1]))
            t = np.linspace(angles[0], angles[-1], 513)[1:-1]
            pts.extend(center + np.linalg.norm(q[0] - center) * np.c_[np.cos(t), np.sin(t)])
        pts.append(b)
    poly = sh.Polygon(pts)
    assert pts[0] == pts[-1] and poly.is_valid
    return poly


@dataclass(frozen=True)
class Pad:
    number: str
    pos: tuple
    size: tuple
    net: str
    layer: str
    shape: str
    drill: float = 0.
    ratio: float = 0.

    def copper(self):
        x, y = self.pos
        w, h = self.size
        if self.shape == "circle":
            assert w == h
            return sh.Point(self.pos).buffer(w / 2, quad_segs=QUADS)
        if self.shape not in ("rect", "roundrect"):
            raise ValueError(self.shape)
        r = self.ratio * min(w, h)
        p = sh.box(x-w/2+r, y-h/2+r, x+w/2-r, y+h/2-r)
        return p.buffer(r, quad_segs=QUADS) if r else p


@dataclass
class Part:
    value: str
    pos: tuple
    layer: str
    pads: list


class Board:
    def __init__(self):
        raw = PCB.read_bytes()
        if sha256(raw).hexdigest() != DIGEST:
            raise ValueError("Expected the original NOVA A0 board. Revalidate assumptions first.")
        t = parse(raw.decode())
        self.outline = outline(t)
        self.thickness = float(prop(child(t, "general"), "thickness"))
        stack = list(children(child(child(t, "setup"), "stackup"), "layer"))
        self.cu = {s[1]: float(prop(s, "thickness")) for s in stack if prop(s, "type") == "copper"}
        self.layers = list(self.cu)
        self.dielectric = [(float(prop(s, "thickness")), float(prop(s, "epsilon_r")),
                            float(prop(s, "loss_tangent"))) for s in stack if s[1].startswith("dielectric")]
        self.nets = {n[1]: n[2] for n in children(t, "net")}
        self.parts = {}
        self.pads = []
        for f in children(t, "footprint"):
            props = {p[1]: p[2] for p in children(f, "property")}
            pos = xy(f)
            pads = []
            for p in children(f, "pad"):
                loc = tuple(round(a+b, 6) for a, b in zip(xy(p), pos))
                pad = Pad(p[1], loc, xy(p, "size"), self.nets[prop(p, "net", "0")],
                          "NPTH" if p[2] == "np_thru_hole" else prop(p, "layers"), p[3],
                          float(prop(p, "drill", 0)), float(prop(p, "roundrect_rratio", 0)))
                pads.append(pad)
            self.parts[props["Reference"]] = Part(props["Value"], pos, prop(f, "layer"), pads)
            self.pads.extend(pads)
        self.vias = []
        for v in children(t, "via"):
            assert child(v, "layers")[1:] == [self.layers[0], self.layers[-1]]
            self.vias.append(Pad("", xy(v), (float(prop(v, "size")),)*2,
                                 self.nets[prop(v, "net")], "*.Cu", "circle", float(prop(v, "drill"))))
        self.tracks = defaultdict(list)
        for s in children(t, "segment"):
            self.tracks[prop(s, "layer")].append((xy(s, "start"), xy(s, "end"),
                                                  float(prop(s, "width")), self.nets[prop(s, "net")]))
        self.zones = defaultdict(list)
        for z in children(t, "zone"):
            # The stored polygons already contain antipads, clearances, island
            # removal and edge clipping. buffer(0) removes the zero-width seams
            # that KiCad uses to bridge inner rings to the outer contour.
            layer = prop(z, "layer")
            polys = [sh.Polygon(child(f, "pts")[1:]).buffer(0) for f in children(z, "filled_polygon")]
            self.zones[layer].append((prop(z, "net_name"), sh.union_all(polys),
                                       float(prop(child(z, "connect_pads"), "clearance"))))
        self.u1_box = sh.MultiPoint([p.pos for p in self.parts["U1"].pads]).envelope
        self.bga_vias = [v for v in self.vias if self.u1_box.covers(sh.Point(v.pos))]
        assert len(self.layers) == 20 and len(self.vias) == 1990 and len(self.pads) == 2168

    @lru_cache(None)
    def plane(self, layer):
        """Actual single-net power sheet, including connected lands and drill voids."""
        (net, fill, _), = self.zones[layer]
        assert not self.tracks[layer]
        posts = [v for v in self.vias + self.pads if v.drill and v.net == net]
        other = [v for v in self.vias if v.net != net]
        sh.prepare(fill)
        if sh.contains_xy(fill, *np.array([v.pos for v in other]).T).any():
            raise ValueError("Foreign via center inside cached power fill")
        lands = sh.union_all([p.copper() for p in posts])
        holes = sh.MultiPolygon([sh.Point(v.pos).buffer(v.drill/2, quad_segs=QUADS) for v in posts])
        return fill.union(lands).difference(holes).intersection(self.outline)


def spacing(items):
    return float(cKDTree([v.pos for v in items]).query([v.pos for v in items], k=2)[0][:, 1].min())


def copper_balance(board):
    # Use a common through geometry on all layers. Union first, subtract only
    # physical bores, keep antipads as stored, then clip to the routed perimeter.
    drilled = board.vias + [p for p in board.pads if p.drill]
    holes = sh.MultiPolygon([sh.Point(p.pos).buffer(p.drill/2, quad_segs=QUADS) for p in drilled])
    through = sh.MultiPolygon([p.copper() for p in drilled if p.layer == "*.Cu"])
    if not through.is_valid:
        through = through.buffer(0)
    assert holes.is_valid
    result = {}
    for layer in board.layers:
        paths = [sh.LineString([a, b]).buffer(w/2, quad_segs=QUADS)
                 for a, b, w, net in board.tracks[layer]]
        pads = [p.copper() for p in board.pads if p.layer == layer]
        zones = [z[1] for z in board.zones[layer]]
        copper = sh.union_all(paths + pads + zones).union(through)
        area = copper.intersection(board.outline).difference(holes).area
        pct = 100 * area / board.outline.area
        assert 0 < pct <= 100
        result[layer] = dict(area_mm2=round(area, 5), copper_pct=round(pct, 5),
                             thickness_um=round(board.cu[layer]*1000), segments=len(paths),
                             zones=len(zones), surface_pads=len(pads))
        print(f"{layer:8s} {pct:9.4f}%", flush=True)
    return result


def audit(board):
    layers = copper_balance(board)
    pairs = []
    for a, b in zip(board.layers[:10], reversed(board.layers)):
        da = layers[a]["copper_pct"] - layers[b]["copper_pct"]
        pairs.append(dict(top=a, bottom=b, delta_pp=round(da, 5), abs_delta_pp=round(abs(da), 5)))
    worst = max(pairs, key=lambda r: r["abs_delta_pp"])
    via = board.vias
    drill = min(v.drill for v in via)
    ring = min((v.size[0]-v.drill)/2 for v in via)
    bga = board.parts["U1"].pads
    pitch = spacing(bga)
    bga_v = board.bga_vias
    return dict(
        method="Area of clipped union of cached fills, round-ended tracks, pads and via lands minus all drill bores / gross Edge.Cuts area. Plan view excludes barrel walls and VIPPO caps.",
        circle_segments=4*QUADS, area_mm2=board.outline.area, layers=layers, symmetric_pairs=pairs,
        max_symmetric_delta_pp=worst["abs_delta_pp"], worst_pair=[worst["top"], worst["bottom"]],
        warpage_screen="Review the largest pair delta first. Global area ignores local distribution, material CTE, press cycle and reflow profile. No bow/twist prediction or acceptance limit.",
        via_count=len(via), via_drill_mm_counts=dict(Counter(f"{v.drill:.3f}" for v in via)),
        via_land_mm_counts=dict(Counter(f"{v.size[0]:.3f}" for v in via)),
        component_drill_mm_counts=dict(Counter(f"{p.drill:.3f}" for p in board.pads if p.drill)),
        board_thickness_mm=board.thickness, min_drill_mm=drill,
        aspect_ratio_at_min_drill=round(board.thickness/drill, 6),
        min_aspect_ratio=round(board.thickness/max(v.drill for v in via), 6),
        min_annular_ring_mm=round(ring, 6),
        u1=dict(balls=len(bga), vias=len(bga_v), pitch_mm=round(pitch, 6),
                min_pad_gap_mm=round(pitch-max(p.size[0] for p in bga), 6),
                min_via_pitch_mm=round(spacing(bga_v), 6),
                min_via_land_gap_mm=round(spacing(bga_v)-max(v.size[0] for v in bga_v), 6)),
        ipc_6012_screen=dict(
            reference="https://www.ipc.org/system/files/technical_resource/E10%26S32_03.pdf",
            class_2="Nominally no breakout. Up to 90 degrees conditional on junction width and applicable revision.",
            class_3_inner_min_um=25, class_3_outer_min_um=50,
            nominal_inner_margin_um=round(1000*ring-25, 4), nominal_outer_margin_um=round(1000*ring-50, 4),
            limits="Centered CAD holes only. Verify drill compensation, registration, plating, VIPPO and junctions by fabrication review and microsection. No class certification or universal aspect ratio limit."))


def plot(r):
    pairs, layers = r["symmetric_pairs"], r["layers"]
    fig = sheet("03    /    FABRICATION", "Copper balance across the midplane",
                f"{r['area_mm2']:,.1f} mm² routed outline    /    {sum(t['segments'] for t in layers.values()):,} tracks    /    "
                f"{sum(t['zones'] for t in layers.values())} saved zones    /    Drill bores removed from copper")
    fig.text(.045, .753, "01    Mirrored copper coverage", fontsize=16, weight="bold")
    fig.text(.468, .753, "ABS. GAP   /   pp", family=MONO, size=10, color=AMBER)
    ax = fig.add_axes([.137, .163, .431, .54])
    y = np.arange(len(pairs))
    for key, off, color in [("top", -.185, CYAN), ("bottom", .185, BLUE)]:
        values = [layers[p[key]]["copper_pct"] for p in pairs]
        ax.barh(y+off, values, height=.29, color=color)
        for i, val in enumerate(values):
            ax.text(val+1.3, i+off, f"{val:.2f}%", color=color, va="center", size=10.4, family=MONO)
    for i, p in enumerate(pairs):
        ax.text(111, i, f"{p['abs_delta_pp']:.3f}", va="center", ha="right", size=12, family=MONO,
                color=AMBER if p["abs_delta_pp"] == r["max_symmetric_delta_pp"] else DIM)
    ax.set_yticks(y, [f"{p['top'][:-3]:>4}  /  {p['bottom'][:-3]:<4}" for p in pairs], family=MONO)
    ax.set(ylim=(9.6, -.6), xlim=(0, 114), xticks=range(0, 101, 20))
    ax.grid(axis="x")
    ax.tick_params(length=0, pad=7)
    fig.text(.138, .095, "■   Front half", color=CYAN, weight="bold")
    fig.text(.257, .095, "■   Back half", color=BLUE, weight="bold")
    fig.text(.399, .095, "Area / board outline (%)", color=DIM)
    fig.text(.61, .753, "02    Fabrication checks", fontsize=16, weight="bold")
    info = fig.add_axes([.61, .11, .345, .598])
    info.set(xticks=[], yticks=[], xlim=(0, 1), ylim=(0, 1))
    for spine in info.spines.values():
        spine.set_visible(False)
    for y0, title, val, note, color in [
        (.92, "LARGEST MIRRORED GAP", f"{r['max_symmetric_delta_pp']:.3f} pp",
         "  /  ".join(r["worst_pair"])+"    •    Check local density before reflow", AMBER),
        (.67, "THROUGH VIAS    /    DRILL × COUNT",
         f"{r['min_drill_mm']:.2f} mm × {r['via_count']:,}",
         f"{r['board_thickness_mm']:.2f} mm stack    •    {r['aspect_ratio_at_min_drill']:.2f} : 1 aspect ratio", CYAN),
        (.42, "U1    /    BALL FIELD",
         f"{r['u1']['pitch_mm']:.2f} mm pitch",
         f"{r['u1']['min_pad_gap_mm']:.2f} mm pad gap    •    {r['u1']['vias']} vias under {r['u1']['balls']} balls", BLUE),
        (.17, "IPC-6012    /    CENTERED VIA RING",
         f"{1000*r['min_annular_ring_mm']:.0f} µm nominal",
         "Class 2 conditional breakout  ≤ 90°    •    Class 3  ≥ 25 / 50 µm¹", CYAN)]:
        info.text(.05, y0+.013, title, family=MONO, size=11, color=DIM)
        info.text(.05, y0-.079, val, weight="bold", color=color, size=21)
        info.text(.05, y0-.14, note, size=10.3)
        if y0 > .2:
            info.axhline(y0-.18, xmin=.05, xmax=.95, color=GRID)
    save(fig, "dfm_copper_balance_20l.png",
         "¹ Inner / outer ring. Verify registration and plating on cross-sections. Pair gaps are in percentage points. Reflow warpage also depends on materials and processing.")


if __name__ == "__main__":
    result = audit(Board())
    plot(result)
    record("dfm", result)
    print("Largest gap", result["worst_pair"], result["max_symmetric_delta_pp"], "pp")
