"""Small, deterministic KiCad 10 project bootstrapper supporting 2-, 4-, and 6-layer fab stackups."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

try:
    from core.models import STACKUP_PRESETS, StackupSpec
except ImportError:
    from .core.models import STACKUP_PRESETS, StackupSpec


def _uid() -> str:
    """Return a new UUID4 string for KiCad S-expression nodes."""
    return str(uuid.uuid4())


def _build_stackup_sexpr(layers: int, thickness_mm: float, spec: StackupSpec | None) -> tuple[str, str]:
    """Build `(layers ...)` inner copper lines and `(stackup ...)` body for 2, 4, or 6 copper layers."""
    outer_cu = spec.outer_copper_mm if spec else 0.035
    inner_cu = spec.inner_copper_mm if spec else 0.0175
    pp_t = spec.prepreg_thickness_mm if spec else 0.21
    pp_er = spec.prepreg_er if spec else 4.5
    core_er = spec.core_er if spec else 4.5
    lt = spec.loss_tangent if spec else 0.02
    finish = spec.copper_finish if spec else "None"
    dc = "yes" if (spec and spec.dielectric_constraints) else "no"

    if layers == 2:
        inner_layers = ""
        core_t = max(0.2, round(thickness_mm - 2 * outer_cu - 0.02, 3))
        mid_stack = (
            f'      (layer "dielectric 1" (type "core") (thickness {core_t:g}) '
            f'(material "FR4") (epsilon_r {core_er:g}) (loss_tangent {lt:g}))\n'
        )
    elif layers == 4:
        inner_layers = '    (1 "In1.Cu" power)\n    (2 "In2.Cu" power)\n'
        core_t = max(0.2, round(thickness_mm - 2 * outer_cu - 2 * inner_cu - 2 * pp_t - 0.02, 3))
        mid_stack = (
            f'      (layer "dielectric 1" (type "prepreg") (thickness {pp_t:g}) (material "FR4") (epsilon_r {pp_er:g}) (loss_tangent {lt:g}))\n'
            f'      (layer "In1.Cu" (type "copper") (thickness {inner_cu:g}))\n'
            f'      (layer "dielectric 2" (type "core") (thickness {core_t:g}) (material "FR4") (epsilon_r {core_er:g}) (loss_tangent {lt:g}))\n'
            f'      (layer "In2.Cu" (type "copper") (thickness {inner_cu:g}))\n'
            f'      (layer "dielectric 3" (type "prepreg") (thickness {pp_t:g}) (material "FR4") (epsilon_r {pp_er:g}) (loss_tangent {lt:g}))\n'
        )
    else:
        inner_layers = (
            '    (1 "In1.Cu" power)\n'
            '    (2 "In2.Cu" signal)\n'
            '    (3 "In3.Cu" signal)\n'
            '    (4 "In4.Cu" power)\n'
        )
        core_each = max(0.15, round((thickness_mm - 2 * outer_cu - 4 * inner_cu - 3 * pp_t - 0.02) / 2.0, 3))
        mid_stack = (
            f'      (layer "dielectric 1" (type "prepreg") (thickness {pp_t:g}) (material "FR4") (epsilon_r {pp_er:g}) (loss_tangent {lt:g}))\n'
            f'      (layer "In1.Cu" (type "copper") (thickness {inner_cu:g}))\n'
            f'      (layer "dielectric 2" (type "core") (thickness {core_each:g}) (material "FR4") (epsilon_r {core_er:g}) (loss_tangent {lt:g}))\n'
            f'      (layer "In2.Cu" (type "copper") (thickness {inner_cu:g}))\n'
            f'      (layer "dielectric 3" (type "prepreg") (thickness {pp_t:g}) (material "FR4") (epsilon_r {pp_er:g}) (loss_tangent {lt:g}))\n'
            f'      (layer "In3.Cu" (type "copper") (thickness {inner_cu:g}))\n'
            f'      (layer "dielectric 4" (type "core") (thickness {core_each:g}) (material "FR4") (epsilon_r {core_er:g}) (loss_tangent {lt:g}))\n'
            f'      (layer "In4.Cu" (type "copper") (thickness {inner_cu:g}))\n'
            f'      (layer "dielectric 5" (type "prepreg") (thickness {pp_t:g}) (material "FR4") (epsilon_r {pp_er:g}) (loss_tangent {lt:g}))\n'
        )

    stackup_body = (
        '      (layer "F.SilkS" (type "Top Silk Screen"))\n'
        '      (layer "F.Paste" (type "Top Solder Paste"))\n'
        '      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))\n'
        f'      (layer "F.Cu" (type "copper") (thickness {outer_cu:g}))\n'
        + mid_stack
        + f'      (layer "B.Cu" (type "copper") (thickness {outer_cu:g}))\n'
        + '      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))\n'
        + '      (layer "B.Paste" (type "Bottom Solder Paste"))\n'
        + '      (layer "B.SilkS" (type "Bottom Silk Screen"))\n'
        + f'      (copper_finish "{finish}")\n'
        + f'      (dielectric_constraints {dc})\n'
    )
    return inner_layers, stackup_body


def create_kicad_project(
    project_dir: str,
    project_name: str = "LED_Controller",
    width_mm: float = 100.0,
    height_mm: float = 80.0,
    board_thickness_mm: float = 1.6,
    overwrite: bool = False,
    layers: int = 2,
    stackup_preset: str = "",
) -> dict[str, Any]:
    """Create a KiCad 10 project with full technical layers and a 2-, 4-, or 6-layer copper stackup."""
    if width_mm <= 0 or height_mm <= 0:
        return {"status": "error", "error": "Board dimensions must be positive."}

    spec: StackupSpec | None = None
    if stackup_preset.strip():
        key = stackup_preset.strip().lower()
        if key not in STACKUP_PRESETS:
            return {"status": "error", "error": f"Unknown stackup_preset '{stackup_preset}'. Use: {sorted(STACKUP_PRESETS)}."}
        spec = STACKUP_PRESETS[key]
        layers = spec.layers
        board_thickness_mm = spec.board_thickness_mm

    if layers not in (2, 4, 6):
        return {"status": "error", "error": "Supported copper layer counts are 2, 4, or 6."}

    root = Path(project_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    pcb = root / f"{project_name}.kicad_pcb"
    sch = root / f"{project_name}.kicad_sch"
    pro = root / f"{project_name}.kicad_pro"
    existing = [p for p in (pcb, sch, pro) if p.exists()]
    if existing and not overwrite:
        return {
            "status": "error",
            "error": "Project files already exist; set overwrite=true to replace.",
            "existing_files": [str(p) for p in existing],
        }

    inner_layers, stackup_body = _build_stackup_sexpr(layers, board_thickness_mm, spec)

    pcb_text = (
        f"(kicad_pcb (version 20260206) (generator pcbnew)\n"
        f"  (general (thickness {board_thickness_mm:g}))\n"
        f'  (paper "A4")\n'
        f"  (layers\n"
        f'    (0 "F.Cu" signal)\n'
        f"{inner_layers}"
        f'    (31 "B.Cu" signal)\n'
        f'    (32 "B.Adhes" user "B.Adhesive")\n'
        f'    (33 "F.Adhes" user "F.Adhesive")\n'
        f'    (34 "B.Paste" user)\n'
        f'    (35 "F.Paste" user)\n'
        f'    (36 "B.SilkS" user "B.Silkscreen")\n'
        f'    (37 "F.SilkS" user "F.Silkscreen")\n'
        f'    (38 "B.Mask" user)\n'
        f'    (39 "F.Mask" user)\n'
        f'    (40 "Dwgs.User" user "User.Drawings")\n'
        f'    (41 "Cmts.User" user "User.Comments")\n'
        f'    (44 "Edge.Cuts" user)\n'
        f'    (45 "Margin" user)\n'
        f'    (46 "B.CrtYd" user "B.Courtyard")\n'
        f'    (47 "F.CrtYd" user "F.Courtyard")\n'
        f'    (48 "B.Fab" user)\n'
        f'    (49 "F.Fab" user)\n'
        f"  )\n"
        f"  (setup\n"
        f"    (stackup\n"
        f"{stackup_body}"
        f"    )\n"
        f"    (pad_to_mask_clearance 0)\n"
        f"  )\n"
        f"  (gr_rect (start 0 0) (end {width_mm:g} {height_mm:g})\n"
        f'    (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts")\n'
        f'    (uuid "{_uid()}"))\n'
        f")\n"
    )
    sch_text = (
        f"(kicad_sch\n"
        f"\t(version 20260306)\n"
        f'\t(generator "eeschema")\n'
        f'\t(generator_version "10.0")\n'
        f'\t(uuid "{_uid()}")\n'
        f'\t(paper "A4")\n'
        f"\t(lib_symbols)\n"
        f'\t(sheet_instances (path "/" (page "1")))\n'
        f"\t(embedded_fonts no)\n"
        f")\n"
    )
    pro_data = {
        "board": {
            "design_settings": {
                "board_stackup": {"layer_presets": [], "layers": {}},
                "rules": {"min_track_width": 0.12 if layers >= 6 else (0.15 if layers == 4 else 0.2)},
            }
        },
        "meta": {"filename": f"{project_name}.kicad_pro", "version": 1},
        "net_settings": {},
        "text_variables": {},
    }
    pcb.write_text(pcb_text, encoding="utf-8")
    sch.write_text(sch_text, encoding="utf-8")
    pro.write_text(json.dumps(pro_data, indent=2), encoding="utf-8")
    (root / "sym-lib-table").write_text("(sym_lib_table)\n", encoding="utf-8")
    (root / "fp-lib-table").write_text("(fp_lib_table)\n", encoding="utf-8")
    return {
        "status": "ok",
        "project_dir": str(root),
        "files": [str(pcb), str(sch), str(pro)],
        "board": {
            "width_mm": width_mm,
            "height_mm": height_mm,
            "thickness_mm": board_thickness_mm,
            "layers": layers,
            "stackup_preset": spec.name if spec else None,
        },
    }
