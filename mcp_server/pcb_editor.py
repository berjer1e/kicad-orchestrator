"""Safe S-expression PCB layout editor, trace/via mutator, and obstacle-aware A* autorouter for KiCad 10.

This module eliminates the need for ad-hoc `pcbnew` SWIG scripts (which can hang on C++ wxWidgets
assertions in KiCad 10) or fragile regex edits by providing atomic, net-ID-validated S-expression
editing and 2-layer grid autorouting on `.kicad_pcb` files.
"""

from __future__ import annotations

import difflib
import heapq
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

try:
    import pcb_inspector
except ImportError:
    from . import pcb_inspector


def _assert_balanced_sexpr(text: str) -> None:
    """Verify balanced parentheses and quotes before writing a `.kicad_pcb` file."""
    depth = 0
    in_quotes = False
    escaped = False
    for ch in text:
        if in_quotes:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
        elif ch == '"':
            in_quotes = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("Refusing to write malformed S-expression: unexpected ')'.")
    if depth != 0 or in_quotes:
        raise ValueError("Refusing to write malformed S-expression: unbalanced parentheses or quotes.")


def _safe_write_pcb(
    source_text: str,
    dest: Path,
    new_text: str,
    *,
    dry_run: bool = False,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Validate S-expression balance, compute dry-run diff or atomically write `dest` with optional `.bak` backup."""
    _assert_balanced_sexpr(new_text)
    changed = new_text != source_text
    if dry_run:
        diff_lines = list(
            difflib.unified_diff(
                source_text.splitlines(),
                new_text.splitlines(),
                fromfile=dest.name,
                tofile=f"{dest.name} (proposed)",
                n=1,
                lineterm="",
            )
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        return {
            "dry_run": True,
            "changed": changed,
            "backup_path": None,
            "diff_summary": {
                "added_lines": added,
                "removed_lines": removed,
                "preview": diff_lines[:30],
            },
        }

    dest.parent.mkdir(parents=True, exist_ok=True)
    backup_path: str | None = None
    if create_backup and dest.is_file() and changed:
        bak = dest.with_name(dest.name + ".bak")
        shutil.copy2(dest, bak)
        backup_path = str(bak)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(dest.parent),
            prefix=f".{dest.stem}_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(new_text)
            tmp_path = Path(handle.name)
        os.replace(str(tmp_path), str(dest))
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    return {"dry_run": False, "changed": changed, "backup_path": backup_path}


def _resolve_target_and_output(
    pcb_path: str,
    output_path: str | None = None,
    suffix: str = "_edited",
) -> tuple[Path, Path, dict[str, Any]]:
    """Resolve input `.kicad_pcb` path and safe output destination respecting KiCad `.lck` files.

    Args:
        pcb_path: Path to the source `.kicad_pcb` file.
        output_path: Optional explicit output `.kicad_pcb` path.
        suffix: Filename stem suffix used when saving alongside a locked board.

    Returns:
        Tuple of `(source_path, destination_path, lock_info_dict)`.
    """
    source = Path(pcb_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"PCB file does not exist: {source}")
    lock_info = pcb_inspector.check_kicad_lock_files(str(source))
    if output_path is not None:
        dest = Path(output_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        return source, dest, lock_info
    if lock_info.get("target_locked"):
        dest = source.with_name(f"{source.stem}{suffix}{source.suffix}")
        return source, dest, lock_info
    return source, source, lock_info


def _parse_net_map(text: str) -> tuple[dict[str, int], dict[int, str], bool]:
    """Extract net declarations from a `.kicad_pcb` file (supporting integer-ID tables, KiCad 10 inline nets, and hybrid boards)."""
    name_to_id: dict[str, int] = {}
    id_to_name: dict[int, str] = {}
    for match in re.finditer(r'^\s*\(net\s+(\d+)\s+"([^"]*)"\)', text, flags=re.MULTILINE):
        net_id = int(match.group(1))
        net_name = match.group(2)
        name_to_id[net_name] = net_id
        id_to_name[net_id] = net_name

    inline_names = [m.group(1) for m in re.finditer(r'\(net\s+"([^"]+)"\)', text)]
    has_top_level_decls = bool(name_to_id)
    for net_name in sorted(set(inline_names)):
        if net_name not in name_to_id:
            next_id = max(id_to_name, default=0) + 1
            name_to_id[net_name] = next_id
            id_to_name[next_id] = net_name

    uses_int_ids = has_top_level_decls and not bool(inline_names)
    return name_to_id, id_to_name, uses_int_ids


def _format_net_token(net_id: int, id_to_name: dict[int, str], uses_int_ids: bool) -> str:
    """Format a `(net ...)` token as `(net <id>)` or `(net "<name>")` matching the board's format.

    Args:
        net_id: Resolved integer net ID.
        id_to_name: Mapping from integer ID to net name.
        uses_int_ids: True if the board uses top-level integer `(net <id> "<name>")` declarations.

    Returns:
        Formatted `(net ...)` S-expression token.
    """
    if uses_int_ids:
        return f"(net {int(net_id)})"
    return f'(net "{id_to_name[net_id]}")'


def _resolve_net_id(
    net_spec: str | int,
    name_to_id: dict[str, int],
    id_to_name: dict[int, str],
    allow_inline_register: bool = False,
) -> int:
    """Resolve a net name or integer net ID into a validated integer net ID."""
    if isinstance(net_spec, int):
        if net_spec in id_to_name:
            return net_spec
        raise ValueError(f"Unknown integer net ID {net_spec}.")
    raw = str(net_spec).strip()
    if raw in name_to_id:
        return name_to_id[raw]
    if raw.isdigit() and int(raw) in id_to_name:
        return int(raw)
    if not raw.startswith("/") and f"/{raw}" in name_to_id:
        return name_to_id[f"/{raw}"]
    if raw.startswith("/") and raw[1:] in name_to_id:
        return name_to_id[raw[1:]]
    if allow_inline_register and raw:
        next_id = max(id_to_name.keys(), default=0) + 1
        name_to_id[raw] = next_id
        id_to_name[next_id] = raw
        return next_id
    raise ValueError(f"Unknown net '{net_spec}'. Available nets: {sorted(name_to_id)[:30]}")


def _extract_top_level_blocks(
    text: str,
    tags: set[str],
) -> list[tuple[int, int, str, str]]:
    """Scan `.kicad_pcb` text for top-level S-expression blocks matching `tags`.

    Args:
        text: Raw `.kicad_pcb` file text.
        tags: Set of S-expression head tokens (e.g. `{"segment", "via", "footprint", "zone"}`).

    Returns:
        List of tuples `(start_idx, end_idx, tag_name, block_text)`.
    """
    results: list[tuple[int, int, str, str]] = []
    depth = 0
    in_str = False
    escaped = False
    i = 0
    n = len(text)
    block_start = -1
    block_tag = ""
    while i < n:
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "(":
                if depth == 1:
                    m_tag = re.match(r"\(([a-zA-Z0-9_]+)", text[i : i + 32])
                    if m_tag and m_tag.group(1) in tags:
                        block_start = i
                        block_tag = m_tag.group(1)
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 1 and block_start != -1:
                    results.append((block_start, i + 1, block_tag, text[block_start : i + 1]))
                    block_start = -1
                    block_tag = ""
        i += 1
    return results


def _format_segment(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: float,
    layer: str,
    net_token: str,
) -> str:
    """Format a KiCad 10 `(segment ...)` S-expression with the board-appropriate `(net ...)` token.

    Args:
        x1: Start X coordinate in mm.
        y1: Start Y coordinate in mm.
        x2: End X coordinate in mm.
        y2: End Y coordinate in mm.
        width: Trace width in mm.
        layer: Copper layer name (`"F.Cu"` or `"B.Cu"`).
        net_token: Formatted `(net ...)` token string.

    Returns:
        Formatted `(segment ...)` block string.
    """
    uid = str(uuid.uuid4())
    return (
        f"\t(segment\n"
        f"\t\t(start {round(x1, 4):g} {round(y1, 4):g})\n"
        f"\t\t(end {round(x2, 4):g} {round(y2, 4):g})\n"
        f"\t\t(width {round(width, 4):g})\n"
        f'\t\t(layer "{layer}")\n'
        f"\t\t{net_token}\n"
        f'\t\t(uuid "{uid}")\n'
        f"\t)"
    )


def _format_via(
    x: float,
    y: float,
    size: float,
    drill: float,
    layers: list[str],
    net_token: str,
) -> str:
    """Format a KiCad 10 `(via ...)` S-expression with the board-appropriate `(net ...)` token.

    Args:
        x: Via center X coordinate in mm.
        y: Via center Y coordinate in mm.
        size: Via pad diameter in mm.
        drill: Via drill diameter in mm.
        layers: Two-element layer list (e.g. `["F.Cu", "B.Cu"]`).
        net_token: Formatted `(net ...)` token string.

    Returns:
        Formatted `(via ...)` block string.
    """
    uid = str(uuid.uuid4())
    layer_str = " ".join(f'"{lyr}"' for lyr in layers)
    return (
        f"\t(via\n"
        f"\t\t(at {round(x, 4):g} {round(y, 4):g})\n"
        f"\t\t(size {round(size, 4):g})\n"
        f"\t\t(drill {round(drill, 4):g})\n"
        f"\t\t(layers {layer_str})\n"
        f"\t\t{net_token}\n"
        f'\t\t(uuid "{uid}")\n'
        f"\t)"
    )


def _format_arc(
    sx: float,
    sy: float,
    mx: float,
    my: float,
    ex: float,
    ey: float,
    width: float,
    layer: str,
    net_token: str,
) -> str:
    """Format a KiCad 10 copper `(arc ...)` S-expression block."""
    uid = str(uuid.uuid4())
    return (
        f"\t(arc\n"
        f"\t\t(start {round(sx, 4):g} {round(sy, 4):g})\n"
        f"\t\t(mid {round(mx, 4):g} {round(my, 4):g})\n"
        f"\t\t(end {round(ex, 4):g} {round(ey, 4):g})\n"
        f"\t\t(width {round(width, 4):g})\n"
        f'\t\t(layer "{layer}")\n'
        f"\t\t{net_token}\n"
        f'\t\t(uuid "{uid}")\n'
        f"\t)"
    )


def _format_cutout_items(cutouts: list[dict[str, Any]], sw: float) -> list[str]:
    """Format internal board cutouts/slots (`rect`, `circle`, `polygon`, `slot`) on `Edge.Cuts`."""
    items: list[str] = []
    for cut in cutouts:
        ctype = str(cut.get("type", "rect")).strip().lower()
        if ctype == "rect":
            cx0 = float(cut.get("x", cut.get("min_x", 0.0)))
            cy0 = float(cut.get("y", cut.get("min_y", 0.0)))
            cx1 = float(cut["max_x"]) if "max_x" in cut else (cx0 + float(cut.get("width", 5.0)))
            cy1 = float(cut["max_y"]) if "max_y" in cut else (cy0 + float(cut.get("height", 5.0)))
            items.append(
                f"\t(gr_rect\n"
                f"\t\t(start {round(cx0, 4):g} {round(cy0, 4):g})\n"
                f"\t\t(end {round(cx1, 4):g} {round(cy1, 4):g})\n"
                f"\t\t(stroke (width {sw:g}) (type default))\n"
                f"\t\t(fill no)\n"
                f'\t\t(layer "Edge.Cuts")\n'
                f'\t\t(uuid "{uuid.uuid4()}")\n'
                f"\t)"
            )
        elif ctype == "circle":
            cx = float(cut.get("x", 0.0))
            cy = float(cut.get("y", 0.0))
            rad = float(cut.get("radius", float(cut.get("diameter", 3.0)) * 0.5))
            items.append(
                f"\t(gr_circle\n"
                f"\t\t(center {round(cx, 4):g} {round(cy, 4):g})\n"
                f"\t\t(end {round(cx + rad, 4):g} {round(cy, 4):g})\n"
                f"\t\t(stroke (width {sw:g}) (type default))\n"
                f"\t\t(fill no)\n"
                f'\t\t(layer "Edge.Cuts")\n'
                f'\t\t(uuid "{uuid.uuid4()}")\n'
                f"\t)"
            )
        elif ctype == "polygon":
            pts = [(float(p[0]), float(p[1])) for p in (cut.get("points") or [])]
            if len(pts) >= 3:
                for (px1, py1), (px2, py2) in zip(pts, pts[1:] + [pts[0]]):
                    items.append(
                        f"\t(gr_line\n"
                        f"\t\t(start {round(px1, 4):g} {round(py1, 4):g})\n"
                        f"\t\t(end {round(px2, 4):g} {round(py2, 4):g})\n"
                        f"\t\t(stroke (width {sw:g}) (type default))\n"
                        f'\t\t(layer "Edge.Cuts")\n'
                        f'\t\t(uuid "{uuid.uuid4()}")\n'
                        f"\t)"
                    )
        elif ctype == "slot":
            x1, y1 = float(cut.get("x1", cut.get("x", 0.0))), float(cut.get("y1", cut.get("y", 0.0)))
            x2 = float(cut.get("x2", x1 + float(cut.get("length", 6.0))))
            y2 = float(cut.get("y2", y1))
            w = max(0.5, float(cut.get("width", 1.5)))
            r = w * 0.5
            dx, dy = x2 - x1, y2 - y1
            L = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / L * r, dx / L * r
            ux, uy = dx / L * r, dy / L * r
            items.extend([
                f'\t(gr_line (start {round(x1 + nx, 4):g} {round(y1 + ny, 4):g}) (end {round(x2 + nx, 4):g} {round(y2 + ny, 4):g}) (stroke (width {sw:g}) (type default)) (layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))',
                f'\t(gr_line (start {round(x2 - nx, 4):g} {round(y2 - ny, 4):g}) (end {round(x1 - nx, 4):g} {round(y1 - ny, 4):g}) (stroke (width {sw:g}) (type default)) (layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))',
                f'\t(gr_arc (start {round(x2 + nx, 4):g} {round(y2 + ny, 4):g}) (mid {round(x2 + ux, 4):g} {round(y2 + uy, 4):g}) (end {round(x2 - nx, 4):g} {round(y2 - ny, 4):g}) (stroke (width {sw:g}) (type default)) (layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))',
                f'\t(gr_arc (start {round(x1 - nx, 4):g} {round(y1 - ny, 4):g}) (mid {round(x1 - ux, 4):g} {round(y1 - uy, 4):g}) (end {round(x1 + nx, 4):g} {round(y1 + ny, 4):g}) (stroke (width {sw:g}) (type default)) (layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))',
            ])
        else:
            raise ValueError(f"Unsupported cutout type '{ctype}'. Use: rect, circle, polygon, slot.")
    return items


def _build_mouse_bites_blocks(outline: dict[str, Any], sw: float = 0.1) -> tuple[list[str], list[str]]:
    """Generate break-away routed cutout slots and a `board_only` NPTH mouse-bite footprint.

    Args:
        outline: Board outline dict containing a `mouse_bites` spec:
            `{axis: 'vertical'|'horizontal', gap_start_mm, gap_width_mm, tab_positions_mm,
            tab_width_mm=6.0, hole_drill_mm=0.55, holes_per_edge=5, ref='MB_TABS'}`.
        sw: `Edge.Cuts` stroke width in mm.

    Returns:
        Tuple `(edge_cut_blocks, footprint_blocks)`.
    """
    mb = outline.get("mouse_bites")
    if not isinstance(mb, dict):
        return [], []

    x0 = float(outline.get("x", outline.get("x_mm", outline.get("min_x", 0.0))))
    y0 = float(outline.get("y", outline.get("y_mm", outline.get("min_y", 0.0))))
    w = float(outline.get("width", outline.get("width_mm", float(outline.get("max_x", x0 + 100.0)) - x0)))
    h = float(outline.get("height", outline.get("height_mm", float(outline.get("max_y", y0 + 80.0)) - y0)))
    x1, y1 = x0 + w, y0 + h

    axis = str(mb.get("axis", "vertical")).strip().lower()
    gap_start = float(mb.get("gap_start_mm", x0 + w * 0.7 if axis == "vertical" else y0 + h * 0.7))
    gap_w = max(2.0, float(mb.get("gap_width_mm", 5.0)))
    gap_end = gap_start + gap_w
    tab_w = max(2.0, float(mb.get("tab_width_mm", 6.0)))
    drill = max(0.35, float(mb.get("hole_drill_mm", 0.55)))
    n_holes = max(2, int(mb.get("holes_per_edge", 5)))
    ref = str(mb.get("ref", "MB_TABS")).strip() or "MB_TABS"

    span_start, span_end = (y0, y1) if axis == "vertical" else (x0, x1)
    raw_tabs = mb.get("tab_positions_mm")
    if isinstance(raw_tabs, list) and raw_tabs:
        tab_centers = sorted(float(t) for t in raw_tabs)
    else:
        span_len = span_end - span_start
        tab_centers = [span_start + span_len * f for f in (0.2, 0.5, 0.8)]

    # Build internal routed rectangular cutouts between tabs (inset 1.5 mm from outer edges so outer Edge.Cuts stays closed)
    margin = float(mb.get("outer_margin_mm", 1.5))
    intervals: list[tuple[float, float]] = []
    cur = span_start + margin
    for tc in tab_centers:
        t0 = max(cur, tc - tab_w * 0.5)
        t1 = min(span_end - margin, tc + tab_w * 0.5)
        if t0 - cur >= 1.0:
            intervals.append((cur, t0))
        cur = max(cur, t1)
    if (span_end - margin) - cur >= 1.0:
        intervals.append((cur, span_end - margin))

    edge_items: list[str] = []
    for a, b in intervals:
        if axis == "vertical":
            cut_spec = {"type": "rect", "min_x": gap_start, "min_y": a, "max_x": gap_end, "max_y": b}
        else:
            cut_spec = {"type": "rect", "min_x": a, "min_y": gap_start, "max_x": b, "max_y": gap_end}
        edge_items.extend(_format_cutout_items([cut_spec], sw))

    # Build NPTH mouse-bite perforation footprint along both break-away edges of every tab
    pad_lines: list[str] = []
    pitch = (tab_w - 1.2) / max(1, n_holes - 1) if n_holes > 1 else 0.0
    for tc in tab_centers:
        start_c = tc - (tab_w - 1.2) * 0.5
        for edge_pos in (gap_start, gap_end):
            for k in range(n_holes):
                c_pos = start_c + k * pitch
                hx, hy = (edge_pos, c_pos) if axis == "vertical" else (c_pos, edge_pos)
                pad_lines.append(
                    f'\t\t(pad "" np_thru_hole circle (at {round(hx, 4):g} {round(hy, 4):g}) '
                    f'(size {drill:g} {drill:g}) (drill {drill:g}) (layers "*.Cu" "*.Mask") '
                    f'(uuid "{uuid.uuid4()}"))'
                )

    fp_block = (
        f'\t(footprint "MouseBites:Breakaway_Tabs"\n'
        f'\t\t(layer "F.Cu")\n'
        f'\t\t(uuid "{uuid.uuid4()}")\n'
        f'\t\t(at 0 0)\n'
        f'\t\t(property "Reference" "{ref}" (at 0 0) (layer "F.Fab") (hide yes) (uuid "{uuid.uuid4()}") (effects (font (size 1 1) (thickness 0.15))))\n'
        f'\t\t(property "Value" "MOUSE_BITES" (at 0 0) (layer "F.Fab") (hide yes) (uuid "{uuid.uuid4()}") (effects (font (size 1 1) (thickness 0.15))))\n'
        f'\t\t(attr board_only exclude_from_pos_files exclude_from_bom)\n'
        + "\n".join(pad_lines)
        + "\n\t)"
    )
    return edge_items, [fp_block]


def _format_edge_cuts(outline: dict[str, Any]) -> list[str]:
    """Generate `Edge.Cuts` graphic blocks supporting rect, rounded rect, custom polygon `points`, and internal `cutouts`."""
    sw = float(outline.get("stroke_width", 0.1))
    cutouts = outline.get("cutouts") or []

    if "points" in outline and isinstance(outline["points"], list) and len(outline["points"]) >= 3:
        pts = [(float(p[0]), float(p[1])) for p in outline["points"]]
        items: list[str] = []
        for (px1, py1), (px2, py2) in zip(pts, pts[1:] + [pts[0]]):
            items.append(
                f"\t(gr_line\n"
                f"\t\t(start {round(px1, 4):g} {round(py1, 4):g})\n"
                f"\t\t(end {round(px2, 4):g} {round(py2, 4):g})\n"
                f"\t\t(stroke (width {sw:g}) (type default))\n"
                f'\t\t(layer "Edge.Cuts")\n'
                f'\t\t(uuid "{uuid.uuid4()}")\n'
                f"\t)"
            )
        if cutouts:
            items.extend(_format_cutout_items(cutouts, sw))
        return items

    if cutouts and not any(k in outline for k in ("width", "width_mm", "max_x", "height", "height_mm", "max_y")):
        return _format_cutout_items(cutouts, sw)

    x0 = float(outline.get("x", outline.get("x_mm", outline.get("min_x", 0.0))))
    y0 = float(outline.get("y", outline.get("y_mm", outline.get("min_y", 0.0))))
    if "width" in outline or "width_mm" in outline:
        w = float(outline.get("width", outline.get("width_mm", 0.0)))
    elif "max_x" in outline:
        w = float(outline["max_x"]) - x0
    else:
        raise ValueError("board_outline requires 'width' (or 'width_mm' / 'max_x') or 'points'.")
    if "height" in outline or "height_mm" in outline:
        h = float(outline.get("height", outline.get("height_mm", 0.0)))
    elif "max_y" in outline:
        h = float(outline["max_y"]) - y0
    else:
        raise ValueError("board_outline requires 'height' (or 'height_mm' / 'max_y') or 'points'.")
    r = float(outline.get("corner_radius_mm", outline.get("corner_radius", 0.0)))
    x1 = x0 + w
    y1 = y0 + h

    if r <= 0.0:
        uid = str(uuid.uuid4())
        items = [
            f"\t(gr_rect\n"
            f"\t\t(start {round(x0, 4):g} {round(y0, 4):g})\n"
            f"\t\t(end {round(x1, 4):g} {round(y1, 4):g})\n"
            f"\t\t(stroke (width {sw:g}) (type default))\n"
            f"\t\t(fill no)\n"
            f'\t\t(layer "Edge.Cuts")\n'
            f'\t\t(uuid "{uid}")\n'
            f"\t)"
        ]
        if cutouts:
            items.extend(_format_cutout_items(cutouts, sw))
        return items

    r = min(r, w / 2.0, h / 2.0)
    k = r * (1.0 - math.sqrt(0.5))
    lines = [
        (x0 + r, y0, x1 - r, y0),
        (x1, y0 + r, x1, y1 - r),
        (x1 - r, y1, x0 + r, y1),
        (x0, y1 - r, x0, y0 + r),
    ]
    arcs = [
        (x1 - r, y0, x1 - k, y0 + k, x1, y0 + r),
        (x1, y1 - r, x1 - k, y1 - k, x1 - r, y1),
        (x0 + r, y1, x0 + k, y1 - k, x0, y1 - r),
        (x0, y0 + r, x0 + k, y0 + k, x0 + r, y0),
    ]
    items = []
    for sx, sy, ex, ey in lines:
        uid = str(uuid.uuid4())
        items.append(
            f"\t(gr_line\n"
            f"\t\t(start {round(sx, 4):g} {round(sy, 4):g})\n"
            f"\t\t(end {round(ex, 4):g} {round(ey, 4):g})\n"
            f"\t\t(stroke (width {sw:g}) (type default))\n"
            f'\t\t(layer "Edge.Cuts")\n'
            f'\t\t(uuid "{uid}")\n'
            f"\t)"
        )
    for sx, sy, mx, my, ex, ey in arcs:
        uid = str(uuid.uuid4())
        items.append(
            f"\t(gr_arc\n"
            f"\t\t(start {round(sx, 4):g} {round(sy, 4):g})\n"
            f"\t\t(mid {round(mx, 4):g} {round(my, 4):g})\n"
            f"\t\t(end {round(ex, 4):g} {round(ey, 4):g})\n"
            f"\t\t(stroke (width {sw:g}) (type default))\n"
            f'\t\t(layer "Edge.Cuts")\n'
            f'\t\t(uuid "{uid}")\n'
            f"\t)"
        )
    if cutouts:
        items.extend(_format_cutout_items(cutouts, sw))
    return items


def _resolve_zone_points(zone_spec: dict[str, Any], fallback_bbox: dict[str, float] | None = None) -> list[tuple[float, float]]:
    """Extract zone polygon vertices from `points`, `min_x..max_y`, `x/y/width/height`, or `fallback_bbox`."""
    if "points" in zone_spec and zone_spec["points"]:
        return [(float(p[0]), float(p[1])) for p in zone_spec["points"]]
    if all(k in zone_spec for k in ("min_x", "min_y", "max_x", "max_y")):
        x0, y0 = float(zone_spec["min_x"]), float(zone_spec["min_y"])
        x1, y1 = float(zone_spec["max_x"]), float(zone_spec["max_y"])
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if "width" in zone_spec and "height" in zone_spec:
        x0 = float(zone_spec.get("x", 0.0))
        y0 = float(zone_spec.get("y", 0.0))
        w = float(zone_spec["width"])
        h = float(zone_spec["height"])
        return [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
    if fallback_bbox is not None:
        inset = float(zone_spec.get("inset_mm", 0.3))
        x0 = float(fallback_bbox["min_x"]) + inset
        y0 = float(fallback_bbox["min_y"]) + inset
        x1 = float(fallback_bbox["max_x"]) - inset
        y1 = float(fallback_bbox["max_y"]) - inset
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    raise ValueError("Zone spec requires 'width'+'height', 'min_x/min_y/max_x/max_y', or 'points'.")


def _format_keepout_zone(zone_spec: dict[str, Any], fallback_bbox: dict[str, float] | None = None) -> str:
    """Generate a KiCad 10 `(zone ... (keepout ...))` rule area block for RF antennas, inductors, or HV isolation."""
    uid = str(uuid.uuid4())
    pts = _resolve_zone_points(zone_spec, fallback_bbox=fallback_bbox)
    xy_str = " ".join(f"(xy {round(px, 4):g} {round(py, 4):g})" for px, py in pts)
    layers = zone_spec.get("layers")
    if isinstance(layers, list) and layers:
        lyr_line = "\t\t(layers " + " ".join(f'"{lyr}"' for lyr in layers) + ")"
    else:
        single_lyr = str(zone_spec.get("layer", "*.Cu"))
        lyr_line = f'\t\t(layers "{single_lyr}")' if "*" in single_lyr or "&" in single_lyr else f'\t\t(layer "{single_lyr}")'
    name = str(zone_spec.get("name", "Keepout")).replace('"', "'")
    ko = zone_spec.get("keepout") if isinstance(zone_spec.get("keepout"), dict) else {}

    def _ko_val(key: str, default_disallow: bool) -> str:
        disallow = bool(ko.get(key, zone_spec.get(f"disallow_{key}", default_disallow)))
        return "not_allowed" if disallow else "allowed"

    return (
        f"\t(zone\n"
        f"\t\t(net 0)\n"
        f'\t\t(net_name "")\n'
        f"{lyr_line}\n"
        f'\t\t(uuid "{uid}")\n'
        f'\t\t(name "{name}")\n'
        f"\t\t(hatch edge 0.5)\n"
        f"\t\t(connect_pads (clearance 0))\n"
        f"\t\t(min_thickness 0.25)\n"
        f"\t\t(filled_areas_thickness no)\n"
        f"\t\t(keepout\n"
        f"\t\t\t(tracks {_ko_val('tracks', True)})\n"
        f"\t\t\t(vias {_ko_val('vias', True)})\n"
        f"\t\t\t(pads {_ko_val('pads', False)})\n"
        f"\t\t\t(copperpour {_ko_val('copperpour', True)})\n"
        f"\t\t\t(footprints {_ko_val('footprints', False)})\n"
        f"\t\t)\n"
        f"\t\t(fill (thermal_gap 0.5) (thermal_bridge_width 0.5))\n"
        f"\t\t(polygon\n"
        f"\t\t\t(pts\n"
        f"\t\t\t\t{xy_str}\n"
        f"\t\t\t)\n"
        f"\t\t)\n"
        f"\t)"
    )


def _format_zone(
    zone_spec: dict[str, Any],
    net_id: int,
    net_name: str,
    fallback_bbox: dict[str, float] | None = None,
) -> str:
    """Generate a KiCad 10 copper `(zone ...)` or keepout `(zone ... (keepout ...))` S-expression block."""
    if zone_spec.get("keepout") is not None or str(zone_spec.get("kind", "")).lower() == "keepout":
        return _format_keepout_zone(zone_spec, fallback_bbox=fallback_bbox)

    uid = str(uuid.uuid4())
    layer = str(zone_spec.get("layer", "B.Cu"))
    clearance = float(zone_spec.get("clearance_mm", 0.3))
    min_thick = float(zone_spec.get("min_thickness_mm", 0.25))
    thermal_gap = float(zone_spec.get("thermal_gap_mm", 0.5))
    thermal_bridge = float(zone_spec.get("thermal_bridge_mm", 0.5))
    priority = int(zone_spec.get("priority", 0))
    connect_mode = str(zone_spec.get("connect_pads", "thermal")).strip().lower()
    island_mode = str(zone_spec.get("island_removal_mode", "")).strip().lower()
    min_island = float(zone_spec.get("min_island_area_mm2", 10.0))

    pts = _resolve_zone_points(zone_spec, fallback_bbox=fallback_bbox)
    xy_str = " ".join(f"(xy {round(px, 4):g} {round(py, 4):g})" for px, py in pts)

    if connect_mode in ("solid", "yes", "full"):
        conn_line = f"\t\t(connect_pads yes (clearance {clearance:g}))"
    elif connect_mode in ("none", "no"):
        conn_line = f"\t\t(connect_pads no (clearance {clearance:g}))"
    else:
        conn_line = f"\t\t(connect_pads (clearance {clearance:g}))"

    extra_lines: list[str] = []
    if priority > 0:
        extra_lines.append(f"\t\t(priority {priority})")
    if zone_spec.get("name"):
        extra_lines.append(f'\t\t(name "{str(zone_spec["name"]).replace(chr(34), chr(39))}")')

    island_clause = ""
    if island_mode == "never":
        island_clause = " (island_removal_mode 1)"
    elif island_mode == "below_area":
        island_clause = f" (island_removal_mode 2) (island_area_min {min_island:g})"
    elif island_mode == "always":
        island_clause = " (island_removal_mode 0)"

    extra_str = ("\n" + "\n".join(extra_lines)) if extra_lines else ""
    return (
        f"\t(zone\n"
        f"\t\t(net {int(net_id)})\n"
        f'\t\t(net_name "{net_name}")\n'
        f'\t\t(layer "{layer}")\n'
        f'\t\t(uuid "{uid}"){extra_str}\n'
        f"\t\t(hatch edge 0.5)\n"
        f"{conn_line}\n"
        f"\t\t(min_thickness {min_thick:g})\n"
        f"\t\t(filled_areas_thickness no)\n"
        f"\t\t(fill yes (thermal_gap {thermal_gap:g}) (thermal_bridge_width {thermal_bridge:g}){island_clause})\n"
        f"\t\t(polygon\n"
        f"\t\t\t(pts\n"
        f"\t\t\t\t{xy_str}\n"
        f"\t\t\t)\n"
        f"\t\t)\n"
        f"\t)"
    )


_ALLOWED_PLACEMENT_KEYS = {
    "x",
    "x_mm",
    "y",
    "y_mm",
    "rotation",
    "rotation_deg",
    "layer",
    "side",
    "flip",
    "ref_at",
    "hide_value",
    "anchor",
}


def _ensure_footprint_lib_prefix(block: str, fp_path: Path, explicit_lib: str = "") -> str:
    """Ensure `(footprint "Lib:Name"` preserves `<LibName>:` when loaded from `<LibName>.pretty/`."""
    m_fp = re.match(r'^(\s*\(footprint\s+")([^"]+)(")', block)
    if not m_fp:
        return block
    cur_name = m_fp.group(2)
    if ":" in cur_name:
        return block
    lib_name = explicit_lib.strip() or (fp_path.parent.stem if fp_path.parent.suffix.lower() == ".pretty" else "")
    if not lib_name:
        return block
    return f'{m_fp.group(1)}{lib_name}:{cur_name}{m_fp.group(3)}{block[m_fp.end():]}'


def _compute_origin_for_anchor(
    block: str,
    target_x: float,
    target_y: float,
    rotation_deg: float,
    anchor: str = "origin",
) -> tuple[float, float]:
    """Convert `(target_x, target_y)` into KiCad footprint `(at fx fy)` origin for `anchor='origin'|'center'`."""
    if str(anchor).strip().lower() != "center":
        return target_x, target_y
    geom = pcb_inspector._compute_local_footprint_geometry(block)
    cx, cy = float(geom["center_offset"][0]), float(geom["center_offset"][1])
    ang = -math.radians(float(rotation_deg))
    cos_a, sin_a = math.cos(ang), math.sin(ang)
    fx = target_x - (cx * cos_a - cy * sin_a)
    fy = target_y - (cx * sin_a + cy * cos_a)
    return round(fx, 4), round(fy, 4)


def _flip_footprint_block(block: str, target_layer: str) -> str:
    """Flip a `(footprint ...)` between `F.Cu` and `B.Cu`, mirroring child X coordinates and F.*/B.* layers."""
    layer_swap = {
        "F.Cu": "B.Cu",
        "B.Cu": "F.Cu",
        "F.SilkS": "B.SilkS",
        "B.SilkS": "F.SilkS",
        "F.Silkscreen": "B.Silkscreen",
        "B.Silkscreen": "F.Silkscreen",
        "F.Mask": "B.Mask",
        "B.Mask": "F.Mask",
        "F.Paste": "B.Paste",
        "B.Paste": "F.Paste",
        "F.CrtYd": "B.CrtYd",
        "B.CrtYd": "F.CrtYd",
        "F.Courtyard": "B.Courtyard",
        "B.Courtyard": "F.Courtyard",
        "F.Fab": "B.Fab",
        "B.Fab": "F.Fab",
    }
    hdr_end = re.search(r"\((?:property|fp_text|fp_line|fp_rect|fp_circle|fp_arc|fp_poly|pad|model)\b", block)
    split_idx = hdr_end.start() if hdr_end else len(block)
    hdr, body = block[:split_idx], block[split_idx:]
    hdr = re.sub(r'(\(layer\s+")[^"]+(")', rf"\1{target_layer}\2", hdr, count=1)

    def _swap_layers_token(m: re.Match[str]) -> str:
        """Swap `F.*` and `B.*` layer names inside quoted strings."""
        val = m.group(1)
        return f'"{layer_swap.get(val, val)}"'

    body = re.sub(r'"([FB]\.(?:Cu|SilkS|Silkscreen|Mask|Paste|CrtYd|Courtyard|Fab))"', _swap_layers_token, body)

    def _mirror_coord_and_angle(m: re.Match[str]) -> str:
        """Mirror Y coordinate (KiCad native B.Cu flip across X-axis) and invert optional local angle."""
        tag, xs, ys, ang_s = m.group(1), m.group(2), m.group(3), m.group(4)
        nx = float(xs)
        ny = -float(ys)
        if nx == 0.0:
            nx = 0.0
        if ny == 0.0:
            ny = 0.0
        if ang_s is not None:
            nang = (-float(ang_s)) % 360.0
            return f"({tag} {nx:g} {ny:g} {nang:g})"
        return f"({tag} {nx:g} {ny:g})"

    body = re.sub(
        r"\((at|start|end|mid|center|xy)\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)",
        _mirror_coord_and_angle,
        body,
    )

    if target_layer == "B.Cu":
        wrapped = f"(root\n{body}\n)"
        prop_spans = _extract_top_level_blocks(wrapped, {"property", "fp_text"})
        if prop_spans:
            b_parts: list[str] = []
            b_last = 0
            for ps, pe, _pt, pblk in prop_spans:
                upd_p = pblk
                if '"B.SilkS"' in upd_p or '"B.Silkscreen"' in upd_p or '"B.Fab"' in upd_p:
                    if "(justify" in upd_p:
                        if "mirror" not in upd_p:
                            upd_p = re.sub(r"\(justify\s+([^)]*)\)", r"(justify \1 mirror)", upd_p, count=1)
                    else:
                        upd_p = re.sub(r"(\(effects\b)", r"\1 (justify mirror)", upd_p, count=1)
                b_parts.append(wrapped[b_last:ps])
                b_parts.append(upd_p)
                b_last = pe
            b_parts.append(wrapped[b_last:])
            rebuilt = "".join(b_parts)
            body = rebuilt[len("(root\n") : -len("\n)")]
    else:
        body = re.sub(r"\s*\(justify\s+mirror\)", "", body)
        body = re.sub(r"\(justify\s+([^)]*?)\s+mirror\)", r"(justify \1)", body)

    return hdr + body


def _update_footprint_block(block: str, spec: dict[str, Any]) -> str:
    """Update a `(footprint ...)` block's position (`x`/`x_mm`, `y`/`y_mm`, `anchor`), rotation, `layer`/`flip`, and `ref_at`."""
    if not isinstance(spec, dict):
        raise ValueError(f"Placement spec must be an object, got {type(spec).__name__}.")
    if not any(k in spec for k in _ALLOWED_PLACEMENT_KEYS):
        raise ValueError(
            f"Unsupported placement keys {sorted(spec)}. Expected keys from {sorted(_ALLOWED_PLACEMENT_KEYS)}."
        )

    updated = block
    desired_layer: str | None = None
    m_cur_layer = re.search(r'\(layer\s+"([^"]+)"\)', updated)
    cur_layer = m_cur_layer.group(1) if m_cur_layer else "F.Cu"
    if "layer" in spec or "side" in spec:
        raw_lyr = str(spec.get("layer", spec.get("side", ""))).strip()
        if raw_lyr.lower() in ("b", "back", "bottom", "b.cu"):
            desired_layer = "B.Cu"
        elif raw_lyr.lower() in ("f", "front", "top", "f.cu"):
            desired_layer = "F.Cu"
    if spec.get("flip"):
        desired_layer = "B.Cu" if cur_layer == "F.Cu" else "F.Cu"
    if desired_layer and desired_layer != cur_layer:
        updated = _flip_footprint_block(updated, desired_layer)

    if ("x" in spec or "x_mm" in spec) and ("y" in spec or "y_mm" in spec):
        raw_x = float(spec.get("x", spec.get("x_mm", 0.0)))
        raw_y = float(spec.get("y", spec.get("y_mm", 0.0)))
        m_old_at = re.search(
            r"\(footprint\s+\"[^\"]+\"(?:\s+\([a-zA-Z0-9_]+[^\)]*\))*?\s+\(at\s+[-0-9.]+\s+[-0-9.]+(?:\s+([-0-9.]+))?\)",
            updated,
        )
        old_rot = float(m_old_at.group(1)) if (m_old_at and m_old_at.group(1) is not None) else 0.0
        rot = spec.get("rotation", spec.get("rotation_deg"))
        if rot is None:
            rot = old_rot
        rot_val = float(rot) if rot is not None else 0.0
        x, y = _compute_origin_for_anchor(
            updated,
            raw_x,
            raw_y,
            rot_val,
            anchor=str(spec.get("anchor", "origin")),
        )
        at_str = (
            f"(at {round(x, 4):g} {round(y, 4):g} {round(rot_val, 4):g})"
            if rot is not None and rot_val != 0.0
            else f"(at {round(x, 4):g} {round(y, 4):g})"
        )
        updated = re.sub(
            r"(\(footprint\s+\"[^\"]+\"(?:\s+\([a-zA-Z0-9_]+[^\)]*\))*?\s+)\(at\s+[-0-9.]+\s+[-0-9.]+(?:\s+[-0-9.]+)?\)",
            rf"\1{at_str}",
            updated,
            count=1,
        )
        delta_rot = (rot_val - old_rot) % 360.0
        if abs(delta_rot) > 1e-6 and abs(delta_rot - 360.0) > 1e-6:
            def _rot_pad_at(m_pad: re.Match[str]) -> str:
                prefix, px_s, py_s, pang_s = m_pad.group(1), m_pad.group(2), m_pad.group(3), m_pad.group(4)
                cur_ang = float(pang_s) if pang_s is not None else 0.0
                new_ang = round((cur_ang + delta_rot) % 360.0, 4)
                if new_ang == 0.0:
                    return f"{prefix}(at {px_s} {py_s})"
                return f"{prefix}(at {px_s} {py_s} {new_ang:g})"
            updated = re.sub(
                r'(\(pad\s+"[^"]*"\s+\S+\s+\S+\s+)\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)',
                _rot_pad_at,
                updated,
            )

    if "ref_at" in spec and isinstance(spec["ref_at"], (list, tuple)) and len(spec["ref_at"]) >= 2:
        rx, ry = float(spec["ref_at"][0]), float(spec["ref_at"][1])
        rrot = float(spec["ref_at"][2]) if len(spec["ref_at"]) >= 3 else 0.0
        ref_at_str = (
            f"(at {round(rx, 4):g} {round(ry, 4):g} {round(rrot, 4):g})"
            if rrot != 0.0
            else f"(at {round(rx, 4):g} {round(ry, 4):g})"
        )
        updated = re.sub(
            r'(\(property\s+"Reference"\s+"[^"]+"\s+)\(at\s+[-0-9.]+\s+[-0-9.]+(?:\s+[-0-9.]+)?\)',
            rf"\1{ref_at_str}",
            updated,
            count=1,
        )
    if spec.get("hide_value"):
        updated = re.sub(
            r'(\(property\s+"Value"\s+"[^"]+"(?:\s+\([^)]*\))*?)\)',
            lambda m: m.group(0) if "(hide yes)" in m.group(0) else m.group(1) + " (hide yes))",
            updated,
            count=1,
        )
    return updated


def _insert_before_board_end(text: str, new_blocks: list[str]) -> str:
    """Insert formatted top-level S-expression blocks before `(zone ...)` or the closing `)` of a board.

    Args:
        text: Existing `.kicad_pcb` text.
        new_blocks: List of formatted top-level S-expression strings to insert.

    Returns:
        Updated `.kicad_pcb` text.
    """
    if not new_blocks:
        return text
    zone_idx = text.find("\t(zone\n")
    if zone_idx != -1:
        return text[:zone_idx] + "\n".join(new_blocks) + "\n" + text[zone_idx:]
    end_idx = text.rfind(")")
    if end_idx == -1:
        raise ValueError("Invalid .kicad_pcb file: missing closing parenthesis.")
    return text[:end_idx] + "\n".join(new_blocks) + "\n)\n"


def _replace_footprint_preserving_nets(
    old_block: str,
    spec: str | dict[str, Any],
) -> str:
    """Swap a footprint block with a `.kicad_mod` template while keeping Reference, Value, position, and pad nets."""
    fp_path_str = spec if isinstance(spec, str) else str(spec.get("fp_path", ""))
    fp_path = Path(fp_path_str).expanduser().resolve()
    if not fp_path.is_file():
        raise FileNotFoundError(f"Replacement footprint file not found: {fp_path}")

    raw = fp_path.read_text(encoding="utf-8")
    new_blocks = _extract_top_level_blocks(f"(library\n{raw}\n)\n", {"footprint"})
    if not new_blocks:
        raise ValueError(f"No (footprint ...) block found in {fp_path}")
    explicit_lib = str(spec.get("library", "")) if isinstance(spec, dict) else ""
    new_block = _ensure_footprint_lib_prefix(new_blocks[0][3], fp_path, explicit_lib=explicit_lib)

    m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', old_block) or re.search(
        r'\(fp_text\s+reference\s+"([^"]+)"', old_block
    )
    m_val = re.search(r'\(property\s+"Value"\s+"([^"]+)"', old_block) or re.search(
        r'\(fp_text\s+value\s+"([^"]+)"', old_block
    )
    header_end = re.search(r"\((?:property|fp_text|fp_line|fp_rect|fp_circle|pad|model)\b", old_block)
    old_hdr = old_block[: header_end.start()] if header_end else old_block
    m_at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", old_hdr)

    ref = m_ref.group(1) if m_ref else "REF?"
    val = m_val.group(1) if m_val else ""
    old_x = float(m_at.group(1)) if m_at else 0.0
    old_y = float(m_at.group(2)) if m_at else 0.0
    old_rot = float(m_at.group(3)) if (m_at and m_at.group(3)) else 0.0

    if isinstance(spec, dict):
        x = float(spec.get("x", old_x))
        y = float(spec.get("y", old_y))
        rot = float(spec.get("rotation", old_rot))
    else:
        x, y, rot = old_x, old_y, old_rot

    old_pad_nets: dict[str, str] = {}
    for _ps, _pe, _pt, pblk in _extract_top_level_blocks(old_block, {"pad"}):
        pm = re.match(r'\(pad\s+"([^"]+)"', pblk)
        nm = re.search(r'\(net\s+(?:\d+\s+"([^"]*)"|"([^"]+)"|(\d+))\)', pblk)
        if pm and nm:
            net_tok = nm.group(1) or nm.group(2) or nm.group(3)
            if net_tok:
                old_pad_nets[pm.group(1)] = net_tok

    at_str = f"\t\t(at {x:g} {y:g}" + (f" {rot:g}" if rot else "") + ")"
    new_hdr_end = re.search(r"\((?:property|fp_text|fp_line|fp_rect|fp_circle|pad|model)\b", new_block)
    split_pos = new_hdr_end.start() if new_hdr_end else len(new_block)
    new_hdr, new_body = new_block[:split_pos], new_block[split_pos:]
    if re.search(r"\(at\s+[^\)]+\)", new_hdr):
        new_hdr = re.sub(r"[ \t]*\(at\s+[^\)]+\)", at_str, new_hdr, count=1)
    else:
        m_layer = re.search(r'(\(layer\s+"[^"]+"\))', new_hdr)
        if m_layer:
            new_hdr = new_hdr[: m_layer.end()] + "\n" + at_str + new_hdr[m_layer.end() :]
        else:
            new_hdr = new_hdr.replace("\n", f"\n{at_str}\n", 1)
    new_block = new_hdr + new_body

    new_block = re.sub(
        r'(\(property\s+"Reference"\s+)"[^"]*"',
        rf'\1"{ref}"',
        new_block,
        count=1,
    )
    new_block = re.sub(
        r'(\(fp_text\s+reference\s+)"[^"]*"',
        rf'\1"{ref}"',
        new_block,
        count=1,
    )
    if val:
        new_block = re.sub(
            r'(\(property\s+"Value"\s+)"[^"]*"',
            rf'\1"{val}"',
            new_block,
            count=1,
        )
        new_block = re.sub(
            r'(\(fp_text\s+value\s+)"[^"]*"',
            rf'\1"{val}"',
            new_block,
            count=1,
        )

    pad_spans = _extract_top_level_blocks(new_block, {"pad"})
    for pstart, pend, _ptag, pblk in reversed(pad_spans):
        pm = re.match(r'\(pad\s+"([^"]+)"', pblk)
        if not pm:
            continue
        pnum = pm.group(1)
        net_val = old_pad_nets.get(pnum)
        updated_pad = re.sub(r'\n?[ \t]*\(net\s+(?:\d+\s+"[^"]*"|"[^"]*"|\d+)\)', "", pblk)
        if net_val:
            net_line = f'\t\t\t(net "{net_val}")'
            close_p = updated_pad.rfind(")")
            updated_pad = updated_pad[:close_p].rstrip() + "\n" + net_line + "\n\t\t" + updated_pad[close_p:]
        if not re.search(r'\(uuid\s+"[^"]+"\)', updated_pad):
            close_p = updated_pad.rfind(")")
            updated_pad = updated_pad[:close_p].rstrip() + f'\n\t\t\t(uuid "{uuid.uuid4()}")\n\t\t' + updated_pad[close_p:]
        new_block = new_block[:pstart] + updated_pad + new_block[pend:]

    return "\t" + new_block.strip()


