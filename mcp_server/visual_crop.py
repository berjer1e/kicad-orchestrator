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


def _crop_svg_viewbox(svg_text: str, x0: float, y0: float, x1: float, y1: float) -> str:
    """Rewrite `<svg viewBox=... width=... height=...>` to focus cleanly on `[x0, y0, x1-x0, y1-y0]` mm."""
    w = max(1.0, round(x1 - x0, 4))
    h = max(1.0, round(y1 - y0, 4))
    vb_new = f'viewBox="{round(x0, 4):g} {round(y0, 4):g} {w:g} {h:g}"'
    updated = re.sub(r'viewBox="[^"]+"', vb_new, svg_text, count=1)
    updated = re.sub(r'(<svg\b[^>]*?)\bwidth="[^"]+"', rf'\1width="{w:g}mm"', updated, count=1)
    updated = re.sub(r'(<svg\b[^>]*?)\bheight="[^"]+"', rf'\1height="{h:g}mm"', updated, count=1)
    return updated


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
    cli: Any | None = None,
) -> dict[str, Any]:
    """Export a zoomed PCB inspection crop (vector `svg` or Pillow-cropped 3D `png`) for Vision-in-the-Loop QA."""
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
            from PIL import Image  # type: ignore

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
                        im = Image.open(full_png)
                        iw, ih = im.size
                        bw = float(bb["max_x"]) - float(bb["min_x"])
                        bh = float(bb["max_y"]) - float(bb["min_y"])
                        # Map board coordinates proportionally inside rendered image (with ~10% render margin)
                        margin = 0.08
                        u0 = max(0.0, min(1.0, margin + (x0 - float(bb["min_x"])) / bw * (1.0 - 2 * margin)))
                        u1 = max(0.0, min(1.0, margin + (x1 - float(bb["min_x"])) / bw * (1.0 - 2 * margin)))
                        v0 = max(0.0, min(1.0, margin + (y0 - float(bb["min_y"])) / bh * (1.0 - 2 * margin)))
                        v1 = max(0.0, min(1.0, margin + (y1 - float(bb["min_y"])) / bh * (1.0 - 2 * margin)))
                        px0, py0 = int(u0 * iw), int(v0 * ih)
                        px1, py1 = max(px0 + 32, int(u1 * iw)), max(py0 + 32, int(v1 * ih))
                        cropped = im.crop((px0, py0, min(iw, px1), min(ih, py1)))
                        cropped.save(dest)
                        return {
                            "status": "ok",
                            "format": "png",
                            "output_path": str(dest),
                            "crop_mm": {"min_x": round(x0, 3), "min_y": round(y0, 3), "max_x": round(x1, 3), "max_y": round(y1, 3)},
                            "pixels": list(cropped.size),
                        }
        except ImportError:
            # Fall back transparently to lossless SVG crop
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
        cropped_svg = _crop_svg_viewbox(raw_svg.read_text(encoding="utf-8", errors="replace"), x0, y0, x1, y1)
        dest.write_text(cropped_svg, encoding="utf-8")

    return {
        "status": "ok",
        "format": "svg",
        "output_path": str(dest),
        "crop_mm": {"min_x": round(x0, 3), "min_y": round(y0, 3), "max_x": round(x1, 3), "max_y": round(y1, 3)},
    }
