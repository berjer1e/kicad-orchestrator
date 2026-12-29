"""Manufacturing exports for JLCPCB assembly (`bom_jlcpcb.csv` + `cpl_jlcpcb.csv`)."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

try:
    import pcb_inspector
except ImportError:
    from . import pcb_inspector

_LCSC_RE = re.compile(r"\bC\d{4,9}\b")

# Standard KiCad-to-JLCPCB 0-degree orientation offset table (degrees CCW)
_JLCPCB_ROT_RULES: tuple[tuple[str, float], ...] = (
    (r"(?:^|[_:\-])SOT-?23-[56](?:$|[_:\-])", 270.0),
    (r"(?:^|[_:\-])SOT-?23W?(?:$|[_:\-])", 180.0),
    (r"(?:^|[_:\-])SOT-?223(?:$|[_:\-])", 180.0),
    (r"(?:^|[_:\-])SOT-?89(?:$|[_:\-])", 180.0),
    (r"(?:^|[_:\-])(?:[A-Z]*SOIC|[A-Z]*SOP|SSOP|TSSOP|MSOP|HTSSOP|QSOP)", 270.0),
    (r"(?:^|[_:\-])(?:[A-Z]*QFN|[A-Z]*DFN|[A-Z]*QFP)", 270.0),
    (r"(?:^|[_:\-])(?:D_SOD|SOD-?123|SOD-?323|D_SMA|D_SMB|D_SMC|LED_)", 180.0),
    (r"(?:^|[_:\-])USB_C", 180.0),
    (r"(?:^|[_:\-])JST_XH", 0.0),
)

_NON_ASSEMBLY_REF_RE = re.compile(r"^(?:H\d*|MH\d*|FID\d*|TP\d*|LOGO\w*)$", re.IGNORECASE)


def _jlcpcb_rotation_offset(footprint_name: str) -> float:
    """Return JLCPCB Pick-and-Place zero-orientation correction offset (degrees) for a KiCad footprint name."""
    upper = footprint_name.upper()
    for pat, deg in _JLCPCB_ROT_RULES:
        if re.search(pat, upper):
            return deg
    return 0.0


def _extract_fp_properties(fp_node: list[Any]) -> dict[str, str]:
    """Extract `(property "<key>" "<val>" ...)` pairs from a footprint S-expression node."""
    props: dict[str, str] = {}
    for child in pcb_inspector._child_nodes(fp_node, "property"):
        if len(child) >= 3:
            props[str(child[1])] = str(child[2])
    return props


def export_jlcpcb_bom_cpl(
    pcb_path: str,
    output_dir: str,
    project_name: str = "",
    apply_jlcpcb_rotations: bool = True,
) -> dict[str, Any]:
    """Generate JLCPCB-ready `bom_jlcpcb.csv` and `cpl_jlcpcb.csv` directly from a `.kicad_pcb`."""
    pcb = Path(pcb_path).expanduser().resolve()
    if not pcb.is_file():
        return {"status": "error", "error": f"PCB file not found: {pcb}"}

    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"{project_name}_" if project_name else ""
    bom_path = out_dir / f"{prefix}bom_jlcpcb.csv"
    cpl_path = out_dir / f"{prefix}cpl_jlcpcb.csv"

    layout = pcb_inspector.inspect_pcb_layout(str(pcb), compact=False)
    tree = pcb_inspector._parse_sexpr(pcb.read_text(encoding="utf-8", errors="replace"))

    props_by_ref: dict[str, dict[str, str]] = {}
    excluded_refs: set[str] = set()
    for fp_node in pcb_inspector._child_nodes(tree, "footprint"):
        props = _extract_fp_properties(fp_node)
        ref = props.get("Reference", "")
        if not ref:
            for fpt in pcb_inspector._child_nodes(fp_node, "fp_text"):
                if len(fpt) >= 3 and str(fpt[1]) == "reference":
                    ref = str(fpt[2])
                    break
        if not ref:
            continue
        props_by_ref[ref] = props
        attr_node = pcb_inspector._first_child(fp_node, "attr")
        dnp_node = pcb_inspector._first_child(fp_node, "dnp")
        is_dnp = bool(dnp_node and (len(dnp_node) == 1 or str(dnp_node[1]).lower() == "yes"))
        if is_dnp or (attr_node and any(str(tok) in ("exclude_from_bom", "exclude_from_pos_files", "board_only", "dnp") for tok in attr_node[1:])):
            excluded_refs.add(ref)

    bom_groups: dict[tuple[str, str, str], list[str]] = {}
    cpl_rows: list[list[str]] = []

    for fp in layout.get("footprints", []):
        ref = str(fp.get("reference", "")).strip()
        if not ref or ref in excluded_refs:
            continue
        if _NON_ASSEMBLY_REF_RE.match(ref):
            continue

        val = str(fp.get("value", "")).strip() or ref
        lib_link = str(fp.get("library_link", "")).strip()
        fp_short = lib_link.split(":", 1)[-1] if ":" in lib_link else lib_link
        props = props_by_ref.get(ref, {})
        lcsc = ""
        for key in ("LCSC", "LCSC Part", "LCSC Part #", "LCSC_Part", "MPN"):
            raw = props.get(key, "").strip()
            if raw:
                m = _LCSC_RE.search(raw)
                lcsc = m.group(0) if m else raw
                break

        bom_groups.setdefault((val, fp_short, lcsc), []).append(ref)

        box = fp.get("bbox") or {}
        pos = fp.get("position") or {}
        if box and "min_x" in box and "max_x" in box:
            mid_x = (float(box["min_x"]) + float(box["max_x"])) * 0.5
            mid_y = (float(box["min_y"]) + float(box["max_y"])) * 0.5
        else:
            mid_x = float(pos.get("x", 0.0))
            mid_y = float(pos.get("y", 0.0))

        layer_raw = str(fp.get("layer", "F.Cu"))
        jlc_layer = "Bottom" if layer_raw.startswith("B.") else "Top"
        raw_rot = float(pos.get("rotation", 0.0)) % 360.0
        if apply_jlcpcb_rotations:
            offset = _jlcpcb_rotation_offset(fp_short)
            if jlc_layer == "Bottom":
                rot = ((180.0 - raw_rot) + offset) % 360.0
            else:
                rot = (raw_rot + offset) % 360.0
        else:
            rot = raw_rot
        rot_norm = round(rot, 1) % 360.0
        cpl_rows.append([
            ref,
            f"{mid_x:.4f}mm",
            f"{-mid_y:.4f}mm",
            jlc_layer,
            f"{rot_norm:.1f}",
        ])

    with bom_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for (comment, footprint, lcsc), refs in sorted(bom_groups.items(), key=lambda kv: sorted(kv[1])[0]):
            writer.writerow([comment, ",".join(sorted(refs)), footprint, lcsc])

    with cpl_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for row in sorted(cpl_rows, key=lambda r: r[0]):
            writer.writerow(row)

    return {
        "status": "ok",
        "pcb_path": str(pcb),
        "bom_path": str(bom_path),
        "cpl_path": str(cpl_path),
        "bom_groups": len(bom_groups),
        "cpl_components": len(cpl_rows),
        "jlcpcb_rotations_applied": bool(apply_jlcpcb_rotations),
        "rotation_warning": (
            "JLCPCB CPL rotation offsets use KiCad standard library heuristics and can differ between "
            "KiCad 10 and EasyEDA/LCSC footprints; ALWAYS visually verify part orientations in JLCPCB's "
            "2D/3D PCB Assembly viewer before placing a production order."
        ),
    }