def _clean_board_silkscreen_globally(text: str, hide_value: bool = False) -> tuple[str, int]:
    """Place visible `Reference`/`Value` labels across the entire board clear of all pads, board edges, and neighbor labels."""
    tree = pcb_inspector._parse_sexpr(text)
    net_map = pcb_inspector._extract_net_map(tree)
    fps_parsed, all_pads = pcb_inspector._parse_footprints_and_pads(tree, net_map)
    all_vias = pcb_inspector._extract_vias(tree, net_map)
    board_bbox = pcb_inspector._extract_board_bbox(tree)
    fp_bbox_by_ref = {str(fp["reference"]): fp["bbox"] for fp in fps_parsed}

    obstacle_boxes: dict[str, list[tuple[float, float, float, float]]] = {"F.SilkS": [], "B.SilkS": []}
    for pad in all_pads:
        px, py = float(pad["x"]), float(pad["y"])
        hsx = float(pad.get("size_x", 1.0)) * 0.5 + 0.35
        hsy = float(pad.get("size_y", 1.0)) * 0.5 + 0.35
        plyrs = pad.get("layers", [])
        if any(l in plyrs for l in ("*.Cu", "F.Cu")):
            obstacle_boxes["F.SilkS"].append((px - hsx, py - hsy, px + hsx, py + hsy))
        if any(l in plyrs for l in ("*.Cu", "B.Cu")):
            obstacle_boxes["B.SilkS"].append((px - hsx, py - hsy, px + hsx, py + hsy))
    for via in all_vias:
        vx, vy = float(via["x"]), float(via["y"])
        vr = float(via.get("size", 0.6)) * 0.5 + 0.35
        obstacle_boxes["F.SilkS"].append((vx - vr, vy - vr, vx + vr, vy + vr))
        obstacle_boxes["B.SilkS"].append((vx - vr, vy - vr, vx + vr, vy + vr))

    def _box_hits(silk_lyr: str, bx0: float, by0: float, bx1: float, by1: float) -> bool:
        """Check whether global box `(bx0, by0, bx1, by1)` collides with pads, prior labels, or board edges."""
        if board_bbox is not None:
            if (
                bx0 < float(board_bbox["min_x"]) + 0.3
                or by0 < float(board_bbox["min_y"]) + 0.3
                or bx1 > float(board_bbox["max_x"]) - 0.3
                or by1 > float(board_bbox["max_y"]) - 0.3
            ):
                return True
        for ox0, oy0, ox1, oy1 in obstacle_boxes.get(silk_lyr, ()):
            if bx0 <= ox1 and bx1 >= ox0 and by0 <= oy1 and by1 >= oy0:
                return True
        return False

    fp_spans = _extract_top_level_blocks(text, {"footprint"})
    kept: list[str] = []
    last_pos = 0
    adjusted_total = 0

    for start_idx, end_idx, _tag, blk in fp_spans:
        m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        ref = m_ref.group(1) if m_ref else ""
        hdr_end = re.search(r"\((?:property|fp_text|fp_line|fp_rect|fp_circle|pad|model)\b", blk)
        hdr = blk[: hdr_end.start()] if hdr_end else blk
        m_at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", hdr)
        m_lyr = re.search(r'\(layer\s+"([^"]+)"\)', hdr)
        fx = float(m_at.group(1)) if m_at else 0.0
        fy = float(m_at.group(2)) if m_at else 0.0
        frot = float(m_at.group(3)) if (m_at and m_at.group(3)) else 0.0
        is_back = bool(m_lyr and m_lyr.group(1) == "B.Cu")
        silk_lyr = "B.SilkS" if is_back else "F.SilkS"

        fp_bb = fp_bbox_by_ref.get(ref, {"min_x": fx - 1.5, "min_y": fy - 1.5, "max_x": fx + 1.5, "max_y": fy + 1.5})
        cx_g = (float(fp_bb["min_x"]) + float(fp_bb["max_x"])) * 0.5
        cy_g = (float(fp_bb["min_y"]) + float(fp_bb["max_y"])) * 0.5

        ang_inv = math.radians(frot)
        cos_i, sin_i = math.cos(ang_inv), math.sin(ang_inv)

        def _global_to_local(gx: float, gy: float) -> tuple[float, float]:
            """Convert global `(gx, gy)` back into footprint-local `(lx, ly)` coordinates."""
            dx, dy = gx - fx, gy - fy
            return round(dx * cos_i - dy * sin_i, 3), round(dx * sin_i + dy * cos_i, 3)

        new_blk = blk
        prop_spans = _extract_top_level_blocks(new_blk, {"property"})
        for p_start, p_end, _ptag, pblk in reversed(prop_spans):
            pm = re.match(r'\(property\s+"(Reference|Value)"\s+"([^"]*)"', pblk)
            if not pm:
                continue
            pname, pval = pm.group(1), pm.group(2)
            upd_p = pblk
            if pname == "Value" and hide_value and "(hide yes)" not in upd_p:
                ci = upd_p.rfind(")")
                upd_p = upd_p[:ci] + " (hide yes)" + upd_p[ci:]
                adjusted_total += 1

            upd_p = re.sub(
                r"\(size\s+([-\d.]+)\s+([-\d.]+)\)",
                lambda m: f"(size {max(1.0, float(m.group(1))):g} {max(1.0, float(m.group(2))):g})",
                upd_p,
                count=1,
            )
            upd_p = re.sub(
                r"\(thickness\s+([-\d.]+)\)",
                lambda m: f"(thickness {max(0.15, float(m.group(1))):g})",
                upd_p,
                count=1,
            )

            if "(hide yes)" not in upd_p and pval:
                half_w = max(0.7, len(pval) * 0.45)
                half_h = 0.65
                m_pat = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", upd_p)
                cur_lx = float(m_pat.group(1)) if m_pat else 0.0
                cur_ly = float(m_pat.group(2)) if m_pat else 0.0
                cur_gx, cur_gy = pcb_inspector._local_to_global(cur_lx, cur_ly, fx, fy, frot)

                if _box_hits(silk_lyr, cur_gx - half_w, cur_gy - half_h, cur_gx + half_w, cur_gy + half_h):
                    cands_g: list[tuple[float, float]] = []
                    for dist in (0.9, 1.6, 2.4, 3.3):
                        top_y = float(fp_bb["min_y"]) - half_h - dist
                        bot_y = float(fp_bb["max_y"]) + half_h + dist
                        lft_x = float(fp_bb["min_x"]) - half_w - dist
                        rgt_x = float(fp_bb["max_x"]) + half_w + dist
                        if pname == "Reference":
                            cands_g.extend([(cx_g, top_y), (cx_g, bot_y), (lft_x, cy_g), (rgt_x, cy_g)])
                        else:
                            cands_g.extend([(cx_g, bot_y), (cx_g, top_y), (rgt_x, cy_g), (lft_x, cy_g)])
                    chosen_g = next(
                        (
                            (gx, gy)
                            for gx, gy in cands_g
                            if not _box_hits(silk_lyr, gx - half_w, gy - half_h, gx + half_w, gy + half_h)
                        ),
                        cands_g[0],
                    )
                    nlx, nly = _global_to_local(chosen_g[0], chosen_g[1])
                    rot_str = f" {frot:g}" if frot else ""
                    upd_p = re.sub(r"\(at\s+[^\)]+\)", f"(at {nlx:g} {nly:g}{rot_str})", upd_p, count=1)
                    cur_gx, cur_gy = chosen_g
                    adjusted_total += 1

                obstacle_boxes[silk_lyr].append(
                    (cur_gx - half_w - 0.2, cur_gy - half_h - 0.2, cur_gx + half_w + 0.2, cur_gy + half_h + 0.2)
                )

            if upd_p != pblk:
                new_blk = new_blk[:p_start] + upd_p + new_blk[p_end:]

        kept.append(text[last_pos:start_idx])
        kept.append(new_blk)
        last_pos = end_idx

    kept.append(text[last_pos:])
    return "".join(kept), adjusted_total


