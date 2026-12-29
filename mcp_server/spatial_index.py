"""Vector spatial index (`BoardSpatialIndex`), 2-level occupancy pyramid, and 2D spatial digest for KiCad 10 PCBs.

Provides exact vector geometry queries (`< 1 MB` RAM, 0.001 mm precision) over pads, segments,
vias, keepouts, non-rectangular `Edge.Cuts` polygons, and internal cutouts/slots, plus on-the-fly
2-level coarse/fine tensor pyramids for ML/RL and compact ASCII spatial digests for LLM agents.
"""

from __future__ import annotations

from collections import defaultdict
import math
from pathlib import Path
from typing import Any

try:
    import pcb_inspector
    from core.rule_engine import _extract_keepout_zones, _point_in_polygon
except ImportError:
    from . import pcb_inspector
    from .core.rule_engine import _extract_keepout_zones, _point_in_polygon


def _polygon_area(pts: list[tuple[float, float]]) -> float:
    """Return absolute signed area of a closed 2D polygon."""
    n = len(pts)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return abs(acc) * 0.5


def _seg_dist_pt(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """Euclidean distance from point `(px, py)` to segment `(x1, y1)-(x2, y2)`."""
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _discretize_arc(
    sx: float, sy: float, mx: float, my: float, ex: float, ey: float, segments: int = 8
) -> list[tuple[float, float]]:
    """Approximate a 3-point KiCad `(gr_arc start mid end)` with polyline points from start to end."""
    ax, ay = sx, sy
    bx, by = mx, my
    cx, cy = ex, ey
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [(sx, sy), (mx, my), (ex, ey)]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    if r < 1e-6 or r > 1e5:
        return [(sx, sy), (mx, my), (ex, ey)]
    a0 = math.atan2(ay - uy, ax - ux)
    am = math.atan2(by - uy, bx - ux)
    a1 = math.atan2(cy - uy, cx - ux)

    def _norm(ang: float) -> float:
        while ang < 0.0:
            ang += 2.0 * math.pi
        while ang >= 2.0 * math.pi:
            ang -= 2.0 * math.pi
        return ang

    ccw_m = _norm(am - a0)
    ccw_1 = _norm(a1 - a0)
    if ccw_m <= ccw_1:
        sweep = ccw_1
    else:
        sweep = -(2.0 * math.pi - ccw_1)

    pts: list[tuple[float, float]] = []
    steps = max(4, int(segments))
    for i in range(steps + 1):
        ang = a0 + sweep * (i / steps)
        pts.append((round(ux + r * math.cos(ang), 4), round(uy + r * math.sin(ang), 4)))
    pts[0] = (sx, sy)
    pts[-1] = (ex, ey)
    return pts


def extract_board_polygons(tree: list[Any]) -> tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]:
    """Extract outer closed `Edge.Cuts` polygon and all internal cutout/slot polygons from a PCB S-expr tree."""
    closed_loops: list[list[tuple[float, float]]] = []
    open_edges: list[tuple[tuple[float, float], tuple[float, float]]] = []

    for node in tree[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = str(node[0])
        if tag not in ("gr_rect", "gr_line", "gr_arc", "gr_circle", "gr_poly"):
            continue
        lyr_node = pcb_inspector._first_child(node, "layer")
        if not lyr_node or len(lyr_node) < 2 or str(lyr_node[1]) != "Edge.Cuts":
            continue

        if tag == "gr_rect":
            st = pcb_inspector._first_child(node, "start")
            en = pcb_inspector._first_child(node, "end")
            if st and en and len(st) >= 3 and len(en) >= 3:
                x0, y0 = float(st[1]), float(st[2])
                x1, y1 = float(en[1]), float(en[2])
                closed_loops.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        elif tag == "gr_circle":
            ct = pcb_inspector._first_child(node, "center")
            en = pcb_inspector._first_child(node, "end")
            if ct and en and len(ct) >= 3 and len(en) >= 3:
                cx, cy = float(ct[1]), float(ct[2])
                rad = math.hypot(float(en[1]) - cx, float(en[2]) - cy)
                if rad > 0.05:
                    closed_loops.append([
                        (round(cx + rad * math.cos(2 * math.pi * k / 16), 4), round(cy + rad * math.sin(2 * math.pi * k / 16), 4))
                        for k in range(16)
                    ])
        elif tag == "gr_poly":
            pts_n = pcb_inspector._first_child(node, "pts")
            if pts_n:
                pts = [(float(xy[1]), float(xy[2])) for xy in pts_n[1:] if isinstance(xy, list) and len(xy) >= 3 and str(xy[0]) == "xy"]
                if len(pts) >= 3:
                    closed_loops.append(pts)
        elif tag == "gr_line":
            st = pcb_inspector._first_child(node, "start")
            en = pcb_inspector._first_child(node, "end")
            if st and en and len(st) >= 3 and len(en) >= 3:
                p0 = (round(float(st[1]), 4), round(float(st[2]), 4))
                p1 = (round(float(en[1]), 4), round(float(en[2]), 4))
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 1e-4:
                    open_edges.append((p0, p1))
        elif tag == "gr_arc":
            st = pcb_inspector._first_child(node, "start")
            md = pcb_inspector._first_child(node, "mid")
            en = pcb_inspector._first_child(node, "end")
            ang = pcb_inspector._first_child(node, "angle")
            if st and md and en and len(st) >= 3 and len(md) >= 3 and len(en) >= 3:
                arc_pts = _discretize_arc(
                    float(st[1]), float(st[2]), float(md[1]), float(md[2]), float(en[1]), float(en[2]), segments=8
                )
                for a, b in zip(arc_pts, arc_pts[1:]):
                    if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-4:
                        open_edges.append((a, b))
            elif st and en and ang and len(st) >= 3 and len(en) >= 3 and len(ang) >= 2:
                # Legacy KiCad gr_arc: center=start, arc_start=end, sweep=angle (deg)
                cx, cy = float(st[1]), float(st[2])
                ax, ay = float(en[1]), float(en[2])
                sweep = math.radians(float(ang[1]))
                r = math.hypot(ax - cx, ay - cy)
                if r > 1e-4 and abs(sweep) > 1e-4:
                    a0 = math.atan2(ay - cy, ax - cx)
                    pts_a = [
                        (round(cx + r * math.cos(a0 + sweep * k / 8), 4), round(cy + r * math.sin(a0 + sweep * k / 8), 4))
                        for k in range(9)
                    ]
                    for a, b in zip(pts_a, pts_a[1:]):
                        if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-4:
                            open_edges.append((a, b))

    # Stitch connected `gr_line`/`gr_arc` chains into closed loops (tolerance 0.05 mm)
    used = [False] * len(open_edges)
    tol = 0.05
    for idx_e in range(len(open_edges)):
        if used[idx_e]:
            continue
        used[idx_e] = True
        chain = [open_edges[idx_e][0], open_edges[idx_e][1]]
        changed = True
        while changed:
            changed = False
            tail = chain[-1]
            for j, (a, b) in enumerate(open_edges):
                if used[j]:
                    continue
                if math.hypot(a[0] - tail[0], a[1] - tail[1]) <= tol:
                    used[j] = True
                    chain.append(b)
                    changed = True
                    break
                if math.hypot(b[0] - tail[0], b[1] - tail[1]) <= tol:
                    used[j] = True
                    chain.append(a)
                    changed = True
                    break
        if len(chain) >= 3 and math.hypot(chain[0][0] - chain[-1][0], chain[0][1] - chain[-1][1]) <= 0.15:
            closed_loops.append(chain[:-1])

    if not closed_loops:
        bb = pcb_inspector._extract_board_bbox(tree)
        if bb:
            x0, y0, x1, y1 = float(bb["min_x"]), float(bb["min_y"]), float(bb["max_x"]), float(bb["max_y"])
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], []
        return [], []

    # Largest loop by area is the outer outline; smaller loops enclosed within it are cutouts/slots
    closed_loops.sort(key=_polygon_area, reverse=True)
    outer = closed_loops[0]
    cutouts = [
        lp
        for lp in closed_loops[1:]
        if _polygon_area(lp) >= 0.05
        and _point_in_polygon(
            sum(pt[0] for pt in lp) / len(lp),
            sum(pt[1] for pt in lp) / len(lp),
            outer,
        )
    ]
    return outer, cutouts


