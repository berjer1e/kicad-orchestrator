"""Vision-in-the-Loop region cropper: zoomed SVG `viewBox` (zero-dependency) and optional Pillow PNG crops."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

try:
    import pcb_inspector
except ImportError:
    from . import pcb_inspector


def _resolve_crop_box(
    pcb_path: str,
    ref: str = "",
    center_mm: list[float] | None = None,
    bbox: dict[str, float] | None = None,
    size_mm: float = 20.0,
) -> tuple[float, float, float, float]:
    """Resolve target crop window `(min_x, min_y, max_x, max_y)` in board millimeters."""
    if bbox and all(k in bbox for k in ("min_x", "min_y", "max_x", "max_y")):
        return (float(bbox["min_x"]), float(bbox["min_y"]), float(bbox["max_x"]), float(bbox["max_y"]))
    if center_mm and len(center_mm) >= 2:
        half = max(2.0, float(size_mm) * 0.5)
        cx, cy = float(center_mm[0]), float(center_mm[1])
        return (cx - half, cy - half, cx + half, cy + half)
    if ref:
        layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
        for fp in layout.get("footprints") or []:
            if str(fp.get("reference", "")) == ref and fp.get("bbox"):
                b = fp["bbox"]
                cx = (float(b["min_x"]) + float(b["max_x"])) * 0.5
                cy = (float(b["min_y"]) + float(b["max_y"])) * 0.5
                half = max(
                    float(size_mm) * 0.5,
                    (float(b["max_x"]) - float(b["min_x"])) * 0.5 + 4.0,
                    (float(b["max_y"]) - float(b["min_y"])) * 0.5 + 4.0,
                )
                return (cx - half, cy - half, cx + half, cy + half)
        raise ValueError(f"Footprint '{ref}' not found on PCB for region crop.")
    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    bb = layout.get("board_bbox") or {"min_x": 0.0, "min_y": 0.0, "max_x": 100.0, "max_y": 80.0}
    return (float(bb["min_x"]), float(bb["min_y"]), float(bb["max_x"]), float(bb["max_y"]))


def _crop_svg_viewbox(
    svg_text: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    grid_mm: float = 2.0,
    drc_markers: list[dict[str, Any]] | None = None,
) -> str:
    """Rewrite `<svg viewBox=...>` to `[x0..x1, y0..y1]` mm and overlay optional mm grid + red DRC markers."""
    import math

    w = max(1.0, round(x1 - x0, 4))
    h = max(1.0, round(y1 - y0, 4))
    vb_new = f'viewBox="{round(x0, 4):g} {round(y0, 4):g} {w:g} {h:g}"'
    updated = re.sub(r'viewBox="[^"]+"', vb_new, svg_text, count=1)
    updated = re.sub(r'(<svg\b[^>]*?)\bwidth="[^"]+"', rf'\1width="{w:g}mm"', updated, count=1)
    updated = re.sub(r'(<svg\b[^>]*?)\bheight="[^"]+"', rf'\1height="{h:g}mm"', updated, count=1)

    overlay: list[str] = ['<g id="mcp_qa_overlay" fill="none">']
    if grid_mm and grid_mm > 0.0:
        step = max(0.5, float(grid_mm))
        gx = math.ceil(x0 / step) * step
        while gx <= x1 + 1e-6:
            overlay.append(
                f'<line x1="{gx:.3f}" y1="{y0:.3f}" x2="{gx:.3f}" y2="{y1:.3f}" '
                f'stroke="#60a5fa" stroke-opacity="0.28" stroke-width="0.06"/>'
            )
            overlay.append(
                f'<text x="{gx + 0.15:.3f}" y="{y0 + 0.85:.3f}" fill="#3b82f6" '
                f'font-size="0.65" font-family="monospace">{gx:g}</text>'
            )
            gx += step
        gy = math.ceil(y0 / step) * step
        while gy <= y1 + 1e-6:
            overlay.append(
                f'<line x1="{x0:.3f}" y1="{gy:.3f}" x2="{x1:.3f}" y2="{gy:.3f}" '
                f'stroke="#60a5fa" stroke-opacity="0.28" stroke-width="0.06"/>'
            )
            overlay.append(
                f'<text x="{x0 + 0.15:.3f}" y="{gy - 0.15:.3f}" fill="#3b82f6" '
                f'font-size="0.65" font-family="monospace">{gy:g}</text>'
            )
            gy += step

    drawn_markers = 0
    for m_idx, marker in enumerate(drc_markers or []):
        if not isinstance(marker, dict):
            continue
        pos_d = marker.get("pos") if isinstance(marker.get("pos"), dict) else {}
        mx = marker.get("x", pos_d.get("x"))
        my = marker.get("y", pos_d.get("y"))
        if mx is None or my is None:
            continue
        mx_f, my_f = float(mx), float(my)
        if not (x0 - 1.0 <= mx_f <= x1 + 1.0 and y0 - 1.0 <= my_f <= y1 + 1.0):
            continue
        import html as _html

        lbl = _html.escape(str(marker.get("label", marker.get("type", f"E{m_idx + 1}")))[:18])
        overlay.append(
            f'<circle cx="{mx_f:.3f}" cy="{my_f:.3f}" r="0.6" stroke="#ef4444" stroke-width="0.14"/>'
            f'<line x1="{mx_f - 0.9:.3f}" y1="{my_f:.3f}" x2="{mx_f + 0.9:.3f}" y2="{my_f:.3f}" stroke="#ef4444" stroke-width="0.1"/>'
            f'<line x1="{mx_f:.3f}" y1="{my_f - 0.9:.3f}" x2="{mx_f:.3f}" y2="{my_f + 0.9:.3f}" stroke="#ef4444" stroke-width="0.1"/>'
            f'<text x="{mx_f + 0.75:.3f}" y="{my_f - 0.25:.3f}" fill="#ef4444" font-size="0.7" font-family="monospace">{lbl}</text>'
        )
        drawn_markers += 1
    overlay.append("</g>")

    if len(overlay) > 2:
        close_idx = updated.rfind("</svg>")
        if close_idx != -1:
            updated = updated[:close_idx] + "\n" + "\n".join(overlay) + "\n" + updated[close_idx:]
    return updated, drawn_markers


def export_cropped_region(
    pcb_path: str,
    output_path: str,
    ref: str = "",
    center_mm: list[float] | None = None,
    bbox: dict[str, float] | None = None,
    size_mm: float = 20.0,
    layers: list[str] | None = None,
    fmt: str = "svg",
    side: str = "top",
    grid_mm: float = 2.0,
    drc_markers: list[dict[str, Any]] | None = None,
    cli: Any | None = None,
) -> dict[str, Any]:
    """Export a zoomed PCB inspection crop (vector `svg` or Pillow-cropped 3D `png`) with mm grid and optional DRC markers."""
    if not str(output_path or "").strip():
        return {"status": "error", "error": "output_path is required for export_cropped_region."}
    if cli is None:
        try:
            from cli_wrapper import KiCadCLI
        except ImportError:
            from .cli_wrapper import KiCadCLI
        cli = KiCadCLI()

    x0, y0, x1, y1 = _resolve_crop_box(pcb_path, ref=ref, center_mm=center_mm, bbox=bbox, size_mm=size_mm)
    dest = Path(output_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    norm_fmt = fmt.strip().lower()

    if norm_fmt == "png":
        try:
            from PIL import Image, ImageDraw  # type: ignore

            layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
            bb = layout.get("board_bbox")
            if bb and float(bb["max_x"]) > float(bb["min_x"]) and float(bb["max_y"]) > float(bb["min_y"]):
                with tempfile.TemporaryDirectory(prefix="kicad_crop_png_") as tmp:
                    full_png = Path(tmp) / "full.png"
                    rend = cli.export_pcb_render(
                        pcb_path=pcb_path,
                        output_path=str(full_png),
                        width=2000,
                        height=1500,
                        side=side,
                        quality="basic",
                        refill_zones=True,
                    )
                    if rend.get("status") == "ok" and full_png.is_file():
                        im = Image.open(full_png).convert("RGBA")
                        iw, ih = im.size
                        bw = float(bb["max_x"]) - float(bb["min_x"])
                        bh = float(bb["max_y"]) - float(bb["min_y"])
                        # Aspect-aware board projection inside 2000x1500 render canvas
                        scale_px = min((iw * 0.84) / bw, (ih * 0.84) / bh)
                        off_x = (iw - bw * scale_px) * 0.5
                        off_y = (ih - bh * scale_px) * 0.5
                        is_bottom = side.strip().lower() == "bottom"
                        if is_bottom:
                            rx0 = float(bb["max_x"]) - x1
                            rx1 = float(bb["max_x"]) - x0
                        else:
                            rx0 = x0 - float(bb["min_x"])
                            rx1 = x1 - float(bb["min_x"])
                        px0 = max(0, min(iw - 32, int(off_x + rx0 * scale_px)))
                        px1 = max(px0 + 32, min(iw, int(off_x + rx1 * scale_px)))
                        py0 = max(0, min(ih - 32, int(off_y + (y0 - float(bb["min_y"])) * scale_px)))
                        py1 = max(py0 + 32, min(ih, int(off_y + (y1 - float(bb["min_y"])) * scale_px)))
                        cropped = im.crop((px0, py0, px1, py1))
                        cw, ch = cropped.size
                        draw = ImageDraw.Draw(cropped)
                        if grid_mm and grid_mm > 0.0:
                            step = max(0.5, float(grid_mm))
                            gx = math.ceil(x0 / step) * step
                            while gx <= x1 + 1e-6:
                                frac = ((x1 - gx) if is_bottom else (gx - x0)) / max(1e-6, x1 - x0)
                                px_g = int(frac * cw)
                                draw.line((px_g, 0, px_g, ch), fill=(96, 165, 250, 90), width=1)
                                gx += step
                            gy = math.ceil(y0 / step) * step
                            while gy <= y1 + 1e-6:
                                py_g = int((gy - y0) / max(1e-6, y1 - y0) * ch)
                                draw.line((0, py_g, cw, py_g), fill=(96, 165, 250, 90), width=1)
                                gy += step
                        drawn_png = 0
                        for m_idx, marker in enumerate(drc_markers or []):
                            if not isinstance(marker, dict):
                                continue
                            pos_d = marker.get("pos") if isinstance(marker.get("pos"), dict) else {}
                            mx = marker.get("x", pos_d.get("x"))
                            my = marker.get("y", pos_d.get("y"))
                            if mx is None or my is None:
                                continue
                            mx_f, my_f = float(mx), float(my)
                            if x0 <= mx_f <= x1 and y0 <= my_f <= y1:
                                frac_x = ((x1 - mx_f) if is_bottom else (mx_f - x0)) / max(1e-6, x1 - x0)
                                px = int(frac_x * cw)
                                py = int((my_f - y0) / max(1e-6, y1 - y0) * ch)
                                draw.ellipse((px - 10, py - 10, px + 10, py + 10), outline=(239, 68, 68, 255), width=3)
                                draw.line((px - 14, py, px + 14, py), fill=(239, 68, 68, 255), width=2)
                                draw.line((px, py - 14, px, py + 14), fill=(239, 68, 68, 255), width=2)
                                lbl = str(marker.get("label", marker.get("type", f"E{m_idx + 1}")))[:18]
                                draw.text((min(cw - 40, px + 12), max(2, py - 12)), lbl, fill=(239, 68, 68, 255))
                                drawn_png += 1
                        cropped.convert("RGB").save(dest)
                        return {
                            "status": "ok",
                            "format": "png",
                            "output_path": str(dest),
                            "crop_mm": {"min_x": round(x0, 3), "min_y": round(y0, 3), "max_x": round(x1, 3), "max_y": round(y1, 3)},
                            "pixels": list(cropped.size),
                            "grid_mm": grid_mm,
                            "markers_drawn": drawn_png,
                        }
        except ImportError:
            pass
        dest = dest.with_suffix(".svg")

    with tempfile.TemporaryDirectory(prefix="kicad_crop_svg_") as tmp:
        raw_svg = Path(tmp) / "full.svg"
        exp = cli.export_pcb_svg(
            pcb_path=pcb_path,
            output_path=str(raw_svg),
            layers=layers or ["F.Cu", "B.Cu", "F.SilkS", "F.CrtYd", "Edge.Cuts"],
            refill_zones=True,
        )
        if exp.get("status") != "ok" or not raw_svg.is_file():
            return {"status": "error", "error": f"Failed to export base SVG for crop: {exp}"}
        cropped_svg, drawn_svg = _crop_svg_viewbox(
            raw_svg.read_text(encoding="utf-8", errors="replace"),
            x0, y0, x1, y1,
            grid_mm=grid_mm,
            drc_markers=drc_markers,
        )
        dest.write_text(cropped_svg, encoding="utf-8")

    return {
        "status": "ok",
        "format": "svg",
        "output_path": str(dest),
        "crop_mm": {"min_x": round(x0, 3), "min_y": round(y0, 3), "max_x": round(x1, 3), "max_y": round(y1, 3)},
        "grid_mm": grid_mm,
        "markers_drawn": drawn_svg,
    }
