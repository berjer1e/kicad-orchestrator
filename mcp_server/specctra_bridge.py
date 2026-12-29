"""Pure-Python Specctra DSN exporter and SES importer for headless Freerouting without `pcbnew`."""

from __future__ import annotations

import math
import re
import uuid
from pathlib import Path
from typing import Any

try:
    import electrical_editor
    import pcb_inspector
except ImportError:
    from . import electrical_editor, pcb_inspector


def _dsn_quote(val: str) -> str:
    """Quote a Specctra DSN identifier when it contains special characters or spaces."""
    s = str(val)
    if not s or any(ch in s for ch in ' \t\n\r"()+-*/\\:;,'):
        escaped = s.replace('"', "_")
        return f'"{escaped}"'
    return s


def _extract_copper_layers_with_types(tree: list[Any]) -> list[tuple[str, str]]:
    """Return ordered `(layer_name, layer_type)` pairs from a parsed `.kicad_pcb`."""
    layers_node = pcb_inspector._first_child(tree, "layers")
    copper: list[tuple[int, str, str]] = []
    if layers_node:
        for item in layers_node[1:]:
            if isinstance(item, list) and len(item) >= 3:
                try:
                    idx = int(item[0])
                except (ValueError, TypeError):
                    continue
                lname = str(item[1])
                ltype = str(item[2]).lower()
                if lname.endswith(".Cu") or ltype in ("signal", "power", "mixed", "jumper"):
                    copper.append((idx, lname, ltype))
    if not copper:
        return [("F.Cu", "signal"), ("B.Cu", "signal")]
    copper.sort(key=lambda tup: tup[0])
    return [(name, ltype) for _, name, ltype in copper]


def _extract_copper_layers(tree: list[Any]) -> list[str]:
    """Return ordered copper layer names (`F.Cu`, optional `In*.Cu`, `B.Cu`) from a parsed `.kicad_pcb`."""
    return [name for name, _ in _extract_copper_layers_with_types(tree)]


def _compute_net_pad_entry_caps(
    all_pads: list[dict[str, Any]],
    default_clearance_mm: float,
) -> dict[str, float]:
    """Compute maximum safe trace width per net for entering fine-pitch or 2.54mm multi-pin footprints."""
    pads_by_fp: dict[str, list[dict[str, Any]]] = {}
    for pad in all_pads:
        pads_by_fp.setdefault(str(pad["reference"]), []).append(pad)

    fp_max_entry_w: dict[str, float] = {}
    for ref, fp_pads in pads_by_fp.items():
        if len(fp_pads) < 2:
            continue
        min_gap = 999.0
        for i in range(len(fp_pads)):
            p1 = fp_pads[i]
            r1 = max(float(p1["size_x"]), float(p1["size_y"])) * 0.5
            for j in range(i + 1, len(fp_pads)):
                p2 = fp_pads[j]
                if p1.get("net") and p1.get("net") == p2.get("net"):
                    continue
                dist = math.hypot(float(p1["x"]) - float(p2["x"]), float(p1["y"]) - float(p2["y"]))
                r2 = max(float(p2["size_x"]), float(p2["size_y"])) * 0.5
                gap = dist - r1 - r2
                if 0.05 < gap < min_gap:
                    min_gap = gap
        if min_gap < 50.0:
            pass_between = min_gap - 2.0 * default_clearance_mm - 0.04
            min_pad_dim = min(min(float(p["size_x"]), float(p["size_y"])) for p in fp_pads)
            safe_w = max(0.20, min(min_pad_dim * 0.85, max(0.35, pass_between)))
            fp_max_entry_w[ref] = round(safe_w, 3)

    net_caps: dict[str, float] = {}
    for pad in all_pads:
        net = str(pad.get("net", ""))
        ref = str(pad.get("reference", ""))
        if not net or ref not in fp_max_entry_w:
            continue
        cap = fp_max_entry_w[ref]
        if net not in net_caps or cap < net_caps[net]:
            net_caps[net] = cap
    return net_caps