def _format_graphic_item(spec: dict[str, Any]) -> str:
    """Format a `(gr_text ...)`, `(gr_rect ...)`, or `(gr_line ...)` silkscreen/fab graphic S-expression."""
    kind = str(spec.get("type", "text")).strip().lower()
    layer = str(spec.get("layer", "F.SilkS"))
    uid = str(uuid.uuid4())
    if kind in ("text", "gr_text"):
        txt = str(spec.get("text", "")).replace('"', '\\"')
        x = float(spec.get("x", 0.0))
        y = float(spec.get("y", 0.0))
        rot = float(spec.get("rotation", 0.0))
        size = float(spec.get("size", 1.0))
        thick = float(spec.get("thickness", 0.15))
        rot_str = f" {rot:g}" if rot else ""
        is_back = layer in ("B.SilkS", "B.Silkscreen", "B.Fab")
        mirror = bool(spec.get("mirror", is_back))
        just_str = " (justify mirror)" if mirror else ""
        return (
            f'\t(gr_text "{txt}"\n'
            f"\t\t(at {x:g} {y:g}{rot_str})\n"
            f'\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{uid}")\n'
            f"\t\t(effects (font (size {size:g} {size:g}) (thickness {thick:g})){just_str})\n"
            f"\t)"
        )
    if kind in ("rect", "gr_rect"):
        x1 = float(spec.get("x1", spec.get("x", 0.0)))
        y1 = float(spec.get("y1", spec.get("y", 0.0)))
        x2 = float(spec.get("x2", x1 + float(spec.get("width", 10.0))))
        y2 = float(spec.get("y2", y1 + float(spec.get("height", 10.0))))
        width = float(spec.get("width_mm", spec.get("stroke_mm", 0.15)))
        return (
            f"\t(gr_rect\n"
            f"\t\t(start {x1:g} {y1:g})\n"
            f"\t\t(end {x2:g} {y2:g})\n"
            f"\t\t(stroke (width {width:g}) (type default))\n"
            f"\t\t(fill none)\n"
            f'\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{uid}")\n'
            f"\t)"
        )
    if kind in ("line", "gr_line"):
        x1 = float(spec.get("x1", 0.0))
        y1 = float(spec.get("y1", 0.0))
        x2 = float(spec.get("x2", 0.0))
        y2 = float(spec.get("y2", 0.0))
        width = float(spec.get("width_mm", spec.get("stroke_mm", 0.15)))
        return (
            f"\t(gr_line\n"
            f"\t\t(start {x1:g} {y1:g})\n"
            f"\t\t(end {x2:g} {y2:g})\n"
            f"\t\t(stroke (width {width:g}) (type default))\n"
            f'\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{uid}")\n'
            f"\t)"
        )
    raise ValueError(f"Unsupported graphic type: {kind!r}. Use 'text', 'rect', or 'line'.")


