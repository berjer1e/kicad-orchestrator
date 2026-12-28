"""Pure-Python EasyEDA/LCSC component importer (with optional `easyeda2kicad` delegate) and JLCPCB BOM preflight."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    import library_manager
    import part_lookup
    from generators.parametric import generate_parametric_component
except ImportError:
    from . import library_manager, part_lookup
    from .generators.parametric import generate_parametric_component

_LCSC_ID_RE = re.compile(r"^C\d{4,10}$", re.IGNORECASE)
_EASYEDA_COMPONENT_API = "https://easyeda.com/api/products/{lcsc_id}/components?version=6.4.19.5"
_EE_UNIT_MM = 0.254  # EasyEDA 10-mil canvas units -> mm


def _fetch_easyeda_component(lcsc_id: str, timeout_s: int = 12) -> dict[str, Any]:
    """Fetch EasyEDA public component JSON payload for an LCSC part code (`Cxxxxx`)."""
    url = _EASYEDA_COMPONENT_API.format(lcsc_id=lcsc_id.upper())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; kicad-orchestrator/1.0)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace"))


def _parse_easyeda_pads_and_pins(payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]], str, float, float]:
    """Extract normalized name, pad/pin specs, package attr, and body size from EasyEDA API JSON."""
    res = payload.get("result") or payload
    title = str(res.get("title") or res.get("lcsc", {}).get("number") or "LCSC_Part").strip()
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", title).strip("_") or "LCSC_Part"

    pkg_detail = res.get("packageDetail") or {}
    pkg_data = pkg_detail.get("dataStr") or {}
    if isinstance(pkg_data, str):
        try:
            pkg_data = json.loads(pkg_data)
        except json.JSONDecodeError:
            pkg_data = {}

    head = pkg_data.get("head") or {}
    ox = float(head.get("x", 0.0) or 0.0)
    oy = float(head.get("y", 0.0) or 0.0)
    shapes = pkg_data.get("shape") or []

    # Collect symbol pin names if present
    sym_data = res.get("dataStr") or {}
    if isinstance(sym_data, str):
        try:
            sym_data = json.loads(sym_data)
        except json.JSONDecodeError:
            sym_data = {}
    pin_name_by_num: dict[str, str] = {}
    for sline in sym_data.get("shape") or []:
        if isinstance(sline, str) and sline.startswith("P~"):
            parts = sline.split("^^")
            seg0 = parts[0].split("~")
            pnum = seg0[3] if len(seg0) > 3 else ""
            pname = pnum
            for seg in parts[1:]:
                tokens = seg.split("~")
                if len(tokens) > 4 and tokens[4]:
                    pname = tokens[4]
                    break
            if pnum:
                pin_name_by_num[pnum] = pname

    pins: list[dict[str, Any]] = []
    has_tht = False
    for sline in shapes:
        if not isinstance(sline, str) or not sline.startswith("PAD~"):
            continue
        toks = sline.split("~")
        if len(toks) < 10:
            continue
        ee_shape = toks[1].upper()
        cx = round((float(toks[2]) - ox) * _EE_UNIT_MM, 4)
        cy = round((float(toks[3]) - oy) * _EE_UNIT_MM, 4)
        pw = round(max(0.2, float(toks[4]) * _EE_UNIT_MM), 4)
        ph = round(max(0.2, float(toks[5]) * _EE_UNIT_MM), 4)
        layer_id = str(toks[6])
        pnum = str(toks[8] or len(pins) + 1)
        hole_r = float(toks[9]) if toks[9] not in ("", "0") else 0.0
        drill_mm = round(hole_r * 2.0 * _EE_UNIT_MM, 4) if hole_r > 0 else 0.0
        is_tht = (layer_id == "11") or drill_mm > 0
        if is_tht:
            has_tht = True
        k_shape = "circle" if ee_shape == "ELLIPSE" else ("oval" if ee_shape == "OVAL" else "roundrect")
        pins.append({
            "number": pnum,
            "name": pin_name_by_num.get(pnum, f"P{pnum}"),
            "x": cx,
            "y": cy,
            "pad_w": pw,
            "pad_h": ph,
            "drill": drill_mm if is_tht else None,
            "pad_type": "thru_hole" if is_tht else "smd",
            "shape": k_shape,
            "side": "left" if cx <= 0 else "right",
        })

    if not pins:
        raise ValueError("EasyEDA payload contained no PAD definitions.")

    xs = [p["x"] for p in pins]
    ys = [p["y"] for p in pins]
    body_w = round(max(2.0, (max(xs) - min(xs)) + 1.5), 3)
    body_h = round(max(2.0, (max(ys) - min(ys)) + 1.5), 3)
    attr = "through_hole" if has_tht else "smd"
    return safe_name, pins, attr, body_w, body_h


def install_lcsc_part(
    lcsc_id: str,
    project_dir: str,
    lib_name: str = "Project_Local",
    cli: Any | None = None,
    payload_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Import an LCSC component (`Cxxxxx`) as verified KiCad 10 symbol + footprint into `${KIPRJMOD}`."""
    code = lcsc_id.strip().upper()
    if not _LCSC_ID_RE.match(code):
        return {"status": "error", "error": f"Invalid LCSC part ID '{lcsc_id}'. Expected format like 'C165948'."}

    proj = Path(project_dir).expanduser().resolve()
    proj.mkdir(parents=True, exist_ok=True)

    # Prefer easyeda2kicad CLI when available and no offline override payload was supplied
    e2k_bin = shutil.which("easyeda2kicad") if payload_override is None else None
    if e2k_bin:
        with tempfile.TemporaryDirectory(prefix="kicad_lcsc_e2k_") as tmp:
            out_base = Path(tmp) / lib_name
            proc = subprocess.run(
                [e2k_bin, "--full", f"--lcsc_id={code}", f"--output={out_base}"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0:
                installed: dict[str, Any] = {}
                sym_file = Path(f"{out_base}.kicad_sym")
                if sym_file.is_file():
                    installed["symbol"] = library_manager.install_library_asset(
                        str(sym_file), str(proj), lib_name=lib_name, kind="symbol", cli=cli
                    )
                pretty_dir = Path(f"{out_base}.pretty")
                if pretty_dir.is_dir():
                    mods = sorted(pretty_dir.glob("*.kicad_mod"))
                    if mods:
                        installed["footprint"] = library_manager.install_library_asset(
                            str(mods[0]), str(proj), lib_name=lib_name, kind="footprint", cli=cli
                        )
                if installed:
                    return {"status": "ok", "source": "easyeda2kicad", "lcsc_id": code, "installed": installed}

    try:
        payload = payload_override if payload_override is not None else _fetch_easyeda_component(code)
        name, pins, attr, body_w, body_h = _parse_easyeda_pads_and_pins(payload)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return {"status": "error", "lcsc_id": code, "error": f"LCSC import failed: {exc}"}

    with tempfile.TemporaryDirectory(prefix="kicad_lcsc_py_") as tmp:
        gen = generate_parametric_component(
            spec={
                "name": f"{code}_{name}",
                "package_type": "custom",
                "pins": pins,
                "attr": attr,
                "body_width": body_w,
                "body_height": body_h,
                "description": f"Imported from EasyEDA/LCSC {code} ({name})",
                "lib_name": lib_name,
            },
            output_dir=tmp,
            kind="both",
        )
        if gen.get("status") != "ok":
            return gen
        installed = {}
        for kind in ("footprint", "symbol"):
            fpath = (gen.get(kind) or {}).get("file_path")
            if fpath:
                installed[kind] = library_manager.install_library_asset(
                    source=fpath,
                    project_dir=str(proj),
                    lib_name=lib_name,
                    kind=kind,
                    cli=cli,
                )

    return {
        "status": "ok",
        "source": "easyeda_api_pure_python",
        "lcsc_id": code,
        "component_name": f"{code}_{name}",
        "pin_count": len(pins),
        "installed": installed,
    }


def preflight_bom(
    target_path: str,
    online: bool = True,
    catalog_lookup_fn: Any | None = None,
) -> dict[str, Any]:
    """Audit PCB or schematic BOM against JLCPCB catalog: stock, Basic vs Extended fees, and missing LCSC codes."""
    p = Path(target_path).expanduser().resolve()
    if not p.is_file():
        return {"status": "error", "error": f"Target file not found: {p}"}

    items: list[dict[str, str]] = []
    if p.suffix.lower() == ".kicad_sch":
        try:
            import schematic_generator
        except ImportError:
            from . import schematic_generator
        info = schematic_generator.read_schematic(str(p), compact=True)
        for c in info.get("components") or []:
            items.append({
                "reference": str(c.get("reference", "")),
                "value": str(c.get("value", "")),
                "footprint": str(c.get("footprint", "")),
                "lcsc": str(c.get("lcsc", "")),
                "mpn": str(c.get("mpn", "")),
            })
    else:
        try:
            import pcb_inspector
            from manufacturing_export import _extract_fp_properties
        except ImportError:
            from . import pcb_inspector
            from .manufacturing_export import _extract_fp_properties
        tree = pcb_inspector._parse_sexpr(p.read_text(encoding="utf-8", errors="replace"))
        for fp_node in pcb_inspector._child_nodes(tree, "footprint"):
            props = _extract_fp_properties(fp_node)
            ref = props.get("Reference", "")
            if not ref or ref.upper().startswith(("H", "MH", "FID", "TP", "LOGO")):
                continue
            items.append({
                "reference": ref,
                "value": props.get("Value", ""),
                "footprint": str(fp_node[1]) if len(fp_node) >= 2 else "",
                "lcsc": props.get("LCSC") or props.get("LCSC Part #") or "",
                "mpn": props.get("MPN") or "",
            })

    # Group unique BOM lines
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for it in items:
        key = (it["value"], it["footprint"], it["lcsc"] or it["mpn"])
        grouped.setdefault(key, []).append(it["reference"])

    query_fn = catalog_lookup_fn or part_lookup.query_jlcpcb_catalog
    missing_lcsc: list[dict[str, Any]] = []
    out_of_stock: list[dict[str, Any]] = []
    extended_parts: list[dict[str, Any]] = []
    basic_parts: list[dict[str, Any]] = []
    est_bom_usd = 0.0

    for (val, fp, code), refs in sorted(grouped.items(), key=lambda kv: kv[1][0]):
        if not code:
            missing_lcsc.append({"references": sorted(refs), "value": val, "footprint": fp})
            continue
        if not online:
            continue
        cat = query_fn(code, limit=1)
        parts = cat.get("parts") or []
        if not parts:
            out_of_stock.append({"references": sorted(refs), "query": code, "reason": "not_found_in_jlcpcb"})
            continue
        best = parts[0]
        stock = int(best.get("stock") or 0)
        price = float(best.get("unit_price_usd") or 0.0)
        est_bom_usd += price * len(refs)
        entry = {
            "references": sorted(refs),
            "qty": len(refs),
            "lcsc": best.get("lcsc"),
            "mpn": best.get("mpn"),
            "stock": stock,
            "unit_price_usd": price,
            "basic_part": bool(best.get("basic_part")),
        }
        if stock < len(refs):
            out_of_stock.append(entry)
        if entry["basic_part"]:
            basic_parts.append(entry)
        else:
            extended_parts.append(entry)

    extended_fee_usd = len(extended_parts) * 3.0
    return {
        "status": "ok",
        "target_path": str(p),
        "total_components": len(items),
        "unique_bom_lines": len(grouped),
        "missing_lcsc_count": len(missing_lcsc),
        "out_of_stock_count": len(out_of_stock),
        "basic_part_lines": len(basic_parts),
        "extended_part_lines": len(extended_parts),
        "estimated_extended_feeder_fee_usd": round(extended_fee_usd, 2),
        "estimated_parts_cost_usd": round(est_bom_usd, 4),
        "missing_lcsc": missing_lcsc,
        "out_of_stock": out_of_stock,
        "extended_parts": extended_parts,
        "passed": len(missing_lcsc) == 0 and len(out_of_stock) == 0,
    }