def _dist_to_poly_boundary(px: float, py: float, poly: list[tuple[float, float]]) -> float:
    """Minimum distance from point `(px, py)` to the edges of closed polygon `poly`."""
    best = 1e9
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        d = _seg_dist_pt(px, py, x1, y1, x2, y2)
        if d < best:
            best = d
    return best


class BoardSpatialIndex:
    """Lightweight uniform-grid spatial index over exact vector `.kicad_pcb` primitives (`< 1 MB` RAM)."""

    def __init__(self, pcb_path: str, cell_mm: float = 4.0) -> None:
        self.pcb_path = str(Path(pcb_path).expanduser().resolve())
        self.cell_mm = max(1.0, float(cell_mm))
        _, self.tree = pcb_inspector._parse_pcb_file(self.pcb_path)
        self.net_map = pcb_inspector._extract_net_map(self.tree)
        self.footprints, self.pads = pcb_inspector._parse_footprints_and_pads(self.tree, self.net_map)
        self.segments = pcb_inspector._extract_segments(self.tree, self.net_map)
        self.vias = pcb_inspector._extract_vias(self.tree, self.net_map)
        self.keepouts = _extract_keepout_zones(self.tree)
        self.outer_poly, self.cutouts = extract_board_polygons(self.tree)

        if self.outer_poly:
            self.bbox = {
                "min_x": min(p[0] for p in self.outer_poly),
                "min_y": min(p[1] for p in self.outer_poly),
                "max_x": max(p[0] for p in self.outer_poly),
                "max_y": max(p[1] for p in self.outer_poly),
            }
        else:
            self.bbox = pcb_inspector._extract_board_bbox(self.tree) or {
                "min_x": 0.0, "min_y": 0.0, "max_x": 100.0, "max_y": 80.0
            }

        self._pad_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        self._seg_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        self._via_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        self._build_grids()

    def _cell_range(self, x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        c = self.cell_mm
        return (
            int(math.floor(min(x0, x1) / c)),
            int(math.floor(min(y0, y1) / c)),
            int(math.floor(max(x0, x1) / c)),
            int(math.floor(max(y0, y1) / c)),
        )

    def _build_grids(self) -> None:
        for idx, p in enumerate(self.pads):
            px, py = float(p["x"]), float(p["y"])
            hx, hy = float(p.get("size_x", 0.5)) * 0.5, float(p.get("size_y", 0.5)) * 0.5
            cx0, cy0, cx1, cy1 = self._cell_range(px - hx, py - hy, px + hx, py + hy)
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self._pad_grid[(cx, cy)].append(idx)

        for idx, s in enumerate(self.segments):
            hw = float(s.get("width", 0.2)) * 0.5
            cx0, cy0, cx1, cy1 = self._cell_range(
                min(float(s["x1"]), float(s["x2"])) - hw,
                min(float(s["y1"]), float(s["y2"])) - hw,
                max(float(s["x1"]), float(s["x2"])) + hw,
                max(float(s["y1"]), float(s["y2"])) + hw,
            )
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self._seg_grid[(cx, cy)].append(idx)

        for idx, v in enumerate(self.vias):
            vx, vy, vr = float(v["x"]), float(v["y"]), float(v.get("size", 0.6)) * 0.5
            cx0, cy0, cx1, cy1 = self._cell_range(vx - vr, vy - vr, vx + vr, vy + vr)
            for cx in range(cx0, cx1 + 1):
                for cy in range(cy0, cy1 + 1):
                    self._via_grid[(cx, cy)].append(idx)

    def point_inside_board(self, x: float, y: float, margin_mm: float = 0.0) -> bool:
        """Return True iff `(x, y)` lies inside the outer `Edge.Cuts` polygon, outside every cutout, and `>= margin_mm` from edges."""
        if not self.outer_poly:
            return True
        if not self.outer_poly:
            return (
                self.bbox["min_x"] + margin_mm <= x <= self.bbox["max_x"] - margin_mm
                and self.bbox["min_y"] + margin_mm <= y <= self.bbox["max_y"] - margin_mm
            )
        if not _point_in_polygon(x, y, self.outer_poly):
            return False
        if margin_mm > 0.0 and _dist_to_poly_boundary(x, y, self.outer_poly) < margin_mm:
            return False
        for cut in self.cutouts:
            if _point_in_polygon(x, y, cut):
                return False
            if margin_mm > 0.0 and _dist_to_poly_boundary(x, y, cut) < margin_mm:
                return False
        return True

    def query_bbox(self, min_x: float, min_y: float, max_x: float, max_y: float) -> dict[str, list[dict[str, Any]]]:
        """Return all pads, segments, vias, and keepouts overlapping `[min_x..max_x, min_y..max_y]`."""
        cx0, cy0, cx1, cy1 = self._cell_range(min_x, min_y, max_x, max_y)
        p_ids: set[int] = set()
        s_ids: set[int] = set()
        v_ids: set[int] = set()
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                p_ids.update(self._pad_grid.get((cx, cy), ()))
                s_ids.update(self._seg_grid.get((cx, cy), ()))
                v_ids.update(self._via_grid.get((cx, cy), ()))

        out_pads = [
            self.pads[i]
            for i in sorted(p_ids)
            if float(self.pads[i]["x"]) + float(self.pads[i].get("size_x", 0.5)) * 0.5 >= min_x
            and float(self.pads[i]["x"]) - float(self.pads[i].get("size_x", 0.5)) * 0.5 <= max_x
            and float(self.pads[i]["y"]) + float(self.pads[i].get("size_y", 0.5)) * 0.5 >= min_y
            and float(self.pads[i]["y"]) - float(self.pads[i].get("size_y", 0.5)) * 0.5 <= max_y
        ]
        out_segs = [
            self.segments[i]
            for i in sorted(s_ids)
            if max(float(self.segments[i]["x1"]), float(self.segments[i]["x2"])) + float(self.segments[i].get("width", 0.2)) * 0.5 >= min_x
            and min(float(self.segments[i]["x1"]), float(self.segments[i]["x2"])) - float(self.segments[i].get("width", 0.2)) * 0.5 <= max_x
            and max(float(self.segments[i]["y1"]), float(self.segments[i]["y2"])) + float(self.segments[i].get("width", 0.2)) * 0.5 >= min_y
            and min(float(self.segments[i]["y1"]), float(self.segments[i]["y2"])) - float(self.segments[i].get("width", 0.2)) * 0.5 <= max_y
        ]
        out_vias = [
            self.vias[i]
            for i in sorted(v_ids)
            if float(self.vias[i]["x"]) + float(self.vias[i].get("size", 0.6)) * 0.5 >= min_x
            and float(self.vias[i]["x"]) - float(self.vias[i].get("size", 0.6)) * 0.5 <= max_x
            and float(self.vias[i]["y"]) + float(self.vias[i].get("size", 0.6)) * 0.5 >= min_y
            and float(self.vias[i]["y"]) - float(self.vias[i].get("size", 0.6)) * 0.5 <= max_y
        ]
        out_ko = [
            ko
            for ko in self.keepouts
            if ko["polygon"]
            and max(pt[0] for pt in ko["polygon"]) >= min_x
            and min(pt[0] for pt in ko["polygon"]) <= max_x
            and max(pt[1] for pt in ko["polygon"]) >= min_y
            and min(pt[1] for pt in ko["polygon"]) <= max_y
        ]
        return {"pads": out_pads, "segments": out_segs, "vias": out_vias, "keepouts": out_ko}

    def nearest_obstacles(
        self,
        x: float,
        y: float,
        layer: str = "F.Cu",
        exclude_net: str = "",
        radius_mm: float = 5.0,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Find nearest foreign copper pads, segments, vias, and keepouts within `radius_mm`."""
        q = self.query_bbox(x - radius_mm, y - radius_mm, x + radius_mm, y + radius_mm)
        hits: list[dict[str, Any]] = []
        for p in q["pads"]:
            pnet = str(p.get("net", ""))
            if exclude_net and pnet == exclude_net:
                continue
            lyrs = p.get("layers", [])
            on_lyr = "*.Cu" in lyrs or layer in lyrs or ("F&B.Cu" in lyrs and layer in ("F.Cu", "B.Cu"))
            if not on_lyr:
                continue
            px, py = float(p["x"]), float(p["y"])
            hx, hy = float(p.get("size_x", 0.5)) * 0.5, float(p.get("size_y", 0.5)) * 0.5
            qx = max(abs(x - px) - hx, 0.0)
            qy = max(abs(y - py) - hy, 0.0)
            d = math.hypot(qx, qy)
            if d <= radius_mm:
                hits.append({"kind": "pad", "ref": f"{p['reference']}.{p['pad_number']}", "net": pnet, "dist_mm": round(d, 3), "at": [round(px, 3), round(py, 3)]})
        for s in q["segments"]:
            snet = str(s.get("net", ""))
            if (exclude_net and snet == exclude_net) or str(s.get("layer", "")) != layer:
                continue
            d = max(0.0, _seg_dist_pt(x, y, float(s["x1"]), float(s["y1"]), float(s["x2"]), float(s["y2"])) - float(s.get("width", 0.2)) * 0.5)
            if d <= radius_mm:
                hits.append({"kind": "segment", "layer": layer, "net": snet, "dist_mm": round(d, 3)})
        for v in q["vias"]:
            vnet = str(v.get("net", ""))
            if exclude_net and vnet == exclude_net:
                continue
            d = max(0.0, math.hypot(x - float(v["x"]), y - float(v["y"])) - float(v.get("size", 0.6)) * 0.5)
            if d <= radius_mm:
                hits.append({"kind": "via", "net": vnet, "dist_mm": round(d, 3), "at": [round(float(v["x"]), 3), round(float(v["y"]), 3)]})
        for ko in q["keepouts"]:
            k_lyrs = ko.get("layers") or []
            if k_lyrs and "*.Cu" not in k_lyrs and layer not in k_lyrs and not ("F&B.Cu" in k_lyrs and layer in ("F.Cu", "B.Cu")):
                continue
            poly = ko.get("polygon") or []
            if not poly:
                continue
            d = 0.0 if _point_in_polygon(x, y, poly) else _dist_to_poly_boundary(x, y, poly)
            if d <= radius_mm:
                hits.append({"kind": "keepout", "name": str(ko.get("name", "")), "layer": layer, "dist_mm": round(d, 3)})
        hits.sort(key=lambda item: item["dist_mm"])
        return hits[:limit]

    def rasterize_window(
        self,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
        resolution_mm: float = 0.5,
        target_net: str = "",
    ) -> dict[str, Any]:
        """Build a compact multi-channel byte-packed occupancy tensor on the fly (`< 1 MB`).

        Channels (bitmask per cell in `bytes` array):
        - bit 0 (1): inside valid board (outside cutouts)
        - bit 1 (2): F.Cu obstacle copper
        - bit 2 (4): B.Cu obstacle copper
        - bit 3 (8): via or THT barrel
        - bit 4 (16): keepout zone
        - bit 5 (32): target_net copper (if specified)
        """
        span_x = max(1e-6, float(max_x) - float(min_x))
        span_y = max(1e-6, float(max_y) - float(min_y))
        res = max(0.02, float(resolution_mm), span_x / 512.0, span_y / 512.0)
        cols = max(1, min(512, int(math.ceil((span_x / res) - 1e-9))))
        rows = max(1, min(512, int(math.ceil((span_y / res) - 1e-9))))
        grid = bytearray(cols * rows)
        q = self.query_bbox(min_x - res, min_y - res, max_x + res, max_y + res)

        # Mark valid board cells + keepout cells
        for r in range(rows):
            cy = min_y + (r + 0.5) * res
            row_off = r * cols
            for c in range(cols):
                cx = min_x + (c + 0.5) * res
                val = 1 if self.point_inside_board(cx, cy) else 0
                for ko in q["keepouts"]:
                    if _point_in_polygon(cx, cy, ko["polygon"]):
                        val |= 16
                        break
                grid[row_off + c] = val

        def _paint_box(x0: float, y0: float, x1: float, y1: float, bit: int) -> None:
            c0 = max(0, int(math.floor((x0 - min_x) / res)))
            c1 = min(cols - 1, int(math.floor((x1 - min_x) / res)))
            r0 = max(0, int(math.floor((y0 - min_y) / res)))
            r1 = min(rows - 1, int(math.floor((y1 - min_y) / res)))
            for rr in range(r0, r1 + 1):
                off = rr * cols
                for cc in range(c0, c1 + 1):
                    grid[off + cc] |= bit

        for p in q["pads"]:
            px, py = float(p["x"]), float(p["y"])
            hx, hy = float(p.get("size_x", 0.5)) * 0.5, float(p.get("size_y", 0.5)) * 0.5
            lyrs = p.get("layers", [])
            bit = 0
            if "*.Cu" in lyrs:
                bit |= 2 | 4 | 8
            elif "F&B.Cu" in lyrs:
                bit |= 2 | 4
            else:
                if "F.Cu" in lyrs:
                    bit |= 2
                if "B.Cu" in lyrs:
                    bit |= 4
            if target_net and str(p.get("net", "")) == target_net:
                bit |= 32
            if bit:
                _paint_box(px - hx, py - hy, px + hx, py + hy, bit)

        for v in q["vias"]:
            vx, vy, vr = float(v["x"]), float(v["y"]), float(v.get("size", 0.6)) * 0.5
            bit = 2 | 4 | 8 | (32 if target_net and str(v.get("net", "")) == target_net else 0)
            _paint_box(vx - vr, vy - vr, vx + vr, vy + vr, bit)

        for s in q["segments"]:
            x1, y1, x2, y2 = float(s["x1"]), float(s["y1"]), float(s["x2"]), float(s["y2"])
            hw = float(s.get("width", 0.2)) * 0.5
            lay = str(s.get("layer", "F.Cu"))
            bit = (2 if lay == "F.Cu" else (4 if lay == "B.Cu" else 0))
            if target_net and str(s.get("net", "")) == target_net:
                bit |= 32
            if not bit:
                continue
            steps = max(1, int(math.ceil(math.hypot(x2 - x1, y2 - y1) / max(res * 0.5, 0.05))))
            for i in range(steps + 1):
                t = i / steps
                sx = x1 + (x2 - x1) * t
                sy = y1 + (y2 - y1) * t
                _paint_box(sx - hw, sy - hw, sx + hw, sy + hw, bit)

        return {
            "bbox_mm": {"min_x": round(min_x, 3), "min_y": round(min_y, 3), "max_x": round(max_x, 3), "max_y": round(max_y, 3)},
            "resolution_mm": res,
            "shape": [rows, cols],
            "memory_bytes": len(grid),
            "channels": {"board": 1, "F.Cu": 2, "B.Cu": 4, "via_tht": 8, "keepout": 16, "target_net": 32},
            "data": grid,
        }

    def rasterize_global_coarse(self, resolution_mm: float = 0.5) -> dict[str, Any]:
        """Level-1 global coarse board tensor (`~0.5 mm`, typically `< 0.5 MB`)."""
        return self.rasterize_window(
            self.bbox["min_x"], self.bbox["min_y"], self.bbox["max_x"], self.bbox["max_y"],
            resolution_mm=resolution_mm,
        )

    def rasterize_local_fine(
        self, cx: float, cy: float, window_mm: float = 20.0, resolution_mm: float = 0.05, target_net: str = ""
    ) -> dict[str, Any]:
        """Level-2 local fine routing tensor (`0.05 mm` over `20x20 mm`, `~0.16 MB`)."""
        half = max(2.0, float(window_mm) * 0.5)
        return self.rasterize_window(
            cx - half, cy - half, cx + half, cy + half,
            resolution_mm=resolution_mm,
            target_net=target_net,
        )


def build_spatial_digest(
    pcb_path: str,
    ref: str = "",
    center_mm: list[float] | None = None,
    window_mm: float = 20.0,
    grid_cells: int = 20,
) -> dict[str, Any]:
    """Generate a token-efficient 2D spatial digest (ASCII occupancy map + nearest obstacles + free via spots) for LLMs."""
    idx = BoardSpatialIndex(pcb_path)
    cx: float
    cy: float
    anchor_label = "board_center"

    if center_mm and len(center_mm) >= 2:
        cx, cy = float(center_mm[0]), float(center_mm[1])
        anchor_label = f"({cx:.2f}, {cy:.2f})"
    elif ref:
        match = next((fp for fp in idx.footprints if str(fp.get("reference", "")) == ref), None)
        if match is None:
            return {"status": "error", "error": f"Footprint '{ref}' not found on PCB."}
        b = match["bbox"]
        cx = (float(b["min_x"]) + float(b["max_x"])) * 0.5
        cy = (float(b["min_y"]) + float(b["max_y"])) * 0.5
        anchor_label = ref
    else:
        cx = (idx.bbox["min_x"] + idx.bbox["max_x"]) * 0.5
        cy = (idx.bbox["min_y"] + idx.bbox["max_y"]) * 0.5

    half = max(3.0, float(window_mm) * 0.5)
    cells = max(8, min(32, int(grid_cells)))
    res = (2.0 * half) / cells
    rast = idx.rasterize_window(cx - half, cy - half, cx + half, cy + half, resolution_mm=res)
    rows, cols = rast["shape"]
    data = rast["data"]

    ascii_rows: list[str] = []
    free_via_spots: list[list[float]] = []
    for r in range(rows):
        line_chars: list[str] = []
        wy = (cy - half) + (r + 0.5) * res
        for c in range(cols):
            val = data[r * cols + c]
            if not (val & 1):
                line_chars.append(" ")  # outside board / cutout
            elif val & 16:
                line_chars.append("K")  # keepout
            elif val & 8:
                line_chars.append("V")  # via or THT
            elif (val & 2) and (val & 4):
                line_chars.append("X")  # both F.Cu & B.Cu occupied
            elif val & 2:
                line_chars.append("F")  # F.Cu occupied
            elif val & 4:
                line_chars.append("B")  # B.Cu occupied
            else:
                line_chars.append(".")  # completely open on F.Cu & B.Cu
                if len(free_via_spots) < 12:
                    wx = (cx - half) + (c + 0.5) * res
                    if idx.point_inside_board(wx, wy, margin_mm=0.8):
                        free_via_spots.append([round(wx, 2), round(wy, 2)])
        ascii_rows.append("".join(line_chars))

    return {
        "status": "ok",
        "anchor": anchor_label,
        "center_mm": [round(cx, 3), round(cy, 3)],
        "window_mm": round(2.0 * half, 2),
        "cell_mm": round(res, 3),
        "board_cutouts": len(idx.cutouts),
        "keepouts_in_window": len(idx.query_bbox(cx - half, cy - half, cx + half, cy + half)["keepouts"]),
        "legend": "'.'=open, 'F'=F.Cu, 'B'=B.Cu, 'X'=both, 'V'=via/THT, 'K'=keepout, ' '=cutout/outside",
        "ascii_map": ascii_rows,
        "nearest_fcu_obstacles": idx.nearest_obstacles(cx, cy, layer="F.Cu", radius_mm=half, limit=8),
        "nearest_bcu_obstacles": idx.nearest_obstacles(cx, cy, layer="B.Cu", radius_mm=half, limit=8),
        "sample_open_via_spots_mm": free_via_spots,
    }