def edit_pcb_layout(
    pcb_path: str,
    board_outline: dict[str, Any] | None = None,
    footprint_placements: dict[str, dict[str, Any]] | None = None,
    zones: list[dict[str, Any]] | None = None,
    output_path: str | None = None,
    replace_footprints: dict[str, str | dict[str, Any]] | None = None,
    auto_fit_outline: dict[str, Any] | float | None = None,
    clean_silkscreen: bool | dict[str, Any] = False,
    graphics: list[dict[str, Any]] | None = None,
    remove_footprints: list[str] | None = None,
    clear_graphics_layers: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Safely update Edge.Cuts, footprint placements/replacements/removals, silkscreen/graphics, and copper zones."""
    source, dest, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_layout")
    text = source.read_text(encoding="utf-8")
    name_to_id, id_to_name, uses_int_ids = _parse_net_map(text)

    placements = footprint_placements or {}
    replacements = replace_footprints or {}
    removals = {str(r).strip() for r in (remove_footprints or []) if str(r).strip()}
    clear_gfx_layers = {str(lyr).strip() for lyr in (clear_graphics_layers or []) if str(lyr).strip()}
    fit_cfg: dict[str, Any] | None = None
    if auto_fit_outline is not None:
        fit_cfg = (
            {"margin_mm": float(auto_fit_outline)}
            if isinstance(auto_fit_outline, (int, float))
            else dict(auto_fit_outline)
        )
    silk_cfg = clean_silkscreen if isinstance(clean_silkscreen, dict) else {}
    do_clean_silk = bool(clean_silkscreen)

    clear_edges = bool(
        (board_outline and board_outline.get("clear_existing", True))
        or (fit_cfg and fit_cfg.get("clear_existing", True))
    )
    replace_zone_keys: set[tuple[str, str]] = set()
    if zones:
        for zspec in zones:
            if zspec.get("replace_existing", True):
                znet = str(zspec.get("net", "GND"))
                if znet in name_to_id:
                    zid = _resolve_net_id(znet, name_to_id, id_to_name)
                    zlayer = str(zspec.get("layer", "B.Cu"))
                    replace_zone_keys.add((id_to_name[zid], zlayer))
                elif not uses_int_ids:
                    zlayer = str(zspec.get("layer", "B.Cu"))
                    replace_zone_keys.add((znet, zlayer))

    tags_to_scan = {"footprint", "gr_text", "gr_rect", "gr_line", "gr_arc", "gr_circle", "gr_poly", "zone"}
    blocks = _extract_top_level_blocks(text, tags_to_scan)

    kept_parts: list[str] = []
    last_pos = 0
    moved_refs: list[str] = []
    replaced_refs: list[str] = []
    removed_refs: list[str] = []
    cleaned_silk_count = 0
    removed_edge_items = 0
    removed_gfx_items = 0
    removed_zones = 0

    for start_idx, end_idx, tag, blk in blocks:
        if tag == "footprint" and (placements or replacements or removals):
            m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk) or re.search(
                r'\(fp_text\s+reference\s+"([^"]+)"', blk
            )
            ref = m_ref.group(1) if m_ref else None
            if ref and ref in removals:
                kept_parts.append(text[last_pos:start_idx].rstrip("\t"))
                if kept_parts[-1].endswith("\n"):
                    kept_parts[-1] = kept_parts[-1][:-1]
                last_pos = end_idx
                removed_refs.append(ref)
                continue
            if ref and (ref in replacements or ref in placements):
                new_blk = blk
                if ref in replacements:
                    new_blk = _replace_footprint_preserving_nets(new_blk, replacements[ref])
                    replaced_refs.append(ref)
                if ref in placements:
                    new_blk = _update_footprint_block(new_blk, placements[ref])
                    moved_refs.append(ref)
                kept_parts.append(text[last_pos:start_idx])
                kept_parts.append(new_blk)
                last_pos = end_idx
                continue
        elif tag in {"gr_text", "gr_rect", "gr_line", "gr_arc", "gr_circle", "gr_poly"}:
            m_lyr = re.search(r'\(layer\s+"([^"]+)"\)', blk)
            lyr_name = m_lyr.group(1) if m_lyr else ""
            if (clear_edges and lyr_name == "Edge.Cuts") or (lyr_name in clear_gfx_layers):
                kept_parts.append(text[last_pos:start_idx].rstrip("\t"))
                if kept_parts[-1].endswith("\n"):
                    kept_parts[-1] = kept_parts[-1][:-1]
                last_pos = end_idx
                if lyr_name == "Edge.Cuts":
                    removed_edge_items += 1
                else:
                    removed_gfx_items += 1
                continue
        elif tag == "zone" and replace_zone_keys:
            m_zn_str = re.search(r'\(net_name\s+"([^"]+)"\)|\(net\s+"([^"]+)"\)', blk)
            m_zn_int = re.search(r"\(net\s+(\d+)\)", blk)
            z_net_name = (
                (m_zn_str.group(1) or m_zn_str.group(2))
                if m_zn_str
                else (id_to_name.get(int(m_zn_int.group(1)), "") if m_zn_int else "")
            )
            m_zl = re.search(r'\(layer\s+"([^"]+)"\)', blk)
            if z_net_name and m_zl and (z_net_name, m_zl.group(1)) in replace_zone_keys:
                kept_parts.append(text[last_pos:start_idx].rstrip("\t"))
                if kept_parts[-1].endswith("\n"):
                    kept_parts[-1] = kept_parts[-1][:-1]
                last_pos = end_idx
                removed_zones += 1
                continue

    kept_parts.append(text[last_pos:])
    updated_text = "".join(kept_parts)

    effective_outline = dict(board_outline) if board_outline else None
    if fit_cfg is not None:
        margin = float(fit_cfg.get("margin_mm", 3.0))
        tree = pcb_inspector._parse_sexpr(updated_text)
        net_map_tmp = pcb_inspector._extract_net_map(tree)
        fps, _ = pcb_inspector._parse_footprints_and_pads(tree, net_map_tmp)
        if fps:
            bx0 = min(fp["bbox"]["min_x"] for fp in fps) - margin
            by0 = min(fp["bbox"]["min_y"] for fp in fps) - margin
            bx1 = max(fp["bbox"]["max_x"] for fp in fps) + margin
            by1 = max(fp["bbox"]["max_y"] for fp in fps) + margin
            effective_outline = {
                "x": round(bx0, 3),
                "y": round(by0, 3),
                "width": round(bx1 - bx0, 3),
                "height": round(by1 - by0, 3),
                "corner_radius_mm": float(fit_cfg.get("corner_radius_mm", 0.0)),
                "clear_existing": bool(fit_cfg.get("clear_existing", True)),
            }

    appended_blocks: list[str] = []
    added_edge_items = 0
    if effective_outline:
        edge_blocks = _format_edge_cuts(effective_outline)
        mb_edges, mb_fps = _build_mouse_bites_blocks(effective_outline, sw=float(effective_outline.get("stroke_width", 0.1)))
        edge_blocks.extend(mb_edges)
        added_edge_items = len(edge_blocks)
        appended_blocks.extend(edge_blocks)
        if mb_fps:
            # Remove stale MB_TABS footprint before inserting updated mouse-bites
            mb_ref = str((effective_outline.get("mouse_bites") or {}).get("ref", "MB_TABS")).strip() or "MB_TABS"
            stale_fps = _extract_top_level_blocks(updated_text, {"footprint"})
            for s_i, e_i, _tag, blk in reversed(stale_fps):
                if re.search(rf'\(property\s+"Reference"\s+"{re.escape(mb_ref)}"', blk):
                    updated_text = updated_text[:s_i] + updated_text[e_i:]
            appended_blocks.extend(mb_fps)

    added_zones = 0
    if zones:
        fallback_bbox = None
        if effective_outline:
            fallback_bbox = {
                "min_x": float(effective_outline["x"]),
                "min_y": float(effective_outline["y"]),
                "max_x": float(effective_outline["x"]) + float(effective_outline["width"]),
                "max_y": float(effective_outline["y"]) + float(effective_outline["height"]),
            }
        else:
            fallback_bbox = pcb_inspector._extract_board_bbox(pcb_inspector._parse_sexpr(updated_text))
        for zspec in zones:
            znet = str(zspec.get("net", "GND"))
            if znet not in name_to_id and not uses_int_ids:
                new_id = max(id_to_name, default=0) + 1
                name_to_id[znet] = new_id
                id_to_name[new_id] = znet
            zid = _resolve_net_id(znet, name_to_id, id_to_name)
            zname = id_to_name[zid]
            appended_blocks.append(_format_zone(zspec, zid, zname, fallback_bbox=fallback_bbox))
            added_zones += 1

    added_graphics = 0
    if graphics:
        for gspec in graphics:
            appended_blocks.append(_format_graphic_item(gspec))
            added_graphics += 1

    final_text = _insert_before_board_end(updated_text, appended_blocks)
    if do_clean_silk:
        final_text, cleaned_silk_count = _clean_board_silkscreen_globally(
            final_text, hide_value=bool(silk_cfg.get("hide_value", False))
        )
    write_meta = _safe_write_pcb(text, dest, final_text, dry_run=dry_run)

    return {
        "status": "dry_run" if dry_run else ("ok" if dest == source else "ok_staged"),
        "source_pcb": str(source),
        "saved_path": str(dest),
        "modified_in_place": (not dry_run) and (dest == source),
        "backup_path": write_meta.get("backup_path"),
        **({"diff_summary": write_meta["diff_summary"]} if dry_run else {}),
        "moved_footprints": sorted(moved_refs),
        "replaced_footprints": sorted(replaced_refs),
        "removed_footprints": sorted(removed_refs),
        "cleaned_silkscreen_items": cleaned_silk_count,
        "fitted_outline": effective_outline,
        "missing_footprints": sorted(set(placements) - set(moved_refs)),
        "removed_edge_items": removed_edge_items,
        "removed_graphics_items": removed_gfx_items,
        "added_edge_items": added_edge_items,
        "removed_zones": removed_zones,
        "added_zones": added_zones,
        "added_graphics": added_graphics,
        "lock_files": lock_info.get("lock_files", []),
    }


def add_footprints_to_pcb(
    pcb_path: str,
    footprints: list[dict[str, Any]],
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Insert library `.kicad_mod` footprints into a board at explicit coordinates (`anchor='origin'|'center'`, preserving `<Lib>:` prefix)."""
    source, dest, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_footprints")
    text = source.read_text(encoding="utf-8")
    existing_refs = set(re.findall(r'\(property\s+"Reference"\s+"([^"]+)"', text))
    blocks: list[str] = []
    added: list[str] = []
    errors: list[str] = []
    for item in footprints:
        fp_path = Path(str(item.get("fp_path", ""))).expanduser().resolve()
        ref = str(item.get("reference", "")).strip()
        has_x = "x" in item or "x_mm" in item
        has_y = "y" in item or "y_mm" in item
        if not fp_path.is_file() or not ref or not has_x or not has_y:
            errors.append(f"Invalid footprint item: {item}")
            continue
        if ref in existing_refs or ref in added:
            errors.append(f"Duplicate reference: {ref}")
            continue
        raw = fp_path.read_text(encoding="utf-8")
        fp_blocks = _extract_top_level_blocks(f"(library\n{raw}\n)\n", {"footprint"})
        if not fp_blocks:
            errors.append(f"No footprint block found: {fp_path}")
            continue
        block = _ensure_footprint_lib_prefix(
            fp_blocks[0][3],
            fp_path,
            explicit_lib=str(item.get("library", "")),
        )
        raw_lyr = str(item.get("layer", item.get("side", ""))).strip().lower()
        want_bottom = bool(item.get("flip")) or raw_lyr in ("b", "back", "bottom", "b.cu")
        if want_bottom:
            block = _flip_footprint_block(block, "B.Cu")

        rotation = float(item.get("rotation", item.get("rotation_deg", 0.0)))
        raw_x = float(item.get("x", item.get("x_mm", 0.0)))
        raw_y = float(item.get("y", item.get("y_mm", 0.0)))
        fx, fy = _compute_origin_for_anchor(
            block,
            raw_x,
            raw_y,
            rotation,
            anchor=str(item.get("anchor", "origin")),
        )
        at = f"\n\t(at {fx:g} {fy:g}" + (f" {rotation:g})" if rotation else ")")
        block = re.sub(r'(\n\s*\(layer\s+"[^"]+"\))', rf"\1{at}", block, count=1)
        block = re.sub(r'(\(property\s+"Reference"\s+")([^"]+)(")', rf'\g<1>{ref}\g<3>', block, count=1)
        if item.get("value") is not None:
            block = re.sub(r'(\(property\s+"Value"\s+")([^"]+)(")', rf'\g<1>{str(item["value"])}\g<3>', block, count=1)
        if item.get("board_only") or item.get("exclude_from_bom") or item.get("exclude_from_pos_files"):
            attr_tokens: list[str] = []
            if item.get("board_only"):
                attr_tokens.extend(["board_only", "exclude_from_pos_files", "exclude_from_bom"])
            else:
                if item.get("exclude_from_pos_files"):
                    attr_tokens.append("exclude_from_pos_files")
                if item.get("exclude_from_bom"):
                    attr_tokens.append("exclude_from_bom")
            attr_str = "(attr " + " ".join(dict.fromkeys(attr_tokens)) + ")"
            if re.search(r"\(attr\s+[^\)]+\)", block):
                block = re.sub(r"\(attr\s+[^\)]+\)", attr_str, block, count=1)
            else:
                ins_attr = block.find("\n\t(pad ")
                if ins_attr == -1:
                    ins_attr = block.rfind(")")
                block = block[:ins_attr] + f"\n\t{attr_str}" + block[ins_attr:]
        block = re.sub(r'\(uuid\s+"[^"]+"\)', lambda _: f'(uuid "{uuid.uuid4()}")', block)
        blocks.append(block)
        added.append(ref)
    if errors:
        return {"status": "error", "errors": errors, "added_footprints": added}
    final_text = _insert_before_board_end(text, blocks)
    write_meta = _safe_write_pcb(text, dest, final_text, dry_run=dry_run)
    return {
        "status": "dry_run" if dry_run else ("ok" if dest == source else "ok_staged"),
        "source_pcb": str(source),
        "saved_path": str(dest),
        "modified_in_place": (not dry_run) and dest == source,
        "backup_path": write_meta.get("backup_path"),
        **({"diff_summary": write_meta["diff_summary"]} if dry_run else {}),
        "added_footprints": added,
        "lock_files": lock_info.get("lock_files", []),
    }


def _item_matches_removal(
    block: str,
    clear_net_ids: set[int],
    clear_net_names: set[str],
    clear_bbox: dict[str, Any] | None,
) -> bool:
    """Check whether a `(segment ...)` or `(via ...)` block matches the removal criteria.

    Args:
        block: Top-level `(segment ...)` or `(via ...)` S-expression string.
        clear_net_ids: Set of integer net IDs scheduled for removal.
        clear_net_names: Set of string net names scheduled for removal.
        clear_bbox: Optional bounding box filter `{"min_x", "min_y", "max_x", "max_y", "layers", "nets"}`.

    Returns:
        True if the block should be removed, False otherwise.
    """
    m_net_int = re.search(r"\(net\s+(\d+)\)", block)
    if m_net_int and int(m_net_int.group(1)) in clear_net_ids:
        return True
    m_net_str = re.search(r'\(net\s+"([^"]+)"\)', block)
    if m_net_str and m_net_str.group(1) in clear_net_names:
        return True
    if not clear_bbox:
        return False

    bbox_layers = set(clear_bbox.get("layers", []))
    if bbox_layers:
        m_lyr = re.search(r'\(layer\s+"([^"]+)"\)', block)
        if m_lyr and m_lyr.group(1) not in bbox_layers:
            return False

    min_x = float(clear_bbox.get("min_x", -1e9))
    min_y = float(clear_bbox.get("min_y", -1e9))
    max_x = float(clear_bbox.get("max_x", 1e9))
    max_y = float(clear_bbox.get("max_y", 1e9))

    if block.startswith("(segment"):
        m_s = re.search(r"\(start\s+([-\d.]+)\s+([-\d.]+)\)", block)
        m_e = re.search(r"\(end\s+([-\d.]+)\s+([-\d.]+)\)", block)
        if m_s and m_e:
            sx, sy = float(m_s.group(1)), float(m_s.group(2))
            ex, ey = float(m_e.group(1)), float(m_e.group(2))
            if (min_x <= sx <= max_x and min_y <= sy <= max_y) or (
                min_x <= ex <= max_x and min_y <= ey <= max_y
            ):
                return True
    elif block.startswith("(via"):
        m_at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\)", block)
        if m_at:
            vx, vy = float(m_at.group(1)), float(m_at.group(2))
            if min_x <= vx <= max_x and min_y <= vy <= max_y:
                return True
    return False