def export_specctra_dsn(
    pcb_path: str | Path,
    dsn_path: str | Path,
    trace_width_mm: float = 0.25,
    clearance_mm: float = 0.20,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    net_widths: dict[str, float] | None = None,
    min_width_mm: float = 0.20,
    route_power_planes: bool = False,
    route_layers: list[str] | None = None,
    exclude_nets: set[str] | list[str] | None = None,
    protect_unassigned_pins: bool = True,
) -> dict[str, Any]:
    """Export a `.kicad_pcb` board to Specctra `.dsn` with exact polygon outlines, cutouts, keepouts, `.kicad_dru` rules, 1-pin pin obstacles, and `route_layers`."""
    try:
        import spatial_index
        from core.rule_engine import _extract_keepout_zones
    except ImportError:
        from . import spatial_index
        from .core.rule_engine import _extract_keepout_zones

    resolved_pcb, tree = pcb_inspector._parse_pcb_file(str(pcb_path))
    net_map = pcb_inspector._extract_net_map(tree)
    footprints, all_pads = pcb_inspector._parse_footprints_and_pads(tree, net_map)
    segments = pcb_inspector._extract_segments(tree, net_map)
    vias = pcb_inspector._extract_vias(tree, net_map)
    outer_poly, cutouts = spatial_index.extract_board_polygons(tree)
    keepout_zones = _extract_keepout_zones(tree)
    bbox = pcb_inspector._extract_board_bbox(tree)
    if bbox is None:
        if all_pads:
            bbox = {
                "min_x": min(float(p["x"]) for p in all_pads) - 5.0,
                "min_y": min(float(p["y"]) for p in all_pads) - 5.0,
                "max_x": max(float(p["x"]) for p in all_pads) + 5.0,
                "max_y": max(float(p["y"]) for p in all_pads) + 5.0,
            }
        else:
            bbox = {"min_x": 0.0, "min_y": 0.0, "max_x": 100.0, "max_y": 80.0}

    copper_layers_typed = _extract_copper_layers_with_types(tree)
    copper_layers = [name for name, _ in copper_layers_typed]
    scale = 1000.0

    def to_um(val_mm: float) -> str:
        """Convert mm value to Specctra um coordinate string."""
        return f"{round(float(val_mm) * scale, 1):g}"

    bx0, by0 = float(bbox["min_x"]), float(bbox["min_y"])
    bx1, by1 = float(bbox["max_x"]), float(bbox["max_y"])

    padstack_defs: dict[str, str] = {}
    via_ps_name = f"Via_{round(via_size_mm * 1000):d}_{round(via_drill_mm * 1000):d}"
    via_shapes = "\n".join(
        f"      (shape (circle {_dsn_quote(lyr)} {to_um(via_size_mm)}))" for lyr in copper_layers
    )
    padstack_defs[via_ps_name] = (
        f"    (padstack {_dsn_quote(via_ps_name)}\n"
        f"{via_shapes}\n"
        f"      (attach off)\n"
        f"    )"
    )

    pads_by_ref: dict[str, list[dict[str, Any]]] = {}
    for pad in all_pads:
        pads_by_ref.setdefault(str(pad["reference"]), []).append(pad)

    image_blocks: list[str] = []
    place_blocks: list[str] = []
    net_pins: dict[str, list[str]] = {}
    all_exported_pins: list[str] = []
    excluded_net_set: set[str] = {str(n).strip() for n in (exclude_nets or []) if str(n).strip()}

    for fp in footprints:
        ref = str(fp["reference"])
        img_name = f"IMG_{ref}"
        fx = float(fp["position"]["x"])
        fy = float(fp["position"]["y"])
        fp_pads = pads_by_ref.get(ref, [])
        pin_lines: list[str] = []
        for idx_p, pad in enumerate(fp_pads):
            pnum = str(pad["pad_number"]) or f"P{idx_p + 1}"
            sx = max(0.1, float(pad["size_x"]))
            sy = max(0.1, float(pad["size_y"]))
            pl_raw = pad.get("layers", [])
            active_lyrs: list[str] = []
            for cl in copper_layers:
                if "*.Cu" in pl_raw or cl in pl_raw:
                    active_lyrs.append(cl)
            if not active_lyrs:
                if str(pad.get("pad_type", "")).lower() == "np_thru_hole":
                    active_lyrs = list(copper_layers)
                else:
                    # Skip non-copper helper pads (e.g. TO-252 F.Paste-only apertures)
                    continue

            pshape = str(pad.get("shape", "circle")).lower()
            use_circle = (pshape == "circle") and (abs(sx - sy) < 0.02)
            shape_tag = "C" if use_circle else "R"
            ps_key = f"PS_{shape_tag}_{'_'.join(active_lyrs)}_{round(sx * 1000):d}x{round(sy * 1000):d}"
            if ps_key not in padstack_defs:
                if use_circle:
                    sh_lines = "\n".join(
                        f"      (shape (circle {_dsn_quote(cl)} {to_um(sx)}))" for cl in active_lyrs
                    )
                else:
                    hx, hy = sx * 0.5, sy * 0.5
                    sh_lines = "\n".join(
                        f"      (shape (rect {_dsn_quote(cl)} {to_um(-hx)} {to_um(-hy)} {to_um(hx)} {to_um(hy)}))"
                        for cl in active_lyrs
                    )
                padstack_defs[ps_key] = (
                    f"    (padstack {_dsn_quote(ps_key)}\n"
                    f"{sh_lines}\n"
                    f"      (attach off)\n"
                    f"    )"
                )

            rel_x = float(pad["x"]) - fx
            rel_y = -(float(pad["y"]) - fy)
            pin_id = f"{pnum}_{idx_p}" if sum(1 for pp in fp_pads if str(pp["pad_number"]) == pnum) > 1 else pnum
            pin_lines.append(
                f"      (pin {_dsn_quote(ps_key)} {_dsn_quote(pin_id)} {to_um(rel_x)} {to_um(rel_y)})"
            )
            pin_tok = f"{_dsn_quote(ref)}-{_dsn_quote(pin_id)}"
            all_exported_pins.append(pin_tok)
            pnet = str(pad.get("net", "")).strip()
            if pnet and not pnet.startswith("unconnected-") and pnet not in excluded_net_set:
                net_pins.setdefault(pnet, []).append(pin_tok)

        image_blocks.append(
            f"    (image {_dsn_quote(img_name)}\n" + "\n".join(pin_lines) + "\n    )"
        )
        # Pin coordinates & copper layers are already in final world board coordinates, so always place `front 0`
        # to avoid Specctra double-mirroring X and swapping F.Cu<->B.Cu for back-side components.
        place_blocks.append(
            f"    (component {_dsn_quote(img_name)}\n"
            f"      (place {_dsn_quote(ref)} {to_um(fx)} {to_um(-fy)} front 0)\n"
            f"    )"
        )

    pro_rules = electrical_editor.resolve_netclasses_from_pro(str(resolved_pcb), set(net_pins.keys()))
    entry_caps = _compute_net_pad_entry_caps(all_pads, clearance_mm)

    def_w_mm = max(float(min_width_mm), float(trace_width_mm))
    def_clr_mm = max(0.12, float(clearance_mm))

    net_blocks: list[str] = []
    default_nets: list[str] = []
    custom_class_blocks: list[str] = []
    routed_pin_tokens: set[str] = set()

    for idx_n, (net_name, pins) in enumerate(sorted(net_pins.items())):
        if len(pins) < 2:
            continue
        routed_pin_tokens.update(pins)
        qnet = _dsn_quote(net_name)
        net_blocks.append(f"    (net {qnet}\n      (pins {' '.join(pins)})\n    )")

        pro_entry = pro_rules.get(net_name, {})
        req_w = float((net_widths or {}).get(net_name, pro_entry.get("track_width", def_w_mm)))
        req_clr = float(pro_entry.get("clearance", def_clr_mm))
        if req_clr > def_clr_mm + 0.01:
            req_clr = round(req_clr + 0.02, 4)  # +20um safety margin for HV/custom DRU classes
        if net_name in entry_caps and req_w > entry_caps[net_name]:
            req_w = entry_caps[net_name]
        req_w = max(float(min_width_mm), req_w)

        if abs(req_w - def_w_mm) > 0.01 or abs(req_clr - def_clr_mm) > 0.01:
            custom_class_blocks.append(
                f"    (class mcp_cls_{idx_n} {qnet}\n"
                f"      (circuit (use_via {_dsn_quote(via_ps_name)}))\n"
                f"      (rule\n"
                f"        (width {to_um(req_w)})\n"
                f"        (clearance {to_um(req_clr)})\n"
                f"      )\n"
                f"    )"
            )
        else:
            default_nets.append(qnet)

    # Wrap all unassigned / NC / mechanical / plane-excluded pins into 1-pin obstacle nets
    obstacle_net_names: list[str] = []
    if protect_unassigned_pins:
        obs_pins = [pt for pt in all_exported_pins if pt not in routed_pin_tokens]
        for k_obs, pin_tok in enumerate(obs_pins):
            oname = f"__OBS_{k_obs}"
            qobs = _dsn_quote(oname)
            obstacle_net_names.append(qobs)
            net_blocks.append(f"    (net {qobs}\n      (pins {pin_tok})\n    )")
        if obstacle_net_names:
            obs_clr = max(def_clr_mm, 0.22)
            custom_class_blocks.append(
                f"    (class Plane_Obstacles {' '.join(obstacle_net_names)}\n"
                f"      (circuit (use_via {_dsn_quote(via_ps_name)}))\n"
                f"      (rule\n"
                f"        (width {to_um(def_w_mm)})\n"
                f"        (clearance {to_um(obs_clr)})\n"
                f"      )\n"
                f"    )"
            )

    wiring_lines: list[str] = []
    for seg in segments:
        snet = str(seg.get("net", "")).strip()
        slyr = str(seg.get("layer", "F.Cu"))
        if not snet or slyr not in copper_layers or snet in excluded_net_set:
            continue
        sw = max(float(min_width_mm), float(seg.get("width", def_w_mm)))
        wiring_lines.append(
            f"    (wire (path {_dsn_quote(slyr)} {to_um(sw)} "
            f"{to_um(seg['x1'])} {to_um(-float(seg['y1']))} {to_um(seg['x2'])} {to_um(-float(seg['y2']))}) "
            f"(net {_dsn_quote(snet)}) (type protect))"
        )
    for via in vias:
        vnet = str(via.get("net", "")).strip()
        if not vnet or vnet in excluded_net_set:
            continue
        wiring_lines.append(
            f"    (via {_dsn_quote(via_ps_name)} {to_um(via['x'])} {to_um(-float(via['y']))} "
            f"(net {_dsn_quote(vnet)}) (type protect))"
        )

    allowed_route_layers: set[str] | None = (
        {str(lyr) for lyr in route_layers} if route_layers else None
    )

    def _layer_dsn_type(cl: str, ltype: str) -> str:
        if allowed_route_layers is not None:
            return "signal" if cl in allowed_route_layers else "power"
        if ltype == "power" and not route_power_planes and cl not in ("F.Cu", "B.Cu"):
            return "power"
        return "signal"

    layer_lines = "\n".join(
        f"    (layer {_dsn_quote(cl)} (type {_layer_dsn_type(cl, ltype)}) (property (index {i})))"
        for i, (cl, ltype) in enumerate(copper_layers_typed)
    )

    # Outer polygon boundary (single Specctra boundary) + internal cutouts as CCW all-layer keepouts
    def _ensure_ccw_yup(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        # Convert KiCad Y-down `(x, y)` to Specctra Y-up `(x, -y)` and enforce CCW winding (signed area > 0)
        yup = [(float(x), -float(y)) for x, y in pts]
        if len(yup) >= 3:
            area2 = sum(
                yup[i][0] * yup[(i + 1) % len(yup)][1] - yup[(i + 1) % len(yup)][0] * yup[i][1]
                for i in range(len(yup))
            )
            if area2 < 0.0:
                yup.reverse()
        return yup

    def _poly_coords(pts: list[tuple[float, float]], close_loop: bool = True) -> str:
        yup = _ensure_ccw_yup(pts)
        if close_loop and yup and (abs(yup[0][0] - yup[-1][0]) > 1e-4 or abs(yup[0][1] - yup[-1][1]) > 1e-4):
            yup.append(yup[0])
        return " ".join(f"{to_um(x)} {to_um(y)}" for x, y in yup)

    boundary_blocks: list[str] = []
    if outer_poly and len(outer_poly) >= 3:
        boundary_blocks.append(f"    (boundary\n      (path pcb 0 {_poly_coords(outer_poly, close_loop=True)})\n    )")
    else:
        rect_pts = [(bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)]
        boundary_blocks.append(
            f"    (boundary\n      (path pcb 0 {_poly_coords(rect_pts, close_loop=True)})\n    )"
        )
    keepout_blocks: list[str] = []
    for c_idx, cut in enumerate(cutouts):
        if len(cut) >= 3:
            coords = _poly_coords(cut, close_loop=False)
            keepout_blocks.append(f'    (keepout "cutout_{c_idx}" (polygon signal 0 {coords}))')

    for k_idx, ko in enumerate(keepout_zones):
        poly = ko.get("polygon") or []
        if len(poly) < 3:
            continue
        flags = ko.get("flags") or {}
        if not (flags.get("tracks") or flags.get("vias") or flags.get("copperpour")):
            continue
        k_tag = "keepout"
        if flags.get("vias") and not flags.get("tracks"):
            k_tag = "via_keepout"
        elif flags.get("tracks") and not flags.get("vias"):
            k_tag = "wire_keepout"
        ko_lyrs = ko.get("layers") or ["*.Cu"]
        matched_cu: list[str] = []
        for cl in copper_layers:
            if "*.Cu" in ko_lyrs or ("F&B.Cu" in ko_lyrs and cl in ("F.Cu", "B.Cu")) or cl in ko_lyrs:
                matched_cu.append(cl)
        coords = _poly_coords(poly, close_loop=False)
        kname = str(ko.get("name") or f"keepout_{k_idx}")
        if set(matched_cu) == set(copper_layers):
            keepout_blocks.append(f"    ({k_tag} {_dsn_quote(kname)} (polygon signal 0 {coords}))")
        else:
            for cl in matched_cu:
                keepout_blocks.append(f"    ({k_tag} {_dsn_quote(f'{kname}_{cl}')} (polygon {_dsn_quote(cl)} 0 {coords}))")

    default_cls_str = (
        f"    (class kicad_default {' '.join(default_nets)}\n"
        f"      (circuit (use_via {_dsn_quote(via_ps_name)}))\n"
        f"      (rule\n"
        f"        (width {to_um(def_w_mm)})\n"
        f"        (clearance {to_um(def_clr_mm)})\n"
        f"      )\n"
        f"    )"
    )

    dsn_content = (
        f"(pcb {_dsn_quote(resolved_pcb.name)}\n"
        f"  (parser\n"
        f'    (string_quote ")\n'
        f"    (space_in_quoted_tokens on)\n"
        f"    (host_cad \"KiCad's Pcbnew\")\n"
        f'    (host_version "10.0")\n'
        f"  )\n"
        f"  (resolution um 1)\n"
        f"  (unit um)\n"
        f"  (structure\n"
        f"{layer_lines}\n"
        + "\n".join(boundary_blocks)
        + f"\n    (via {_dsn_quote(via_ps_name)})\n"
        f"    (rule\n"
        f"      (width {to_um(def_w_mm)})\n"
        f"      (clearance {to_um(def_clr_mm)})\n"
        f"    )\n"
        + ("\n".join(keepout_blocks) + "\n" if keepout_blocks else "")
        + f"  )\n"
        f"  (placement\n"
        + "\n".join(place_blocks)
        + "\n  )\n"
        f"  (library\n"
        + "\n".join(image_blocks)
        + "\n"
        + "\n".join(padstack_defs.values())
        + "\n  )\n"
        f"  (network\n"
        + "\n".join(net_blocks)
        + "\n"
        + default_cls_str
        + ("\n" + "\n".join(custom_class_blocks) if custom_class_blocks else "")
        + "\n  )\n"
        f"  (wiring\n"
        + ("\n".join(wiring_lines) + "\n" if wiring_lines else "")
        + "  )\n)\n"
    )
    out = Path(dsn_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dsn_content, encoding="utf-8")
    return {
        "status": "ok",
        "dsn_path": str(out),
        "copper_layers": copper_layers,
        "net_count": len(net_pins),
        "obstacle_pin_count": len(obstacle_net_names),
        "cutout_count": len(cutouts),
        "keepout_count": len(keepout_zones),
        "capped_nets": {k: v for k, v in entry_caps.items() if k in (net_widths or pro_rules)},
    }


def import_specctra_ses(
    ses_path: str | Path,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    min_width_mm: float = 0.20,
) -> dict[str, Any]:
    """Parse a Freerouting `.ses` session file into KiCad segment and via dicts in pure Python."""
    raw = Path(ses_path).expanduser().resolve().read_text(encoding="utf-8")
    tree = pcb_inspector._parse_sexpr(raw)

    routes = pcb_inspector._first_child(tree, "routes")
    if routes is None:
        raise ValueError(f"No (routes ...) section in SES file: {ses_path}")

    res_node = pcb_inspector._first_child(routes, "resolution")
    res_unit = str(res_node[1]).lower() if (res_node and len(res_node) >= 3) else "um"
    res_div = float(res_node[2]) if (res_node and len(res_node) >= 3) else 10.0
    if res_unit == "um":
        to_mm = 1.0 / (1000.0 * res_div)
    elif res_unit == "mil":
        to_mm = 0.0254 / res_div
    else:
        to_mm = 1.0 / res_div

    net_out = pcb_inspector._first_child(routes, "network_out")
    if net_out is None:
        return {"segments": [], "vias": []}

    segments: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []

    for net_node in pcb_inspector._child_nodes(net_out, "net"):
        if len(net_node) < 2:
            continue
        net_name = str(net_node[1])
        for wire_node in pcb_inspector._child_nodes(net_node, "wire"):
            path_node = pcb_inspector._first_child(wire_node, "path")
            if path_node is None or len(path_node) < 7:
                continue
            layer = str(path_node[1])
            width_mm = max(float(min_width_mm), round(abs(float(path_node[2])) * to_mm, 4))
            coords = [float(tok) * to_mm for tok in path_node[3:] if isinstance(tok, (int, float, str))]
            pts = [(round(coords[k], 4), round(-coords[k + 1], 4)) for k in range(0, len(coords) - 1, 2)]
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                if math.hypot(x2 - x1, y2 - y1) > 1e-4:
                    segments.append(
                        {
                            "start": [x1, y1],
                            "end": [x2, y2],
                            "width": width_mm,
                            "layer": layer,
                            "net": net_name,
                        }
                    )
        for via_node in pcb_inspector._child_nodes(net_node, "via"):
            if len(via_node) < 4:
                continue
            ps_name = str(via_node[1])
            vx = round(float(via_node[2]) * to_mm, 4)
            vy = round(-float(via_node[3]) * to_mm, 4)
            v_sz, v_dr = float(via_size_mm), float(via_drill_mm)
            m_v = re.match(r"Via_(\d+)_(\d+)", ps_name)
            if m_v:
                v_sz = round(int(m_v.group(1)) / 1000.0, 4)
                v_dr = round(int(m_v.group(2)) / 1000.0, 4)
            vias.append(
                {
                    "at": [vx, vy],
                    "size": v_sz,
                    "drill": v_dr,
                    "layers": ["F.Cu", "B.Cu"],
                    "net": net_name,
                }
            )

    return {"segments": segments, "vias": vias, "uid": str(uuid.uuid4())}
