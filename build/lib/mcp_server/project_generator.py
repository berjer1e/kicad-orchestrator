"""Small, deterministic KiCad 10 project bootstrapper supporting 2-layer and 4-layer stackups."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any


def _uid() -> str:
    """Return a new UUID4 string for KiCad S-expression nodes."""
    return str(uuid.uuid4())


def create_kicad_project(
    project_dir: str,
    project_name: str = "LED_Controller",
    width_mm: float = 100.0,
    height_mm: float = 80.0,
    board_thickness_mm: float = 1.6,
    overwrite: bool = False,
    layers: int = 2,
) -> dict[str, Any]:
    """Create a minimal KiCad 10 project with full technical layers and a 2-layer or 4-layer copper stackup."""
    if width_mm <= 0 or height_mm <= 0:
        return {"status": "error", "error": "Board dimensions must be positive."}
    if layers not in (2, 4):
        return {"status": "error", "error": "Supported copper layer counts are 2 or 4."}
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

    inner_layers = (
        '    (1 "In1.Cu" power)\n    (2 "In2.Cu" power)\n'
        if layers == 4
        else ""
    )
    stackup_body = (
        '      (layer "F.SilkS" (type "Top Silk Screen"))\n'
        '      (layer "F.Paste" (type "Top Solder Paste"))\n'
        '      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))\n'
        '      (layer "F.Cu" (type "copper") (thickness 0.035))\n'
        + (
            '      (layer "dielectric 1" (type "prepreg") (thickness 0.21) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))\n'
            '      (layer "In1.Cu" (type "copper") (thickness 0.0175))\n'
            f'      (layer "dielectric 2" (type "core") (thickness {max(0.2, round(board_thickness_mm - 0.545, 3)):g}) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))\n'
            '      (layer "In2.Cu" (type "copper") (thickness 0.0175))\n'
            '      (layer "dielectric 3" (type "prepreg") (thickness 0.21) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))\n'
            if layers == 4
            else f'      (layer "dielectric 1" (type "core") (thickness {max(0.2, round(board_thickness_mm - 0.09, 3)):g}) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))\n'
        )
        + '      (layer "B.Cu" (type "copper") (thickness 0.035))\n'
        '      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))\n'
        '      (layer "B.Paste" (type "Bottom Solder Paste"))\n'
        '      (layer "B.SilkS" (type "Bottom Silk Screen"))\n'
    )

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
        f'      (copper_finish "None")\n'
        f"      (dielectric_constraints no)\n"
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
                "rules": {"min_track_width": 0.15 if layers == 4 else 0.2},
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
        },
    }