def edit_pcb_traces(
    pcb_path: str,
    add_segments: list[dict[str, Any]] | None = None,
    add_vias: list[dict[str, Any]] | None = None,
    clear_nets: list[str | int] | None = None,
    clear_bbox: dict[str, Any] | None = None,
    output_path: str | None = None,
    buses: list[dict[str, Any]] | None = None,
    clear_all: bool = False,
    dry_run: bool = False,
    add_arcs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Safely add or remove copper `(segment ...)`, `(arc ...)`, `(via ...)`, and multi-pad `buses` with validated net IDs."""
    source, dest, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_traces")
    text = source.read_text(encoding="utf-8")
    name_to_id, id_to_name, uses_int_ids = _parse_net_map(text)

    clear_net_ids: set[int] = set()
    clear_net_names: set[str] = set()
    for nspec in clear_nets or []:
        nid = _resolve_net_id(nspec, name_to_id, id_to_name)
        clear_net_ids.add(nid)
        clear_net_names.add(id_to_name[nid])

    removed_segments = 0
    removed_vias = 0
    if clear_all or clear_net_ids or clear_bbox:
        blocks = _extract_top_level_blocks(text, {"segment", "via"})
        kept_parts: list[str] = []
        last_pos = 0
        for start_idx, end_idx, tag, blk in blocks:
            if clear_all or _item_matches_removal(blk, clear_net_ids, clear_net_names, clear_bbox):
                kept_parts.append(text[last_pos:start_idx].rstrip("\t"))
                if kept_parts[-1].endswith("\n"):
                    kept_parts[-1] = kept_parts[-1][:-1]
                last_pos = end_idx
                if tag == "segment":
                    removed_segments += 1
                else:
                    removed_vias += 1
        kept_parts.append(text[last_pos:])
        text = "".join(kept_parts)

    expanded_segments = list(add_segments or [])
    if buses:
        tree_tmp = pcb_inspector._parse_sexpr(text)
        net_map_tmp = pcb_inspector._extract_net_map(tree_tmp)
        _, all_pads_tmp = pcb_inspector._parse_footprints_and_pads(tree_tmp, net_map_tmp)
        pad_lookup = {(p["reference"], str(p["pad_number"])): p for p in all_pads_tmp}
        for bus in buses:
            bnet = str(bus["net"])
            blayer = str(bus.get("layer", "F.Cu"))
            bwidth = float(bus.get("width", 0.3))
            baxis = str(bus.get("axis", "auto")).lower()
            pts: list[tuple[float, float]] = []
            for pin in bus.get("pins", []):
                p = pad_lookup.get((str(pin["reference"]), str(pin.get("pad", pin.get("pad_number", "1")))))
                if p:
                    pts.append((float(p["x"]), float(p["y"])))
            if len(pts) < 2:
                continue
            span_x = max(x for x, _ in pts) - min(x for x, _ in pts)
            span_y = max(y for _, y in pts) - min(y for _, y in pts)
            use_x = (baxis == "x") or (baxis == "auto" and span_x >= span_y)
            pts.sort(key=(lambda pt: (pt[0], pt[1])) if use_x else (lambda pt: (pt[1], pt[0])))
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                if abs(x1 - x2) > 1e-4 and abs(y1 - y2) > 1e-4:
                    mid = [x2, y1] if use_x else [x1, y2]
                    expanded_segments.append({"start": [x1, y1], "end": mid, "width": bwidth, "layer": blayer, "net": bnet})
                    expanded_segments.append({"start": mid, "end": [x2, y2], "width": bwidth, "layer": blayer, "net": bnet})
                else:
                    expanded_segments.append({"start": [x1, y1], "end": [x2, y2], "width": bwidth, "layer": blayer, "net": bnet})

    new_blocks: list[str] = []
    allow_inline_new = not uses_int_ids
    added_seg_count = 0
    for seg in expanded_segments:
        sx, sy = float(seg["start"][0]), float(seg["start"][1])
        ex, ey = float(seg["end"][0]), float(seg["end"][1])
        if math.hypot(ex - sx, ey - sy) < 1e-4:
            continue
        width = float(seg.get("width", 0.3))
        layer = str(seg.get("layer", "F.Cu"))
        nid = _resolve_net_id(seg["net"], name_to_id, id_to_name, allow_inline_register=allow_inline_new)
        ntok = _format_net_token(nid, id_to_name, uses_int_ids)
        new_blocks.append(_format_segment(sx, sy, ex, ey, width, layer, ntok))
        added_seg_count += 1

    added_arc_count = 0
    for arc in add_arcs or []:
        sx, sy = float(arc["start"][0]), float(arc["start"][1])
        mx, my = float(arc["mid"][0]), float(arc["mid"][1])
        ex, ey = float(arc["end"][0]), float(arc["end"][1])
        width = float(arc.get("width", 0.3))
        layer = str(arc.get("layer", "F.Cu"))
        nid = _resolve_net_id(arc["net"], name_to_id, id_to_name, allow_inline_register=allow_inline_new)
        ntok = _format_net_token(nid, id_to_name, uses_int_ids)
        new_blocks.append(_format_arc(sx, sy, mx, my, ex, ey, width, layer, ntok))
        added_arc_count += 1

    added_via_count = 0
    for via in add_vias or []:
        vx, vy = float(via["at"][0]), float(via["at"][1])
        size = float(via.get("size", 0.6))
        drill = float(via.get("drill", 0.3))
        layers = [str(x) for x in via.get("layers", ["F.Cu", "B.Cu"])]
        nid = _resolve_net_id(via["net"], name_to_id, id_to_name, allow_inline_register=allow_inline_new)
        ntok = _format_net_token(nid, id_to_name, uses_int_ids)
        new_blocks.append(_format_via(vx, vy, size, drill, layers, ntok))
        added_via_count += 1

    final_text = _insert_before_board_end(text, new_blocks)
    write_meta = _safe_write_pcb(text, dest, final_text, dry_run=dry_run)

    return {
        "status": "dry_run" if dry_run else ("ok" if dest == source else "ok_staged"),
        "source_pcb": str(source),
        "saved_path": str(dest),
        "modified_in_place": (not dry_run) and (dest == source),
        "backup_path": write_meta.get("backup_path"),
        **({"diff_summary": write_meta["diff_summary"]} if dry_run else {}),
        "removed_segments": removed_segments,
        "removed_vias": removed_vias,
        "added_segments": added_seg_count,
        "added_arcs": added_arc_count,
        "added_vias": added_via_count,
        "lock_files": lock_info.get("lock_files", []),
    }


def _point_to_seg_dist(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    """Compute Euclidean distance from point `(px, py)` to line segment `(ax, ay)-(bx, by)`.

    Args:
        px: Point X coordinate.
        py: Point Y coordinate.
        ax: Segment start X coordinate.
        ay: Segment start Y coordinate.
        bx: Segment end X coordinate.
        by: Segment end Y coordinate.

    Returns:
        Shortest Euclidean distance in mm.
    """
    dx = bx - ax
    dy = by - ay
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _simplify_grid_path(
    path: list[tuple[int, int, int]],
    gx_to_x: Any,
    gy_to_y: Any,
    net_name: str,
    width: float,
    via_size: float,
    via_drill: float,
    layers: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert a 3D grid path `[(layer_idx, gx, gy), ...]` into simplified segment and via dicts."""
    layers = list(layers) if layers else ["F.Cu", "B.Cu"]
    segments: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    if len(path) < 2:
        return segments, vias

    run_start = path[0]
    prev = path[0]
    prev_dir: tuple[int, int] | None = None

    for curr in path[1:]:
        if curr[0] != prev[0]:
            if (prev[1], prev[2]) != (run_start[1], run_start[2]):
                segments.append(
                    {
                        "start": [gx_to_x(run_start[1]), gy_to_y(run_start[2])],
                        "end": [gx_to_x(prev[1]), gy_to_y(prev[2])],
                        "width": width,
                        "layer": layers[run_start[0]],
                        "net": net_name,
                    }
                )
            vias.append(
                {
                    "at": [gx_to_x(curr[1]), gy_to_y(curr[2])],
                    "size": via_size,
                    "drill": via_drill,
                    "layers": ["F.Cu", "B.Cu"],
                    "net": net_name,
                }
            )
            run_start = curr
            prev = curr
            prev_dir = None
            continue

        step_dir = (curr[1] - prev[1], curr[2] - prev[2])
        if prev_dir is not None and step_dir != prev_dir:
            segments.append(
                {
                    "start": [gx_to_x(run_start[1]), gy_to_y(run_start[2])],
                    "end": [gx_to_x(prev[1]), gy_to_y(prev[2])],
                    "width": width,
                    "layer": layers[run_start[0]],
                    "net": net_name,
                }
            )
            run_start = prev
        prev_dir = step_dir
        prev = curr

    if (prev[1], prev[2]) != (run_start[1], run_start[2]):
        segments.append(
            {
                "start": [gx_to_x(run_start[1]), gy_to_y(run_start[2])],
                "end": [gx_to_x(prev[1]), gy_to_y(prev[2])],
                "width": width,
                "layer": layers[run_start[0]],
                "net": net_name,
            }
        )
    return segments, vias


def _discover_java_bin() -> Path | None:
    """Locate `java` on PATH, JAVA_HOME, or standard Windows/macOS/Linux JDK/JRE folders."""
    on_path = shutil.which("java")
    if on_path:
        return Path(on_path)
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        for exe in ("java.exe", "java"):
            cand = Path(java_home) / "bin" / exe
            if cand.is_file():
                return cand
    win_roots = [
        Path(r"C:\Java"),
        Path(r"C:\Program Files\Java"),
        Path(r"C:\Program Files\Eclipse Adoptium"),
        Path(r"C:\Program Files\Microsoft"),
        Path(r"C:\Program Files\Zulu"),
        Path(r"C:\Program Files\BellSoft"),
    ]
    for root in win_roots:
        if not root.is_dir():
            continue
        for sub in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
            cand = sub / "bin" / "java.exe"
            if cand.is_file():
                return cand
    for unix_cand in (Path("/usr/bin/java"), Path("/usr/local/bin/java")):
        if unix_cand.is_file():
            return unix_cand
    return None


def _discover_freerouting_env(
    freerouting_jar: str | None = None,
) -> tuple[Path | None, Path | None, str | None]:
    """Locate `java` and `freerouting.jar` for headless pure-Python Specctra routing (no `pcbnew` required)."""
    java_bin = _discover_java_bin()
    if not java_bin:
        return None, None, "java executable not found on PATH or standard JDK directories"

    jar_candidates: list[Path] = []
    if freerouting_jar:
        jar_candidates.append(Path(freerouting_jar).expanduser().resolve())
    env_jar = os.environ.get("FREEROUTING_JAR")
    if env_jar:
        jar_candidates.append(Path(env_jar).expanduser().resolve())
    jar_candidates.extend(
        [
            Path(__file__).resolve().parent / "tools" / "freerouting.jar",
            Path(__file__).resolve().parent / "freerouting.jar",
            Path.home() / "freerouting.jar",
            Path(r"C:\Program Files\Freerouting\freerouting.jar"),
            Path("/usr/local/share/freerouting/freerouting.jar"),
        ]
    )
    jar_path = next((p for p in jar_candidates if p.is_file()), None)
    if jar_path is None:
        return Path(java_bin), None, "freerouting.jar not found (set FREEROUTING_JAR or pass freerouting_jar)"

    return Path(java_bin), jar_path, None


def _seg_to_seg_dist(
    ax1: float,
    ay1: float,
    ax2: float,
    ay2: float,
    bx1: float,
    by1: float,
    bx2: float,
    by2: float,
) -> float:
    """Compute minimum Euclidean distance between two finite 2D line segments."""
    if pcb_inspector._airwires_properly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        _point_to_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        _point_to_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        _point_to_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        _point_to_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def _seg_to_rect_dist(
    sx1: float,
    sy1: float,
    sx2: float,
    sy2: float,
    rx0: float,
    ry0: float,
    rx1: float,
    ry1: float,
) -> float:
    """Compute minimum Euclidean distance from segment `(sx1,sy1)-(sx2,sy2)` to axis-aligned box `[rx0,ry0,rx1,ry1]`."""
    if rx0 <= sx1 <= rx1 and ry0 <= sy1 <= ry1:
        return 0.0
    if rx0 <= sx2 <= rx1 and ry0 <= sy2 <= ry1:
        return 0.0
    return min(
        _seg_to_seg_dist(sx1, sy1, sx2, sy2, rx0, ry0, rx1, ry0),
        _seg_to_seg_dist(sx1, sy1, sx2, sy2, rx1, ry0, rx1, ry1),
        _seg_to_seg_dist(sx1, sy1, sx2, sy2, rx1, ry1, rx0, ry1),
        _seg_to_seg_dist(sx1, sy1, sx2, sy2, rx0, ry1, rx0, ry0),
    )


def update_trace_widths(
    pcb_path: str,
    net_widths: dict[str, float] | None = None,
    min_width_mm: float = 0.2,
    adaptive_neckdown: bool = True,
    neckdown_radius_mm: float = 2.5,
    clearance_mm: float = 0.2,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Safely update `(segment ...)` widths by net, enforcing `min_width_mm`, pad neck-down, and neighbor pad/trace clearance."""
    source, dest, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_widths")
    text = source.read_text(encoding="utf-8")
    name_to_id, id_to_name, _uses_int = _parse_net_map(text)

    pads_by_net: dict[str, list[dict[str, Any]]] = {}
    all_pads_tmp: list[dict[str, Any]] = []
    all_segs_tmp: list[dict[str, Any]] = []
    all_vias_tmp: list[dict[str, Any]] = []
    net_clearances: dict[str, float] = {}
    if adaptive_neckdown and net_widths:
        tree_tmp = pcb_inspector._parse_sexpr(text)
        net_map_tmp = pcb_inspector._extract_net_map(tree_tmp)
        _, all_pads_tmp = pcb_inspector._parse_footprints_and_pads(tree_tmp, net_map_tmp)
        all_segs_tmp = pcb_inspector._extract_segments(tree_tmp, net_map_tmp)
        all_vias_tmp = pcb_inspector._extract_vias(tree_tmp, net_map_tmp)
        for p in all_pads_tmp:
            pnet = str(p.get("net", ""))
            if pnet:
                pads_by_net.setdefault(pnet, []).append(p)
        try:
            import electrical_editor

            resolved_cls = electrical_editor.resolve_netclasses_from_pro(str(source), list(name_to_id.keys()))
            net_clearances = {n: float(cfg.get("clearance", clearance_mm)) for n, cfg in resolved_cls.items()}
        except Exception:
            net_clearances = {}

    target_widths = {str(k): float(v) for k, v in (net_widths or {}).items()}
    blocks = _extract_top_level_blocks(text, {"segment"})
    kept_parts: list[str] = []
    last_pos = 0
    updated_count = 0
    clamped_min_count = 0

    for start_idx, end_idx, _tag, blk in blocks:
        m_w = re.search(r"\(width\s+([-\d.]+)\)", blk)
        if not m_w:
            continue
        cur_w = float(m_w.group(1))
        m_net_str = re.search(r'\(net\s+"([^"]+)"\)', blk)
        m_net_int = re.search(r"\(net\s+(\d+)\)", blk)
        seg_net = (
            m_net_str.group(1)
            if m_net_str
            else (id_to_name.get(int(m_net_int.group(1)), "") if m_net_int else "")
        )
        m_lyr = re.search(r'\(layer\s+"([^"]+)"\)', blk)
        seg_lyr = m_lyr.group(1) if m_lyr else "F.Cu"

        desired_w = cur_w
        if seg_net in target_widths:
            desired_w = target_widths[seg_net]
            if adaptive_neckdown:
                m_st = re.search(r"\(start\s+([-\d.]+)\s+([-\d.]+)\)", blk)
                m_en = re.search(r"\(end\s+([-\d.]+)\s+([-\d.]+)\)", blk)
                if m_st and m_en:
                    x1, y1 = float(m_st.group(1)), float(m_st.group(2))
                    x2, y2 = float(m_en.group(1)), float(m_en.group(2))
                    seg_len = math.hypot(x2 - x1, y2 - y1)
                    if seg_len <= neckdown_radius_mm and seg_net in pads_by_net:
                        for pad in pads_by_net[seg_net]:
                            px, py = float(pad["x"]), float(pad["y"])
                            if min(math.hypot(x1 - px, y1 - py), math.hypot(x2 - px, y2 - py)) <= 0.6:
                                pdim = min(
                                    float(pad.get("raw_size_x", pad.get("size_x", desired_w))),
                                    float(pad.get("raw_size_y", pad.get("size_y", desired_w))),
                                )
                                if pdim < desired_w:
                                    desired_w = min(desired_w, max(min_width_mm, pdim * 0.85))
                    if desired_w > cur_w + 1e-4:
                        req_clr = max(float(clearance_mm), net_clearances.get(seg_net, float(clearance_mm)))
                        s_min_x = min(x1, x2) - desired_w * 0.5 - req_clr - 1.5
                        s_max_x = max(x1, x2) + desired_w * 0.5 + req_clr + 1.5
                        s_min_y = min(y1, y2) - desired_w * 0.5 - req_clr - 1.5
                        s_max_y = max(y1, y2) + desired_w * 0.5 + req_clr + 1.5
                        for opad in all_pads_tmp:
                            op_net = str(opad.get("net", ""))
                            if op_net and op_net == seg_net:
                                continue
                            opx, opy = float(opad["x"]), float(opad["y"])
                            if not (s_min_x <= opx <= s_max_x and s_min_y <= opy <= s_max_y):
                                continue
                            op_lyrs = opad.get("layers", [])
                            if not ("*.Cu" in op_lyrs or seg_lyr in op_lyrs):
                                continue
                            hsx = float(opad.get("size_x", 1.0)) * 0.5
                            hsy = float(opad.get("size_y", 1.0)) * 0.5
                            d_rect = _seg_to_rect_dist(x1, y1, x2, y2, opx - hsx, opy - hsy, opx + hsx, opy + hsy)
                            pair_clr = max(req_clr, net_clearances.get(op_net, float(clearance_mm)))
                            safe_w = 2.0 * (d_rect - pair_clr - 0.01)
                            if safe_w < desired_w:
                                desired_w = max(cur_w, safe_w)
                        for oseg in all_segs_tmp:
                            os_net = str(oseg.get("net", ""))
                            if os_net == seg_net or str(oseg.get("layer", "")) != seg_lyr:
                                continue
                            ox1, oy1 = float(oseg["x1"]), float(oseg["y1"])
                            ox2, oy2 = float(oseg["x2"]), float(oseg["y2"])
                            if max(ox1, ox2) < s_min_x or min(ox1, ox2) > s_max_x or max(oy1, oy2) < s_min_y or min(oy1, oy2) > s_max_y:
                                continue
                            ow = float(oseg.get("width", 0.25))
                            if os_net in target_widths and target_widths[os_net] > ow:
                                ow = (ow + target_widths[os_net]) * 0.5
                            d_seg = _seg_to_seg_dist(x1, y1, x2, y2, ox1, oy1, ox2, oy2)
                            pair_clr = max(req_clr, net_clearances.get(os_net, float(clearance_mm)))
                            safe_w = 2.0 * (d_seg - ow * 0.5 - pair_clr - 0.01)
                            if safe_w < desired_w:
                                desired_w = max(cur_w, safe_w)
                        for ovia in all_vias_tmp:
                            ov_net = str(ovia.get("net", ""))
                            if ov_net == seg_net:
                                continue
                            ovx, ovy = float(ovia["x"]), float(ovia["y"])
                            if not (s_min_x <= ovx <= s_max_x and s_min_y <= ovy <= s_max_y):
                                continue
                            ovr = float(ovia.get("size", 0.6)) * 0.5
                            d_via = _point_to_seg_dist(ovx, ovy, x1, y1, x2, y2) - ovr
                            pair_clr = max(req_clr, net_clearances.get(ov_net, float(clearance_mm)))
                            safe_w = 2.0 * (d_via - pair_clr - 0.01)
                            if safe_w < desired_w:
                                desired_w = max(cur_w, safe_w)
        if min_width_mm > 0 and desired_w < min_width_mm:
            desired_w = min_width_mm
            clamped_min_count += 1

        desired_w = round(desired_w, 4)
        if abs(desired_w - cur_w) > 1e-4:
            new_blk = re.sub(r"\(width\s+[-\d.]+\)", f"(width {desired_w:g})", blk, count=1)
            kept_parts.append(text[last_pos:start_idx])
            kept_parts.append(new_blk)
            last_pos = end_idx
            updated_count += 1

    kept_parts.append(text[last_pos:])
    dest.write_text("".join(kept_parts), encoding="utf-8")
    return {
        "status": "ok" if dest == source else "ok_staged",
        "source_pcb": str(source),
        "saved_path": str(dest),
        "updated_segments": updated_count,
        "clamped_to_min_width": clamped_min_count,
        "min_width_mm": min_width_mm,
        "lock_files": lock_info.get("lock_files", []),
    }


def _run_freerouting(
    source_pcb: Path,
    dest_pcb: Path,
    java_bin: Path,
    jar_path: Path,
    timeout_s: int = 180,
    trace_width_mm: float = 0.25,
    clearance_mm: float = 0.2,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    net_widths: dict[str, float] | None = None,
    min_track_width_mm: float = 0.2,
    auto_neckdown: bool = True,
    route_layers: list[str] | None = None,
    exclude_nets: set[str] | list[str] | None = None,
    max_passes: int = 10,
) -> dict[str, Any]:
    """Export pure-Python Specctra `.dsn`, run single-threaded (`-mt 1`) Freerouting CLI, import `.ses`, and widen trunks."""
    import specctra_bridge

    with tempfile.TemporaryDirectory() as tmp_dir:
        tdir = Path(tmp_dir)
        dsn_path = tdir / f"{source_pcb.stem}.dsn"
        ses_path = tdir / f"{source_pcb.stem}.ses"

        dsn_meta = specctra_bridge.export_specctra_dsn(
            pcb_path=source_pcb,
            dsn_path=dsn_path,
            trace_width_mm=trace_width_mm,
            clearance_mm=clearance_mm,
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            net_widths=net_widths,
            min_width_mm=min_track_width_mm,
            route_layers=route_layers,
            exclude_nets=exclude_nets,
            protect_unassigned_pins=True,
        )

        mp_str = str(max(1, int(max_passes)))
        cmd_v1 = [
            str(java_bin), "-jar", str(jar_path),
            "-de", str(dsn_path), "-do", str(ses_path),
            "-mp", mp_str, "-mt", "1", "-da", "-dct", "0",
        ]
        res_fr = subprocess.run(
            cmd_v1,
            capture_output=True,
            text=True,
            timeout=max(30, int(timeout_s)),
        )
        if res_fr.returncode != 0 or not ses_path.is_file():
            # Fallback for Freerouting 2.x CLI where -da / -mt were replaced
            cmd_v2 = [
                str(java_bin), "-jar", str(jar_path),
                "-de", str(dsn_path), "-do", str(ses_path),
                f"--router.autorouter.max_passes={mp_str}",
                "--router.max_threads=1",
                "--feature_flags.offline_mode=true",
            ]
            res_fr2 = subprocess.run(
                cmd_v2,
                capture_output=True,
                text=True,
                timeout=max(30, int(timeout_s)),
            )
            if res_fr2.returncode != 0 or not ses_path.is_file():
                raise RuntimeError(
                    f"Freerouting failed: {res_fr.stderr or res_fr.stdout} | v2 fallback: {res_fr2.stderr or res_fr2.stdout}"
                )

        ses_routes = specctra_bridge.import_specctra_ses(
            ses_path=ses_path,
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            min_width_mm=min_track_width_mm,
        )

    edit_pcb_traces(
        pcb_path=str(source_pcb),
        add_segments=ses_routes["segments"],
        add_vias=ses_routes["vias"],
        clear_all=False,
        output_path=str(dest_pcb),
    )

    if net_widths or min_track_width_mm > 0:
        update_trace_widths(
            str(dest_pcb),
            net_widths=net_widths,
            min_width_mm=min_track_width_mm,
            adaptive_neckdown=auto_neckdown,
            clearance_mm=clearance_mm,
            output_path=str(dest_pcb),
        )

    return {
        "status": "ok",
        "saved_path": str(dest_pcb),
        "dsn_capped_nets": dsn_meta.get("capped_nets", {}),
        "dsn_obstacle_pins": dsn_meta.get("obstacle_pin_count", 0),
        "imported_segments": len(ses_routes["segments"]),
        "imported_vias": len(ses_routes["vias"]),
    }


def fanout_power_vias(
    pcb_path: str,
    nets: list[str] | None = None,
    stub_length_mm: float = 1.0,
    trace_width_mm: float = 0.3,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    clearance_mm: float = 0.2,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Generate short SMD escape stubs + vias to internal copper planes (`In1.Cu`/`In2.Cu`), with local A* escape fallback."""
    try:
        import electrical_editor
        import spatial_index
        from core.rule_engine import _extract_keepout_zones, _point_in_polygon
    except ImportError:
        from . import electrical_editor, spatial_index
        from .core.rule_engine import _extract_keepout_zones, _point_in_polygon

    source, dest, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_fanout")
    resolved, tree = pcb_inspector._parse_pcb_file(str(source))
    net_map = pcb_inspector._extract_net_map(tree)
    fps, all_pads = pcb_inspector._parse_footprints_and_pads(tree, net_map)
    existing_segs = pcb_inspector._extract_segments(tree, net_map)
    existing_vias = pcb_inspector._extract_vias(tree, net_map)
    bbox = pcb_inspector._extract_board_bbox(tree)
    keepouts = _extract_keepout_zones(tree)
    sidx = spatial_index.BoardSpatialIndex(str(source))
    all_net_names = {str(p.get("net", "")) for p in all_pads if p.get("net")} | {str(s.get("net", "")) for s in existing_segs if s.get("net")}
    pro_rules = electrical_editor.resolve_netclasses_from_pro(str(source), all_net_names)

    def _pair_clearance(net_a: str, net_b: str) -> float:
        ca = float((pro_rules.get(net_a) or {}).get("clearance", clearance_mm))
        cb = float((pro_rules.get(net_b) or {}).get("clearance", clearance_mm))
        return max(float(clearance_mm), ca, cb)

    zone_nets: set[str] = set()
    for znode in pcb_inspector._child_nodes(tree, "zone"):
        znet = pcb_inspector._resolve_net_name(
            pcb_inspector._first_child(znode, "net"),
            net_map,
            pcb_inspector._first_child(znode, "net_name"),
        )
        if znet:
            zone_nets.add(znet)

    target_nets = set(nets) if nets else (zone_nets or {"GND"})
    fp_centers = {
        str(fp["reference"]): (
            (float(fp["bbox"]["min_x"]) + float(fp["bbox"]["max_x"])) * 0.5,
            (float(fp["bbox"]["min_y"]) + float(fp["bbox"]["max_y"])) * 0.5,
        )
        for fp in fps
    }

    via_rad = via_size_mm * 0.5
    new_segs: list[dict[str, Any]] = []
    new_vias: list[dict[str, Any]] = []
    skipped_pads: list[str] = []

    def _via_clear(vx: float, vy: float, pad_net: str, pad_layer: str) -> bool:
        """Check whether candidate via `(vx, vy)` clears board polygon/cutouts, keepouts, pads, segments, and vias."""
        if not sidx.point_inside_board(vx, vy, margin_mm=via_rad + clearance_mm + 0.15):
            return False
        for ko in keepouts:
            if (ko["flags"].get("vias") or ko["flags"].get("tracks")) and _point_in_polygon(vx, vy, ko["polygon"]):
                return False
        for opad in all_pads:
            opx, opy = float(opad["x"]), float(opad["y"])
            hsx = float(opad.get("size_x", 1.0)) * 0.5
            hsy = float(opad.get("size_y", 1.0)) * 0.5
            onet = str(opad.get("net", ""))
            req = (0.05 if onet == pad_net else _pair_clearance(pad_net, onet)) + via_rad
            if (opx - hsx - req) <= vx <= (opx + hsx + req) and (opy - hsy - req) <= vy <= (opy + hsy + req):
                return False
        for ov in existing_vias + [{"x": v["at"][0], "y": v["at"][1], "size": v["size"], "net": v["net"]} for v in new_vias]:
            d = math.hypot(vx - float(ov["x"]), vy - float(ov["y"]))
            onet = str(ov.get("net", ""))
            req = via_rad + float(ov.get("size", via_size_mm)) * 0.5 + (0.15 if onet == pad_net else _pair_clearance(pad_net, onet))
            if d < req:
                return False
        for oseg in existing_segs + [
            {
                "x1": s["start"][0],
                "y1": s["start"][1],
                "x2": s["end"][0],
                "y2": s["end"][1],
                "width": s["width"],
                "layer": s["layer"],
                "net": s["net"],
            }
            for s in new_segs
        ]:
            onet = str(oseg.get("net", ""))
            if onet == pad_net:
                continue
            d = _point_to_seg_dist(vx, vy, float(oseg["x1"]), float(oseg["y1"]), float(oseg["x2"]), float(oseg["y2"]))
            if d < via_rad + float(oseg.get("width", 0.25)) * 0.5 + _pair_clearance(pad_net, onet):
                return False
        return True

    def _stub_clear(
        sx: float,
        sy: float,
        ex: float,
        ey: float,
        stub_w: float,
        pad_net: str,
        pad_layer: str,
    ) -> bool:
        """Check that the pad-to-via stub segment clears foreign-net pads, segments, and vias on `pad_layer`."""
        half_w = stub_w * 0.5
        for opad in all_pads:
            onet = str(opad.get("net", ""))
            if onet == pad_net:
                continue
            op_lyrs = opad.get("layers", [])
            if not ("*.Cu" in op_lyrs or pad_layer in op_lyrs):
                continue
            opx, opy = float(opad["x"]), float(opad["y"])
            hsx = float(opad.get("size_x", 1.0)) * 0.5
            hsy = float(opad.get("size_y", 1.0)) * 0.5
            d_rect = _seg_to_rect_dist(sx, sy, ex, ey, opx - hsx, opy - hsy, opx + hsx, opy + hsy)
            if d_rect < half_w + _pair_clearance(pad_net, onet):
                return False
        for oseg in existing_segs + [
            {
                "x1": s["start"][0],
                "y1": s["start"][1],
                "x2": s["end"][0],
                "y2": s["end"][1],
                "width": s["width"],
                "layer": s["layer"],
                "net": s["net"],
            }
            for s in new_segs
        ]:
            onet = str(oseg.get("net", ""))
            if onet == pad_net or str(oseg.get("layer", "")) != pad_layer:
                continue
            d_seg = _seg_to_seg_dist(
                sx,
                sy,
                ex,
                ey,
                float(oseg["x1"]),
                float(oseg["y1"]),
                float(oseg["x2"]),
                float(oseg["y2"]),
            )
            if d_seg < half_w + float(oseg.get("width", 0.25)) * 0.5 + _pair_clearance(pad_net, onet):
                return False
        for ov in existing_vias + [{"x": v["at"][0], "y": v["at"][1], "size": v["size"], "net": v["net"]} for v in new_vias]:
            onet = str(ov.get("net", ""))
            if onet == pad_net:
                continue
            d_via = _point_to_seg_dist(float(ov["x"]), float(ov["y"]), sx, sy, ex, ey)
            if d_via < half_w + float(ov.get("size", via_size_mm)) * 0.5 + _pair_clearance(pad_net, onet):
                return False
        return True

    def _local_astar_fanout(px: float, py: float, stub_w: float, pad_net: str, pad_layer: str) -> bool:
        """Local 8-direction Dijkstra escape on `pad_layer` to nearest clean via or same-net via within 5 mm."""
        step = 0.25
        max_r = 5.0
        half_n = int(round(max_r / step))
        all_same_vias = [
            (float(v["x"]), float(v["y"])) for v in existing_vias if str(v.get("net", "")) == pad_net
        ] + [
            (float(v["at"][0]), float(v["at"][1])) for v in new_vias if str(v.get("net", "")) == pad_net
        ]
        pq: list[tuple[float, int, int]] = [(0.0, 0, 0)]
        dist_map: dict[tuple[int, int], float] = {(0, 0): 0.0}
        parent_map: dict[tuple[int, int], tuple[int, int] | None] = {(0, 0): None}
        moves = [
            (1, 0, step), (-1, 0, step), (0, 1, step), (0, -1, step),
            (1, 1, step * 1.4142), (1, -1, step * 1.4142), (-1, 1, step * 1.4142), (-1, -1, step * 1.4142),
        ]

        def _xy(ix: int, iy: int) -> tuple[float, float]:
            return (round(px + ix * step, 4), round(py + iy * step, 4))

        iters = 0
        while pq and iters < 2500:
            iters += 1
            g, ix, iy = heapq.heappop(pq)
            if g > dist_map.get((ix, iy), 1e9) + 1e-6:
                continue
            cx, cy = _xy(ix, iy)
            if g >= 0.45:
                # Tie into an existing same-net via?
                for svx, svy in all_same_vias:
                    if math.hypot(cx - svx, cy - svy) <= 0.65 and _stub_clear(cx, cy, svx, svy, stub_w, pad_net, pad_layer):
                        pts = [(svx, svy)]
                        cur: tuple[int, int] | None = (ix, iy)
                        while cur is not None:
                            pts.append(_xy(*cur))
                            cur = parent_map[cur]
                        pts.reverse()
                        for a, b in zip(pts, pts[1:]):
                            if math.hypot(b[0] - a[0], b[1] - a[1]) > 0.01:
                                new_segs.append({"start": [a[0], a[1]], "end": [b[0], b[1]], "width": stub_w, "layer": pad_layer, "net": pad_net, "locked": True})
                        return True
                # Drop a clean new via right here?
                if g >= 0.70 and _via_clear(cx, cy, pad_net, pad_layer):
                    pts = []
                    cur = (ix, iy)
                    while cur is not None:
                        pts.append(_xy(*cur))
                        cur = parent_map[cur]
                    pts.reverse()
                    for a, b in zip(pts, pts[1:]):
                        if math.hypot(b[0] - a[0], b[1] - a[1]) > 0.01:
                            new_segs.append({"start": [a[0], a[1]], "end": [b[0], b[1]], "width": stub_w, "layer": pad_layer, "net": pad_net, "locked": True})
                    new_vias.append({"at": [cx, cy], "size": via_size_mm, "drill": via_drill_mm, "layers": ["F.Cu", "B.Cu"], "net": pad_net, "locked": True})
                    return True
            if g > max_r * 1.3:
                continue
            for dx, dy, cost in moves:
                nx_i, ny_i = ix + dx, iy + dy
                if abs(nx_i) > half_n or abs(ny_i) > half_n:
                    continue
                ng = g + cost
                if ng >= dist_map.get((nx_i, ny_i), 1e9):
                    continue
                tx, ty = _xy(nx_i, ny_i)
                if not sidx.point_inside_board(tx, ty, margin_mm=stub_w * 0.5 + clearance_mm):
                    continue
                if not _stub_clear(cx, cy, tx, ty, stub_w, pad_net, pad_layer):
                    continue
                dist_map[(nx_i, ny_i)] = ng
                parent_map[(nx_i, ny_i)] = (ix, iy)
                heapq.heappush(pq, (ng, nx_i, ny_i))
        return False

    for pad in all_pads:
        pnet = str(pad.get("net", ""))
        if pnet not in target_nets:
            continue
        plyrs = pad.get("layers", [])
        if "*.Cu" in plyrs:
            continue
        pad_lyr = "B.Cu" if "B.Cu" in plyrs else "F.Cu"
        px, py = float(pad["x"]), float(pad["y"])
        already_connected = any(
            str(v.get("net", "")) == pnet and math.hypot(float(v["x"]) - px, float(v["y"]) - py) <= stub_length_mm + 1.2
            for v in existing_vias
        ) or any(
            str(s.get("net", "")) == pnet
            and str(s.get("layer", "")) == pad_lyr
            and min(math.hypot(float(s["x1"]) - px, float(s["y1"]) - py), math.hypot(float(s["x2"]) - px, float(s["y2"]) - py)) <= 0.3
            for s in existing_segs
        )
        if already_connected:
            continue

        ref = str(pad.get("reference", ""))
        fcx, fcy = fp_centers.get(ref, (px, py))
        odx, ody = px - fcx, py - fcy
        omag = math.hypot(odx, ody)
        dirs: list[tuple[float, float]] = []
        if omag > 1e-3:
            dirs.append((odx / omag, ody / omag))
        dirs.extend([(0.0, -1.0), (0.0, 1.0), (-1.0, 0.0), (1.0, 0.0), (0.7071, -0.7071), (-0.7071, -0.7071), (0.7071, 0.7071), (-0.7071, 0.7071)])

        pad_half = max(float(pad.get("size_x", 0.8)), float(pad.get("size_y", 0.8))) * 0.5
        base_dist = max(float(stub_length_mm), pad_half + via_rad + 0.25)
        pdim = min(float(pad.get("size_x", trace_width_mm)), float(pad.get("size_y", trace_width_mm)))
        stub_w = round(max(0.2, min(float(trace_width_mm), pdim * 0.85)), 3)
        placed = False
        for mult in (1.0, 1.4, 1.9):
            dist = base_dist * mult
            for ux, uy in dirs:
                vx, vy = round(px + ux * dist, 4), round(py + uy * dist, 4)
                if _via_clear(vx, vy, pnet, pad_lyr) and _stub_clear(px, py, vx, vy, stub_w, pnet, pad_lyr):
                    new_segs.append(
                        {
                            "start": [round(px, 4), round(py, 4)],
                            "end": [vx, vy],
                            "width": stub_w,
                            "layer": pad_lyr,
                            "net": pnet,
                            "locked": True,
                        }
                    )
                    new_vias.append(
                        {
                            "at": [vx, vy],
                            "size": via_size_mm,
                            "drill": via_drill_mm,
                            "layers": ["F.Cu", "B.Cu"],
                            "net": pnet,
                            "locked": True,
                        }
                    )
                    placed = True
                    break
            if placed:
                break
        if not placed:
            placed = _local_astar_fanout(px, py, stub_w, pnet, pad_lyr)
        if not placed:
            skipped_pads.append(f"{ref}.{pad.get('pad_number', '?')}")

    write_res = edit_pcb_traces(
        pcb_path=str(source),
        add_segments=new_segs,
        add_vias=new_vias,
        output_path=str(dest),
    )
    return {
        "status": write_res["status"],
        "source_pcb": str(source),
        "saved_path": write_res["saved_path"],
        "target_nets": sorted(target_nets),
        "fanned_out_pads": len(new_vias),
        "skipped_pads": skipped_pads,
        "lock_files": lock_info.get("lock_files", []),
    }


def autoroute_pcb_nets(
    pcb_path: str,
    nets: list[str] | None = None,
    grid_step_mm: float = 0.5,
    trace_width_mm: float = 0.3,
    clearance_mm: float = 0.25,
    allow_vias: bool = True,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    output_path: str | None = None,
    net_widths: dict[str, float] | None = None,
    auto_neckdown: bool = True,
    router: str = "auto",
    freerouting_jar: str | None = None,
    freerouting_timeout_s: int = 180,
    min_track_width_mm: float = 0.2,
    cleanup_with_astar: bool = False,
    auto_fanout: bool = True,
    route_first: bool | None = None,
    route_layers: list[str] | None = None,
) -> dict[str, Any]:
    """Autoroute unrouted connections using single-threaded Freerouting (route-first on 4+L) or keepout/cutout-aware A*."""
    source = Path(pcb_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"PCB file does not exist: {source}")

    source_text = source.read_text(encoding="utf-8", errors="replace")
    is_multilayer = '"In1.Cu"' in source_text or '"In2.Cu"' in source_text
    use_route_first = is_multilayer if route_first is None else bool(route_first)

    # Identify internal copper plane nets (In1.Cu/In2.Cu zones) so route-first excludes them from Freerouting
    internal_plane_nets: set[str] = set()
    if is_multilayer:
        try:
            _, _tree_tmp = pcb_inspector._parse_pcb_file(str(source))
            _nmap_tmp = pcb_inspector._extract_net_map(_tree_tmp)
            for _z in pcb_inspector._extract_zones(_tree_tmp, _nmap_tmp):
                _z_lyrs = _z.get("layers") or [l.strip() for l in str(_z.get("layer", "")).split(",") if l.strip()]
                if any(l in ("In1.Cu", "In2.Cu") for l in _z_lyrs) and _z.get("net"):
                    internal_plane_nets.add(str(_z["net"]))
        except Exception:
            pass

    fanout_summary: dict[str, Any] | None = None
    if auto_fanout and allow_vias and is_multilayer and not use_route_first:
        try:
            fanout_res = fanout_power_vias(
                pcb_path=str(source),
                via_size_mm=via_size_mm,
                via_drill_mm=via_drill_mm,
                clearance_mm=clearance_mm,
                output_path=output_path,
            )
            if fanout_res.get("status") in ("ok", "ok_staged"):
                fanout_summary = {
                    "fanned_out_pads": fanout_res.get("fanned_out_pads", 0),
                    "skipped_pads": fanout_res.get("skipped_pads", []),
                }
                saved_f = fanout_res.get("saved_path") or fanout_res.get("output_path")
                if saved_f:
                    source = Path(str(saved_f)).expanduser().resolve()
                    source_text = source.read_text(encoding="utf-8", errors="replace")
        except Exception:
            fanout_summary = None

    effective_net_widths: dict[str, float] = {}
    try:
        import electrical_editor

        board_net_names = list(_parse_net_map(source_text)[0].keys())
        effective_net_widths.update(electrical_editor.resolve_net_widths_from_pro(str(source), board_net_names))
    except Exception:
        pass
    if net_widths:
        effective_net_widths.update({str(k): float(v) for k, v in net_widths.items()})
    net_widths = effective_net_widths or None

    router_mode = str(router).strip().lower()
    fallback_reason: str | None = None
    router_used = "astar"

    if router_mode in ("auto", "freerouting"):
        java_bin, jar_path, env_reason = _discover_freerouting_env(freerouting_jar)
        if java_bin and jar_path:
            _, dest_pcb, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_routed")
            try:
                fr_res = _run_freerouting(
                    source,
                    dest_pcb,
                    java_bin,
                    jar_path,
                    timeout_s=freerouting_timeout_s,
                    trace_width_mm=trace_width_mm,
                    clearance_mm=clearance_mm,
                    via_size_mm=via_size_mm,
                    via_drill_mm=via_drill_mm,
                    net_widths=net_widths,
                    min_track_width_mm=min_track_width_mm,
                    auto_neckdown=auto_neckdown,
                    route_layers=route_layers,
                    exclude_nets=(internal_plane_nets if (use_route_first and internal_plane_nets) else None),
                )
                # Post-route fanout when using route-first on 4+L boards (avoids walling off fine-pitch ICs!)
                if auto_fanout and allow_vias and is_multilayer and use_route_first:
                    try:
                        fanout_res = fanout_power_vias(
                            pcb_path=str(dest_pcb),
                            nets=(sorted(internal_plane_nets) if internal_plane_nets else None),
                            via_size_mm=via_size_mm,
                            via_drill_mm=via_drill_mm,
                            clearance_mm=clearance_mm,
                            output_path=str(dest_pcb),
                        )
                        fanout_summary = {
                            "mode": "post_route",
                            "fanned_out_pads": fanout_res.get("fanned_out_pads", 0),
                            "skipped_pads": fanout_res.get("skipped_pads", []),
                        }
                    except Exception:
                        pass
                zones_refilled = False
                if "(zone" in dest_pcb.read_text(encoding="utf-8"):
                    try:
                        from cli_wrapper import KiCadCLI

                        refill_res = KiCadCLI().refill_pcb_zones(
                            str(dest_pcb),
                            output_path=str(dest_pcb),
                            force_when_locked=True,
                        )
                        zones_refilled = refill_res.get("status") in ("ok", "ok_staged")
                    except Exception:
                        zones_refilled = False
                post_unrouted = pcb_inspector.find_unrouted_pads(str(dest_pcb))
                cleanup_candidates = post_unrouted.get("completely_unrouted_pads", [])
                if not zones_refilled:
                    cleanup_candidates = cleanup_candidates + post_unrouted.get("zone_only_pads", [])
                remaining_nets = sorted(
                    {
                        p["net"]
                        for p in cleanup_candidates
                        if p.get("net") and (not nets or p["net"] in set(nets))
                    }
                )
                if remaining_nets and router_mode == "auto" and cleanup_with_astar:
                    cleanup_res = autoroute_pcb_nets(
                        pcb_path=str(dest_pcb),
                        nets=remaining_nets,
                        grid_step_mm=grid_step_mm,
                        trace_width_mm=trace_width_mm,
                        clearance_mm=clearance_mm,
                        allow_vias=allow_vias,
                        via_size_mm=via_size_mm,
                        via_drill_mm=via_drill_mm,
                        output_path=str(dest_pcb),
                        net_widths=net_widths,
                        auto_neckdown=auto_neckdown,
                        router="astar",
                        route_layers=route_layers,
                    )
                    return {
                        **cleanup_res,
                        "status": "ok" if dest_pcb == source else "ok_staged",
                        "router_used": "freerouting+astar_cleanup",
                        "route_first": use_route_first,
                        "fanout_summary": fanout_summary,
                        "zones_refilled": zones_refilled,
                        "cleanup_nets": remaining_nets,
                        "source_pcb": str(source),
                        "saved_path": str(dest_pcb),
                        "lock_files": lock_info.get("lock_files", []),
                    }
                return {
                    "status": "ok" if dest_pcb == source else "ok_staged",
                    "router_used": "freerouting",
                    "route_first": use_route_first,
                    "fanout_summary": fanout_summary,
                    "zones_refilled": zones_refilled,
                    "source_pcb": str(source),
                    "saved_path": fr_res["saved_path"],
                    "remaining_unrouted_nets": remaining_nets,
                    "lock_files": lock_info.get("lock_files", []),
                }
            except Exception as exc:
                if router_mode == "freerouting":
                    return {"status": "error", "router_used": "freerouting", "error": str(exc)}
                fallback_reason = str(exc)
                router_used = "astar_fallback"
        else:
            if router_mode == "freerouting":
                return {"status": "error", "router_used": "freerouting", "error": env_reason}
            fallback_reason = env_reason
            router_used = "astar_fallback"

    resolved, tree = pcb_inspector._parse_pcb_file(str(source))
    net_map = pcb_inspector._extract_net_map(tree)
    _, all_pads = pcb_inspector._parse_footprints_and_pads(tree, net_map)
    segments = pcb_inspector._extract_segments(tree, net_map)
    bbox = pcb_inspector._extract_board_bbox(tree) or {
        "min_x": min((float(p["x"]) for p in all_pads), default=0.0) - 5.0,
        "min_y": min((float(p["y"]) for p in all_pads), default=0.0) - 5.0,
        "max_x": max((float(p["x"]) for p in all_pads), default=100.0) + 5.0,
        "max_y": max((float(p["y"]) for p in all_pads), default=100.0) + 5.0,
    }
    unrouted_info = pcb_inspector.find_unrouted_pads(str(source))

    edge_margin = max(0.5, clearance_mm + trace_width_mm * 0.5)
    min_x = float(bbox["min_x"]) + edge_margin
    min_y = float(bbox["min_y"]) + edge_margin
    max_x = float(bbox["max_x"]) - edge_margin
    max_y = float(bbox["max_y"]) - edge_margin
    if max_x <= min_x:
        min_x, max_x = float(bbox["min_x"]), float(bbox["max_x"])
    if max_y <= min_y:
        min_y, max_y = float(bbox["min_y"]), float(bbox["max_y"])

    step = max(0.2, float(grid_step_mm))
    nx = int(math.ceil((max_x - min_x) / step)) + 1
    ny = int(math.ceil((max_y - min_y) / step)) + 1

    def x_to_gx(x: float) -> int:
        """Convert board X coordinate (mm) to clamped grid X index."""
        return max(0, min(nx - 1, int(round((x - min_x) / step))))

    def y_to_gy(y: float) -> int:
        """Convert board Y coordinate (mm) to clamped grid Y index."""
        return max(0, min(ny - 1, int(round((y - min_y) / step))))

    def gx_to_x(gx: int) -> float:
        """Convert grid X index to board X coordinate (mm)."""
        return round(min_x + gx * step, 4)

    def gy_to_y(gy: int) -> float:
        """Convert grid Y index to board Y coordinate (mm)."""
        return round(min_y + gy * step, 4)

    try:
        import spatial_index
        from core.rule_engine import _extract_keepout_zones, _point_in_polygon
    except ImportError:
        from . import spatial_index
        from .core.rule_engine import _extract_keepout_zones, _point_in_polygon

    sidx_astar = spatial_index.BoardSpatialIndex(str(source))
    astar_keepouts = _extract_keepout_zones(tree)
    astar_layers = list(route_layers) if route_layers else ["F.Cu", "B.Cu"]
    if "F.Cu" not in astar_layers:
        astar_layers.insert(0, "F.Cu")
    n_astar_layers = len(astar_layers)
    blocked: list[dict[tuple[int, int], set[str]]] = [{} for _ in range(n_astar_layers)]
    keepout = clearance_mm + trace_width_mm * 0.5 + step * 0.5

    # Pre-block outside-board / cutout cells and keepout-zone cells across relevant layers
    if sidx_astar.cutouts or astar_keepouts:
        for gx in range(nx):
            wx = gx_to_x(gx)
            for gy in range(ny):
                wy = gy_to_y(gy)
                if not sidx_astar.point_inside_board(wx, wy, margin_mm=edge_margin * 0.6):
                    for li in range(n_astar_layers):
                        blocked[li].setdefault((gx, gy), set()).add("__BOARD_CUTOUT__")
                    continue
                for ko in astar_keepouts:
                    if (ko["flags"].get("tracks") or ko["flags"].get("vias")) and _point_in_polygon(wx, wy, ko["polygon"]):
                        ko_lyrs = ko.get("layers") or ["*.Cu"]
                        for li, lname in enumerate(astar_layers):
                            if "*.Cu" in ko_lyrs or ("F&B.Cu" in ko_lyrs and lname in ("F.Cu", "B.Cu")) or lname in ko_lyrs:
                                blocked[li].setdefault((gx, gy), set()).add("__KEEPOUT__")

    for pad in all_pads:
        px, py = float(pad["x"]), float(pad["y"])
        rx = max(float(pad.get("size_x", 1.0)) * 0.5, 0.4) + keepout
        ry = max(float(pad.get("size_y", 1.0)) * 0.5, 0.4) + keepout
        pnet = str(pad.get("net", ""))
        pad_layers = pad.get("layers", [])
        l_indices: list[int] = []
        for li, lname in enumerate(astar_layers):
            if "*.Cu" in pad_layers or lname in pad_layers:
                l_indices.append(li)
        gx0, gx1 = x_to_gx(px - rx), x_to_gx(px + rx)
        gy0, gy1 = y_to_gy(py - ry), y_to_gy(py + ry)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                for li in l_indices:
                    blocked[li].setdefault((gx, gy), set()).add(pnet)

    for seg in segments:
        layer = str(seg.get("layer", ""))
        if layer not in astar_layers:
            continue
        li = astar_layers.index(layer)
        snet = str(seg.get("net", ""))
        sx, sy = float(seg["x1"]), float(seg["y1"])
        ex, ey = float(seg["x2"]), float(seg["y2"])
        rad = float(seg.get("width", 0.3)) * 0.5 + keepout
        gx0, gx1 = x_to_gx(min(sx, ex) - rad), x_to_gx(max(sx, ex) + rad)
        gy0, gy1 = y_to_gy(min(sy, ey) - rad), y_to_gy(max(sy, ey) + rad)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                if _point_to_seg_dist(gx_to_x(gx), gy_to_y(gy), sx, sy, ex, ey) <= rad:
                    blocked[li].setdefault((gx, gy), set()).add(snet)

    target_net_set = set(nets) if nets else None
    pads_by_net: dict[str, list[dict[str, Any]]] = {}
    for pad in all_pads:
        nname = str(pad.get("net", ""))
        if not nname or (target_net_set is not None and nname not in target_net_set):
            continue
        pads_by_net.setdefault(nname, []).append(pad)

    unrouted_keys = {
        (p["reference"], str(p["pad_number"]), p["net"])
        for p in unrouted_info.get("completely_unrouted_pads", []) + unrouted_info.get("zone_only_pads", [])
    }

    all_new_segments: list[dict[str, Any]] = []
    all_new_vias: list[dict[str, Any]] = []
    routed_connections: list[dict[str, Any]] = []
    failed_connections: list[dict[str, Any]] = []

    neighbors = [
        (1, 0, 1.0),
        (-1, 0, 1.0),
        (0, 1, 1.0),
        (0, -1, 1.0),
        (1, 1, 1.4142),
        (1, -1, 1.4142),
        (-1, 1, 1.4142),
        (-1, -1, 1.4142),
    ]

    def _net_route_priority(item: tuple[str, list[dict[str, Any]]]) -> tuple[int, float, int, str]:
        """Order nets so short/critical signals route first and long power/GND rails route last."""
        nname, npads = item
        upper = nname.upper()
        is_pwr = 2 if (upper in {"GND", "VSS", "VCC", "VDD"} or upper.startswith(("+", "PWR", "VIN", "VBUS"))) else (
            0 if any(tok in upper for tok in ("XTAL", "SDA", "SCL", "CLK")) else 1
        )
        xs = [float(p["x"]) for p in npads]
        ys = [float(p["y"]) for p in npads]
        hpwl = (max(xs) - min(xs)) + (max(ys) - min(ys)) if npads else 0.0
        return (is_pwr, hpwl, len(npads), nname)

    for net_name, net_pads in sorted(pads_by_net.items(), key=_net_route_priority):
        if len(net_pads) < 2:
            continue

        parent = list(range(len(net_pads)))

        def _uf_find(idx: int) -> int:
            """Find Disjoint-Set representative for pad index."""
            while parent[idx] != idx:
                parent[idx] = parent[parent[idx]]
                idx = parent[idx]
            return idx

        def _uf_union(a: int, b: int) -> None:
            """Merge two pad clusters in Disjoint-Set."""
            ra, rb = _uf_find(a), _uf_find(b)
            if ra != rb:
                parent[rb] = ra

        net_segs = [s for s in segments if str(s.get("net", "")) == net_name]
        if net_segs:
            seg_adj: dict[tuple[str, float, float], list[tuple[str, float, float]]] = {}
            for s in net_segs:
                lyr = str(s.get("layer", ""))
                p1 = (lyr, round(float(s["x1"]), 3), round(float(s["y1"]), 3))
                p2 = (lyr, round(float(s["x2"]), 3), round(float(s["y2"]), 3))
                seg_adj.setdefault(p1, []).append(p2)
                seg_adj.setdefault(p2, []).append(p1)

            pad_clusters: dict[int, set[tuple[str, float, float]]] = {}
            for idx, pad in enumerate(net_pads):
                px, py = float(pad["x"]), float(pad["y"])
                conn_r = max(min(float(pad.get("size_x", 1.0)), float(pad.get("size_y", 1.0))) * 0.5, 0.25) + 0.05
                plyrs = pad.get("layers", [])
                seeds = [
                    pt
                    for pt in seg_adj
                    if any(
                        pt[0] == pl or (pl == "*.Cu" and pt[0] in ("F.Cu", "B.Cu"))
                        for pl in plyrs
                    )
                    and math.hypot(pt[1] - px, pt[2] - py) <= conn_r
                ]
                visited: set[tuple[str, float, float]] = set(seeds)
                stack = list(seeds)
                while stack:
                    cur = stack.pop()
                    for nxt in seg_adj.get(cur, ()):
                        if nxt not in visited:
                            visited.add(nxt)
                            stack.append(nxt)
                pad_clusters[idx] = visited
            for i in range(len(net_pads)):
                if not pad_clusters[i]:
                    continue
                for j in range(i + 1, len(net_pads)):
                    if pad_clusters[i] & pad_clusters[j]:
                        _uf_union(i, j)

        while len({_uf_find(i) for i in range(len(net_pads))}) > 1:
            best_pair: tuple[int, int] | None = None
            best_dist = 1e18
            for i in range(len(net_pads)):
                for j in range(i + 1, len(net_pads)):
                    if _uf_find(i) == _uf_find(j):
                        continue
                    d = math.hypot(
                        float(net_pads[i]["x"]) - float(net_pads[j]["x"]),
                        float(net_pads[i]["y"]) - float(net_pads[j]["y"]),
                    )
                    if d < best_dist:
                        best_dist = d
                        best_pair = (i, j)
            if best_pair is None:
                break
            src_idx, dst_idx = best_pair
            src_pad, dst_pad = net_pads[src_idx], net_pads[dst_idx]
            _uf_union(src_idx, dst_idx)

            sgx, sgy = x_to_gx(float(src_pad["x"])), y_to_gy(float(src_pad["y"]))
            dgx, dgy = x_to_gx(float(dst_pad["x"])), y_to_gy(float(dst_pad["y"]))

            def _pad_layer_indices(p_obj: dict[str, Any]) -> list[int]:
                ply = p_obj.get("layers", [])
                if "*.Cu" in ply:
                    return list(range(n_astar_layers))
                idxs = [i for i, ln in enumerate(astar_layers) if ln in ply]
                return idxs or [0]

            src_layers = _pad_layer_indices(src_pad)
            dst_layers = set(_pad_layer_indices(dst_pad))

            open_heap: list[tuple[float, float, int, int, int]] = []
            g_score: dict[tuple[int, int, int], float] = {}
            came_from: dict[tuple[int, int, int], tuple[int, int, int]] = {}

            for sli in src_layers:
                state = (sli, sgx, sgy)
                g_score[state] = 0.0
                h = math.hypot(dgx - sgx, dgy - sgy)
                heapq.heappush(open_heap, (h, 0.0, sli, sgx, sgy))

            found_goal: tuple[int, int, int] | None = None
            max_iters = 60000
            iters = 0

            net_trace_w = float((net_widths or {}).get(net_name, trace_width_mm))
            extra_cells = int(math.ceil(max(0.0, (net_trace_w - trace_width_mm) * 0.5) / step))
            via_r_cells = int(
                math.ceil(max(0.0, (via_size_mm * 0.5 + clearance_mm - trace_width_mm * 0.5)) / step)
            )

            def _cell_blocked(layer_idx: int, cx: int, cy: int, radius: int = extra_cells) -> bool:
                """Check whether routing at `(cx, cy)` with `radius` clearance hits another net."""
                if radius <= 0:
                    occ = blocked[layer_idx].get((cx, cy))
                    return bool(occ and (occ - {net_name}) and (cx, cy) not in {(sgx, sgy), (dgx, dgy)})
                for ox in range(-radius, radius + 1):
                    for oy in range(-radius, radius + 1):
                        if ox * ox + oy * oy > radius * radius + 1:
                            continue
                        tx, ty = cx + ox, cy + oy
                        occ = blocked[layer_idx].get((tx, ty))
                        if occ and (occ - {net_name}) and (tx, ty) not in {(sgx, sgy), (dgx, dgy)}:
                            return True
                return False

            while open_heap and iters < max_iters:
                iters += 1
                _, g_curr, li, gx, gy = heapq.heappop(open_heap)
                if (gx, gy) == (dgx, dgy) and li in dst_layers:
                    found_goal = (li, gx, gy)
                    break
                if g_curr > g_score.get((li, gx, gy), 1e18):
                    continue

                for dx, dy, step_cost in neighbors:
                    ngx, ngy = gx + dx, gy + dy
                    if not (0 <= ngx < nx and 0 <= ngy < ny):
                        continue
                    if _cell_blocked(li, ngx, ngy):
                        continue
                    if dx != 0 and dy != 0 and (_cell_blocked(li, gx + dx, gy) or _cell_blocked(li, gx, gy + dy)):
                        continue
                    prev_state = came_from.get((li, gx, gy))
                    turn_pen = 0.0
                    if prev_state is not None and prev_state[0] == li:
                        pdx, pdy = gx - prev_state[1], gy - prev_state[2]
                        if (pdx, pdy) != (dx, dy):
                            turn_pen = 0.15
                    dir_bias = 0.05 if (li % 2 == 0 and dx == 0) or (li % 2 == 1 and dy == 0) else 0.0
                    ng = g_curr + step_cost + dir_bias + turn_pen
                    nstate = (li, ngx, ngy)
                    if ng < g_score.get(nstate, 1e18):
                        g_score[nstate] = ng
                        came_from[nstate] = (li, gx, gy)
                        nh = math.hypot(dgx - ngx, dgy - ngy)
                        heapq.heappush(open_heap, (ng + nh, ng, li, ngx, ngy))

                if allow_vias and n_astar_layers > 1:
                    if all(not _cell_blocked(check_li, gx, gy, via_r_cells) for check_li in range(n_astar_layers)):
                        for oli in range(n_astar_layers):
                            if oli == li:
                                continue
                            ng = g_curr + 6.0
                            vstate = (oli, gx, gy)
                            if ng < g_score.get(vstate, 1e18):
                                g_score[vstate] = ng
                                came_from[vstate] = (li, gx, gy)
                                nh = math.hypot(dgx - gx, dgy - gy)
                                heapq.heappush(open_heap, (ng + nh, ng, oli, gx, gy))

            if found_goal is None:
                failed_connections.append(
                    {
                        "net": net_name,
                        "from": f"{src_pad['reference']}.{src_pad['pad_number']}",
                        "to": f"{dst_pad['reference']}.{dst_pad['pad_number']}",
                    }
                )
                continue

            grid_path: list[tuple[int, int, int]] = []
            curr_state: tuple[int, int, int] | None = found_goal
            while curr_state is not None:
                grid_path.append(curr_state)
                curr_state = came_from.get(curr_state)
            grid_path.reverse()

            mark_r = max(0, extra_cells)
            for idx_gp, (pli, pgx, pgy) in enumerate(grid_path):
                for ox in range(-mark_r, mark_r + 1):
                    for oy in range(-mark_r, mark_r + 1):
                        if ox * ox + oy * oy <= mark_r * mark_r + 1:
                            blocked[pli].setdefault((pgx + ox, pgy + oy), set()).add(net_name)
                if idx_gp > 0 and grid_path[idx_gp - 1][0] != pli:
                    vr = max(1, via_r_cells + 1)
                    for ox in range(-vr, vr + 1):
                        for oy in range(-vr, vr + 1):
                            if ox * ox + oy * oy <= vr * vr + 1:
                                for all_li in range(n_astar_layers):
                                    blocked[all_li].setdefault((pgx + ox, pgy + oy), set()).add(net_name)

            segs, vias = _simplify_grid_path(
                grid_path,
                gx_to_x,
                gy_to_y,
                net_name,
                net_trace_w,
                via_size_mm,
                via_drill_mm,
                layers=astar_layers,
            )
            src_xy = [round(float(src_pad["x"]), 4), round(float(src_pad["y"]), 4)]
            dst_xy = [round(float(dst_pad["x"]), 4), round(float(dst_pad["y"]), 4)]
            s0_xy = [gx_to_x(grid_path[0][1]), gy_to_y(grid_path[0][2])]
            d0_xy = [gx_to_x(grid_path[-1][1]), gy_to_y(grid_path[-1][2])]
            src_lyr_name = astar_layers[grid_path[0][0]]
            dst_lyr_name = astar_layers[grid_path[-1][0]]
            src_pad_w = min(float(src_pad.get("size_x", net_trace_w)), float(src_pad.get("size_y", net_trace_w)))
            dst_pad_w = min(float(dst_pad.get("size_x", net_trace_w)), float(dst_pad.get("size_y", net_trace_w)))
            src_neck_w = round(max(0.2, min(net_trace_w, src_pad_w * 0.85)), 3) if (auto_neckdown and net_trace_w > src_pad_w * 0.9) else net_trace_w
            dst_neck_w = round(max(0.2, min(net_trace_w, dst_pad_w * 0.85)), 3) if (auto_neckdown and net_trace_w > dst_pad_w * 0.9) else net_trace_w
            if math.hypot(src_xy[0] - s0_xy[0], src_xy[1] - s0_xy[1]) > 0.01:
                segs.insert(0, {"start": src_xy, "end": s0_xy, "width": src_neck_w, "layer": src_lyr_name, "net": net_name})
            elif segs and auto_neckdown and net_trace_w > src_pad_w * 0.9:
                segs[0]["width"] = src_neck_w
            if math.hypot(dst_xy[0] - d0_xy[0], dst_xy[1] - d0_xy[1]) > 0.01:
                segs.append({"start": d0_xy, "end": dst_xy, "width": dst_neck_w, "layer": dst_lyr_name, "net": net_name})
            elif segs and auto_neckdown and net_trace_w > dst_pad_w * 0.9:
                segs[-1]["width"] = dst_neck_w
            all_new_segments.extend(segs)
            all_new_vias.extend(vias)
            routed_connections.append(
                {
                    "net": net_name,
                    "from": f"{src_pad['reference']}.{src_pad['pad_number']}",
                    "to": f"{dst_pad['reference']}.{dst_pad['pad_number']}",
                    "segments": len(segs),
                    "vias": len(vias),
                }
            )

    write_res = edit_pcb_traces(
        pcb_path=str(source),
        add_segments=all_new_segments,
        add_vias=all_new_vias,
        output_path=output_path,
    )
    return {
        "status": write_res["status"],
        "router_used": router_used,
        **({"fallback_reason": fallback_reason} if fallback_reason else {}),
        "source_pcb": str(source),
        "saved_path": write_res["saved_path"],
        "routed_count": len(routed_connections),
        "failed_count": len(failed_connections),
        "routed_connections": routed_connections,
        "failed_connections": failed_connections,
        "added_segments": write_res["added_segments"],
        "added_vias": write_res["added_vias"],
        "lock_files": write_res["lock_files"],
    }


def edit_pcb_zones(
    pcb_path: str,
    add_copper: list[dict[str, Any]] | None = None,
    add_keepout: list[dict[str, Any]] | None = None,
    remove_filter: dict[str, Any] | None = None,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Add or remove KiCad 10 copper pour zones (`priority`, `solid`/`thermal`) and `keepout` rule areas."""
    source, dest, lock_info = _resolve_target_and_output(pcb_path, output_path, suffix="_zones")
    text = source.read_text(encoding="utf-8")
    name_to_id, id_to_name, uses_int_ids = _parse_net_map(text)

    removed_zones = 0
    if remove_filter:
        rm_net = remove_filter.get("net")
        rm_layer = remove_filter.get("layer")
        rm_name = remove_filter.get("name")
        rm_keepout_only = bool(remove_filter.get("keepout_only", False))
        rm_all = bool(remove_filter.get("all", False))
        blocks = _extract_top_level_blocks(text, {"zone"})
        kept: list[str] = []
        last = 0
        for s_i, e_i, _tag, blk in blocks:
            match = rm_all
            if not match:
                is_ko = "(keepout" in blk
                if rm_keepout_only and not is_ko:
                    match = False
                else:
                    ok = True
                    if rm_net is not None:
                        m_zn = re.search(r'\(net_name\s+"([^"]*)"\)', blk)
                        ok = ok and bool(m_zn and m_zn.group(1) == str(rm_net))
                    if rm_layer is not None:
                        ok = ok and (f'"{rm_layer}"' in blk)
                    if rm_name is not None:
                        ok = ok and (f'(name "{rm_name}")' in blk)
                    match = ok and (rm_net is not None or rm_layer is not None or rm_name is not None or rm_keepout_only)
            if match:
                kept.append(text[last:s_i].rstrip("\t"))
                if kept[-1].endswith("\n"):
                    kept[-1] = kept[-1][:-1]
                last = e_i
                removed_zones += 1
        kept.append(text[last:])
        text = "".join(kept)

    fallback_bbox = pcb_inspector._extract_board_bbox(pcb_inspector._parse_sexpr(text))
    new_blocks: list[str] = []
    added_copper = 0
    for zspec in add_copper or []:
        znet = str(zspec.get("net", "GND"))
        if znet not in name_to_id and not uses_int_ids:
            new_id = max(id_to_name, default=0) + 1
            name_to_id[znet] = new_id
            id_to_name[new_id] = znet
        zid = _resolve_net_id(znet, name_to_id, id_to_name)
        new_blocks.append(_format_zone(zspec, zid, id_to_name[zid], fallback_bbox=fallback_bbox))
        added_copper += 1

    added_keepout = 0
    for kspec in add_keepout or []:
        spec = dict(kspec)
        spec["kind"] = "keepout"
        new_blocks.append(_format_keepout_zone(spec, fallback_bbox=fallback_bbox))
        added_keepout += 1

    final_text = _insert_before_board_end(text, new_blocks)
    write_meta = _safe_write_pcb(text, dest, final_text, dry_run=dry_run)
    return {
        "status": "dry_run" if dry_run else ("ok" if dest == source else "ok_staged"),
        "source_pcb": str(source),
        "saved_path": str(dest),
        "modified_in_place": (not dry_run) and (dest == source),
        "backup_path": write_meta.get("backup_path"),
        **({"diff_summary": write_meta["diff_summary"]} if dry_run else {}),
        "removed_zones": removed_zones,
        "added_copper_zones": added_copper,
        "added_keepout_zones": added_keepout,
        "lock_files": lock_info.get("lock_files", []),
    }


def add_via_stitching(
    pcb_path: str,
    net: str = "GND",
    mode: str = "grid",
    spacing_mm: float = 3.0,
    edge_inset_mm: float = 1.5,
    clearance_mm: float = 0.35,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    target_ref: str = "",
    target_pad: str = "",
    area_bbox: dict[str, float] | None = None,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate collision-checked GND stitching vias (`grid` or `perimeter`, cutout/keepout/DRU-safe) or QFN/LDO `thermal_pad` via arrays."""
    try:
        import electrical_editor
        import spatial_index
        from core.rule_engine import _extract_keepout_zones, _point_in_polygon
    except ImportError:
        from . import electrical_editor, spatial_index
        from .core.rule_engine import _extract_keepout_zones, _point_in_polygon

    resolved, tree = pcb_inspector._parse_pcb_file(pcb_path)
    net_map = pcb_inspector._extract_net_map(tree)
    _, all_pads = pcb_inspector._parse_footprints_and_pads(tree, net_map)
    segments = pcb_inspector._extract_segments(tree, net_map)
    existing_vias = pcb_inspector._extract_vias(tree, net_map)
    keepouts = _extract_keepout_zones(tree)
    sidx_stitch = spatial_index.BoardSpatialIndex(str(resolved))
    all_stitch_nets = {str(p.get("net", "")) for p in all_pads if p.get("net")} | {str(s.get("net", "")) for s in segments if s.get("net")}
    pro_stitch = electrical_editor.resolve_netclasses_from_pro(str(resolved), all_stitch_nets)
    dru_stitch = {k: float(v.get("clearance", 0.0)) for k, v in pro_stitch.items()}
    board_bbox = pcb_inspector._extract_board_bbox(tree)
    if not board_bbox:
        return {"status": "error", "error": "Board has no Edge.Cuts outline for via stitching."}

    via_r = via_size_mm * 0.5
    norm_mode = mode.strip().lower()
    candidates: list[tuple[float, float]] = []

    if norm_mode == "thermal_pad":
        pad_match = None
        for p in all_pads:
            if target_ref and p["reference"] != target_ref:
                continue
            if target_pad and str(p["pad_number"]) != str(target_pad):
                continue
            if not target_pad and max(float(p["size_x"]), float(p["size_y"])) < 1.8:
                continue
            pad_match = p
            break
        if pad_match is None:
            return {"status": "error", "error": f"No thermal pad found for ref='{target_ref}', pad='{target_pad}'."}
        if min(float(pad_match["size_x"]), float(pad_match["size_y"])) < via_size_mm + 0.2:
            return {"status": "error", "error": f"Thermal pad '{pad_match['reference']}.{pad_match['pad_number']}' is smaller than via_size_mm + 0.2 mm."}
        if pad_match.get("net"):
            net = str(pad_match["net"])
        px, py = float(pad_match["x"]), float(pad_match["y"])
        hw = max(0.0, float(pad_match["size_x"]) * 0.5 - via_r - 0.15)
        hh = max(0.0, float(pad_match["size_y"]) * 0.5 - via_r - 0.15)
        pitch = max(via_size_mm + 0.35, min(spacing_mm, 1.5))
        cols = max(1, int(math.floor((2 * hw) / pitch)) + 1)
        rows = max(1, int(math.floor((2 * hh) / pitch)) + 1)
        x0 = px - (cols - 1) * pitch * 0.5
        y0 = py - (rows - 1) * pitch * 0.5
        for r_i in range(rows):
            for c_i in range(cols):
                candidates.append((round(x0 + c_i * pitch, 3), round(y0 + r_i * pitch, 3)))
    else:
        bx = area_bbox or {
            "min_x": float(board_bbox["min_x"]) + edge_inset_mm,
            "min_y": float(board_bbox["min_y"]) + edge_inset_mm,
            "max_x": float(board_bbox["max_x"]) - edge_inset_mm,
            "max_y": float(board_bbox["max_y"]) - edge_inset_mm,
        }
        x0, y0, x1, y1 = float(bx["min_x"]), float(bx["min_y"]), float(bx["max_x"]), float(bx["max_y"])
        step = max(1.0, float(spacing_mm))
        if norm_mode == "perimeter":
            xs = [round(x0 + i * step, 3) for i in range(max(1, int((x1 - x0) / step) + 1))]
            ys = [round(y0 + i * step, 3) for i in range(max(1, int((y1 - y0) / step) + 1))]
            for x in xs:
                candidates.append((x, round(y0, 3)))
                candidates.append((x, round(y1, 3)))
            for y in ys[1:-1]:
                candidates.append((round(x0, 3), y))
                candidates.append((round(x1, 3), y))
        else:
            nx = max(1, int((x1 - x0) / step) + 1)
            ny = max(1, int((y1 - y0) / step) + 1)
            for ix in range(nx):
                for iy in range(ny):
                    candidates.append((round(x0 + ix * step, 3), round(y0 + iy * step, 3)))

    def _is_clear(vx: float, vy: float) -> bool:
        if norm_mode != "thermal_pad":
            if not sidx_stitch.point_inside_board(vx, vy, margin_mm=max(0.8, min(edge_inset_mm, 1.2))):
                return False
        for ko in keepouts:
            if (ko["flags"].get("vias") or ko["flags"].get("copperpour")) and _point_in_polygon(vx, vy, ko["polygon"]):
                return False
        for ev in existing_vias:
            ev_net = str(ev.get("net", ""))
            req_c = max(clearance_mm, dru_stitch.get(ev_net, 0.0) + 0.05) if ev_net != net else clearance_mm
            min_d = via_r + float(ev.get("size", 0.6)) * 0.5 + req_c
            if math.hypot(vx - float(ev["x"]), vy - float(ev["y"])) < min_d:
                return False
        for seg in segments:
            snet = str(seg.get("net", ""))
            if snet == net:
                continue
            req_c = max(clearance_mm, dru_stitch.get(snet, 0.0) + 0.05)
            min_d = via_r + float(seg.get("width", 0.25)) * 0.5 + req_c
            if _point_to_seg_dist(vx, vy, float(seg["x1"]), float(seg["y1"]), float(seg["x2"]), float(seg["y2"])) < min_d:
                return False
        for pad in all_pads:
            pnet = str(pad.get("net", ""))
            if norm_mode == "thermal_pad" and pnet == net:
                continue
            req_c = max(clearance_mm, dru_stitch.get(pnet, 0.0) + 0.05) if pnet != net else clearance_mm
            pr = max(float(pad.get("size_x", 1.0)), float(pad.get("size_y", 1.0))) * 0.5
            min_d = via_r + pr + req_c
            if math.hypot(vx - float(pad["x"]), vy - float(pad["y"])) < min_d:
                return False
        return True

    vias_to_add: list[dict[str, Any]] = []
    placed_pts: list[tuple[float, float]] = []
    for vx, vy in candidates:
        if any(math.hypot(vx - px, vy - py) < via_size_mm + clearance_mm for px, py in placed_pts):
            continue
        if _is_clear(vx, vy):
            placed_pts.append((vx, vy))
            vias_to_add.append({
                "at": [vx, vy],
                "size": via_size_mm,
                "drill": via_drill_mm,
                "layers": ["F.Cu", "B.Cu"],
                "net": net,
            })

    if not vias_to_add:
        return {
            "status": "ok",
            "mode": norm_mode,
            "net": net,
            "added_vias": 0,
            "candidates_tested": len(candidates),
            "saved_path": str(resolved),
        }

    res = edit_pcb_traces(
        pcb_path=str(resolved),
        add_vias=vias_to_add,
        output_path=output_path,
        dry_run=dry_run,
    )
    res["mode"] = norm_mode
    res["net"] = net
    res["candidates_tested"] = len(candidates)
    return res


def route_differential_pair(
    pcb_path: str,
    net_p: str,
    net_n: str,
    waypoints: list[list[float]],
    width_mm: float = 0.20,
    gap_mm: float = 0.18,
    layer: str = "F.Cu",
    match_length_mm: float | None = None,
    clearance_mm: float = 0.20,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Route a coupled differential pair along centerline `waypoints` with optional 45-deg trombone length matching and collision check."""
    if len(waypoints) < 2:
        return {"status": "error", "error": "route_differential_pair requires at least 2 centerline waypoints."}

    try:
        import spatial_index
    except ImportError:
        from . import spatial_index

    half_pitch = (float(width_mm) + float(gap_mm)) * 0.5
    pts = [(float(w[0]), float(w[1])) for w in waypoints]

    def _offset_poly(sign: float) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        n = len(pts)
        for i in range(n):
            if i == 0:
                dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
                L = math.hypot(dx, dy) or 1.0
                nx, ny = -dy / L, dx / L
                out.append((round(pts[0][0] + sign * half_pitch * nx, 4), round(pts[0][1] + sign * half_pitch * ny, 4)))
            elif i == n - 1:
                dx, dy = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]
                L = math.hypot(dx, dy) or 1.0
                nx, ny = -dy / L, dx / L
                out.append((round(pts[-1][0] + sign * half_pitch * nx, 4), round(pts[-1][1] + sign * half_pitch * ny, 4)))
            else:
                d1x, d1y = pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]
                d2x, d2y = pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]
                L1, L2 = math.hypot(d1x, d1y) or 1.0, math.hypot(d2x, d2y) or 1.0
                n1x, n1y = -d1y / L1, d1x / L1
                n2x, n2y = -d2y / L2, d2x / L2
                bx, by = n1x + n2x, n1y + n2y
                bL = math.hypot(bx, by)
                if bL < 1e-6:
                    bx, by = n1x, n1y
                    scale = half_pitch
                else:
                    bx, by = bx / bL, by / bL
                    dot = max(0.35, bx * n1x + by * n1y)
                    scale = half_pitch / dot
                out.append((round(pts[i][0] + sign * scale * bx, 4), round(pts[i][1] + sign * scale * by, 4)))
        return out

    def _poly_len(poly: list[tuple[float, float]]) -> float:
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(poly, poly[1:]))

    def _add_trombone(poly: list[tuple[float, float]], delta_mm: float, sign: float) -> list[tuple[float, float]]:
        """Insert a 45-degree trombone bump on the longest segment to add `delta_mm` length."""
        if delta_mm <= 0.05 or len(poly) < 2:
            return poly
        best_i = max(range(len(poly) - 1), key=lambda i: math.hypot(poly[i + 1][0] - poly[i][0], poly[i + 1][1] - poly[i][1]))
        ax, ay = poly[best_i]
        bx, by = poly[best_i + 1]
        L = math.hypot(bx - ax, by - ay)
        if L < 2.0:
            return poly
        ux, uy = (bx - ax) / L, (by - ay) / L
        nx, ny = -uy * sign, ux * sign
        # Exact 45-deg trapezoidal bump (chamfer == h) adds 2*h*(sqrt(2)-1) length
        h = min(delta_mm / (2.0 * (math.sqrt(2.0) - 1.0)), L * 0.35)
        chamfer = h
        flat = max(0.3, min(L * 0.25, L - 2.0 * chamfer - 0.4))
        if h <= 0.02 or 2.0 * chamfer + flat >= L - 0.2:
            return poly
        mid = L * 0.5
        s0 = mid - flat * 0.5 - chamfer
        s1 = mid - flat * 0.5
        s2 = mid + flat * 0.5
        s3 = mid + flat * 0.5 + chamfer
        bump = [
            (round(ax + ux * s0, 4), round(ay + uy * s0, 4)),
            (round(ax + ux * s1 + nx * h, 4), round(ay + uy * s1 + ny * h, 4)),
            (round(ax + ux * s2 + nx * h, 4), round(ay + uy * s2 + ny * h, 4)),
            (round(ax + ux * s3, 4), round(ay + uy * s3, 4)),
        ]
        return poly[: best_i + 1] + bump + poly[best_i + 1 :]

    p_pts = _offset_poly(+1.0)
    n_pts = _offset_poly(-1.0)
    len_p = _poly_len(p_pts)
    len_n = _poly_len(n_pts)

    # Equalize intra-pair skew automatically when `match_length_mm` is set (or equalize shorter leg to longer leg)
    if match_length_mm is not None:
        target_len = max(float(match_length_mm), len_p, len_n)
        if target_len - len_p > 0.05:
            p_pts = _add_trombone(p_pts, target_len - len_p, +1.0)
        if target_len - len_n > 0.05:
            n_pts = _add_trombone(n_pts, target_len - len_n, -1.0)
        len_p, len_n = _poly_len(p_pts), _poly_len(n_pts)

    # Collision check via BoardSpatialIndex
    collisions: list[dict[str, Any]] = []
    try:
        sidx = spatial_index.BoardSpatialIndex(pcb_path)
        for net_cur, poly_cur in ((net_p, p_pts), (net_n, n_pts)):
            for (x1, y1), (x2, y2) in zip(poly_cur, poly_cur[1:]):
                for frac in (0.2, 0.5, 0.8):
                    sx_c = x1 + (x2 - x1) * frac
                    sy_c = y1 + (y2 - y1) * frac
                    if not sidx.point_inside_board(sx_c, sy_c, margin_mm=width_mm * 0.5 + 0.2):
                        collisions.append({"net": net_cur, "kind": "outside_board_or_cutout", "at": [round(sx_c, 3), round(sy_c, 3)]})
                        break
                    obs = sidx.nearest_obstacles(sx_c, sy_c, layer=layer, exclude_net=net_cur, radius_mm=width_mm * 0.5 + clearance_mm, limit=2)
                    hit_obs = False
                    for ob in obs:
                        if ob.get("net") in (net_p, net_n):
                            continue
                        if ob["dist_mm"] < width_mm * 0.5 + clearance_mm:
                            collisions.append({"net": net_cur, "obstacle": ob})
                            hit_obs = True
                    if hit_obs:
                        break
    except Exception:
        pass

    segs: list[dict[str, Any]] = []
    for (x1, y1), (x2, y2) in zip(p_pts, p_pts[1:]):
        segs.append({"start": [x1, y1], "end": [x2, y2], "width": width_mm, "layer": layer, "net": net_p})
    for (x1, y1), (x2, y2) in zip(n_pts, n_pts[1:]):
        segs.append({"start": [x1, y1], "end": [x2, y2], "width": width_mm, "layer": layer, "net": net_n})

    res = edit_pcb_traces(
        pcb_path=pcb_path,
        add_segments=segs,
        output_path=output_path,
        dry_run=dry_run,
    )
    res["net_p"] = net_p
    res["net_n"] = net_n
    res["length_p_mm"] = round(len_p, 3)
    res["length_n_mm"] = round(len_n, 3)
    res["skew_mm"] = round(abs(len_p - len_n), 3)
    res["width_mm"] = width_mm
    res["gap_mm"] = gap_mm
    res["collision_warnings"] = collisions[:10]
    return res
