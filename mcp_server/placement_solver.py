"""Safe, deterministic PCB placement solver (edge-connector snap, orientation optimization, collision resolution)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

try:
    import pcb_editor
    import pcb_inspector
except ImportError:
    from . import pcb_editor, pcb_inspector


def _bbox_overlap_mtv(
    a: dict[str, float],
    b: dict[str, float],
    clearance: float = 0.5,
) -> tuple[float, float] | None:
    """Return minimum translation vector `(dx, dy)` to push `b` away from `a` with `clearance`, or `None` if clear."""
    ax1, ay1, ax2, ay2 = a["min_x"], a["min_y"], a["max_x"], a["max_y"]
    bx1, by1, bx2, by2 = b["min_x"], b["min_y"], b["max_x"], b["max_y"]

    ox = min(ax2 + clearance, bx2) - max(ax1 - clearance, bx1)
    oy = min(ay2 + clearance, by2) - max(ay1 - clearance, by1)
    if ox <= 1e-6 or oy <= 1e-6:
        return None

    acx = (ax1 + ax2) * 0.5
    acy = (ay1 + ay2) * 0.5
    bcx = (bx1 + bx2) * 0.5
    bcy = (by1 + by2) * 0.5

    if ox <= oy:
        sign = 1.0 if bcx >= acx else -1.0
        return (sign * ox, 0.0)
    sign = 1.0 if bcy >= acy else -1.0
    return (0.0, sign * oy)


def _compute_pinned_refs(
    layout: dict[str, Any],
    mech: dict[str, Any],
    extra_pinned: list[str] | None = None,
    respect_protected_tht: bool = True,
) -> set[str]:
    """Return the set of footprint references that must not be moved by the solver."""
    pinned: set[str] = set(extra_pinned or [])
    for fp in layout.get("footprints", []):
        ref = str(fp.get("reference", ""))
        if not ref:
            continue
        if ref.upper().startswith(("H", "MH", "FID")):
            pinned.add(ref)
        if fp.get("locked"):
            pinned.add(ref)
    if respect_protected_tht:
        mt = layout.get("mounting_technology") or {}
        for ref in mt.get("protected_analog_tht_refs") or []:
            pinned.add(str(ref))
    for hole in mech.get("mounting_holes") or []:
        if hole.get("reference"):
            pinned.add(str(hole["reference"]))
    return pinned


def _rotate_vec(vx: float, vy: float, deg: float) -> tuple[float, float]:
    """Rotate 2D vector `(vx, vy)` in KiCad PCB screen coordinates (CCW in KiCad = negative screen Y)."""
    rad = math.radians(-deg)
    c, s = math.cos(rad), math.sin(rad)
    return (vx * c - vy * s, vx * s + vy * c)


def snap_edge_connectors(
    pcb_path: str,
    edge_margin_mm: float = 0.2,
    pinned_refs: list[str] | None = None,
    target_refs: list[str] | None = None,
    respect_protected_tht: bool = True,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Rotate and snap failing edge connectors onto the nearest `Edge.Cuts` edge facing strictly outward."""
    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    mech = pcb_inspector.check_mechanical_fit(pcb_path)
    board_bbox = layout.get("board_bbox")
    if not board_bbox:
        return {"status": "error", "error": "Board has no Edge.Cuts outline; cannot snap edge connectors."}

    pinned = _compute_pinned_refs(layout, mech, pinned_refs, respect_protected_tht=respect_protected_tht)
    explicit_targets = set(target_refs or [])
    if explicit_targets:
        pinned -= explicit_targets

    fp_by_ref = {str(fp["reference"]): fp for fp in layout.get("footprints", []) if fp.get("reference")}
    audit_items = mech.get("edge_interface_orientation_audit") or []

    placements: dict[str, dict[str, Any]] = {}
    skipped_pinned: list[str] = []

    outward_map = {
        "left": (-1.0, 0.0),
        "right": (1.0, 0.0),
        "top": (0.0, -1.0),
        "bottom": (0.0, 1.0),
    }

    for item in audit_items:
        ref = str(item.get("reference", ""))
        if not ref or ref not in fp_by_ref:
            continue
        if explicit_targets and ref not in explicit_targets:
            continue
        if ref in pinned:
            if not item.get("passed", True):
                skipped_pinned.append(ref)
            continue
        if item.get("passed", True) and not explicit_targets:
            continue

        fp = fp_by_ref[ref]
        pos = fp["position"]
        box = fp["bbox"]
        cur_x, cur_y = float(pos["x"]), float(pos["y"])
        cur_rot = float(pos.get("rotation", 0.0)) % 360.0
        nearest_edge = str(item.get("nearest_edge", "bottom"))
        out_x, out_y = outward_map.get(nearest_edge, (0.0, 1.0))

        fv = item.get("face_vector") or item.get("facing_vector")
        face_x = float(fv[0]) if isinstance(fv, (list, tuple)) and len(fv) >= 2 else 0.0
        face_y = float(fv[1]) if isinstance(fv, (list, tuple)) and len(fv) >= 2 else 0.0
        if math.hypot(face_x, face_y) < 1e-6:
            cx = (box["min_x"] + box["max_x"]) * 0.5
            cy = (box["min_y"] + box["max_y"]) * 0.5
            face_x, face_y = cx - cur_x, cy - cur_y
        norm = math.hypot(face_x, face_y)
        best_delta = 0.0
        if norm > 1e-6:
            fx, fy = face_x / norm, face_y / norm
            best_dot = -2.0
            for delta in (0.0, 90.0, 180.0, 270.0):
                rx, ry = _rotate_vec(fx, fy, delta)
                dot = rx * out_x + ry * out_y
                if dot > best_dot:
                    best_dot = dot
                    best_delta = delta

        new_rot = (cur_rot + best_delta) % 360.0
        half_w = (box["max_x"] - box["min_x"]) * 0.5
        half_h = (box["max_y"] - box["min_y"]) * 0.5
        if int(round(best_delta)) in (90, 270):
            half_w, half_h = half_h, half_w

        cx = (box["min_x"] + box["max_x"]) * 0.5
        cy = (box["min_y"] + box["max_y"]) * 0.5
        if nearest_edge == "left":
            new_cx = board_bbox["min_x"] + half_w + edge_margin_mm
            new_cy = max(board_bbox["min_y"] + half_h + 1.0, min(board_bbox["max_y"] - half_h - 1.0, cy))
        elif nearest_edge == "right":
            new_cx = board_bbox["max_x"] - half_w - edge_margin_mm
            new_cy = max(board_bbox["min_y"] + half_h + 1.0, min(board_bbox["max_y"] - half_h - 1.0, cy))
        elif nearest_edge == "top":
            new_cx = max(board_bbox["min_x"] + half_w + 1.0, min(board_bbox["max_x"] - half_w - 1.0, cx))
            new_cy = board_bbox["min_y"] + half_h + edge_margin_mm
        else:
            new_cx = max(board_bbox["min_x"] + half_w + 1.0, min(board_bbox["max_x"] - half_w - 1.0, cx))
            new_cy = board_bbox["max_y"] - half_h - edge_margin_mm

        placements[ref] = {
            "x": round(new_cx, 3),
            "y": round(new_cy, 3),
            "rotation": round(new_rot, 1),
            "anchor": "center",
        }

    if not placements:
        return {
            "status": "ok",
            "dry_run": dry_run,
            "moved_count": 0,
            "moved_refs": [],
            "skipped_pinned": skipped_pinned,
        }

    edit_res = pcb_editor.edit_pcb_layout(
        pcb_path=pcb_path,
        footprint_placements=placements,
        output_path=output_path,
        dry_run=dry_run,
    )
    return {
        "status": edit_res.get("status", "ok"),
        "dry_run": dry_run,
        "moved_count": len(placements),
        "moved_refs": sorted(placements),
        "skipped_pinned": skipped_pinned,
        "placements": placements,
        "edit_result": edit_res,
    }


def resolve_collisions(
    pcb_path: str,
    min_clearance_mm: float = 0.5,
    max_iterations: int = 25,
    pinned_refs: list[str] | None = None,
    respect_protected_tht: bool = True,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Iteratively separate overlapping component courtyards while preserving pinned/protected footprints."""
    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    mech = pcb_inspector.check_mechanical_fit(pcb_path, min_clearance_mm=min_clearance_mm)
    board_bbox = layout.get("board_bbox")
    if not board_bbox:
        return {"status": "error", "error": "Board has no Edge.Cuts outline; cannot resolve collisions."}

    pinned = _compute_pinned_refs(layout, mech, pinned_refs, respect_protected_tht=respect_protected_tht)
    boxes: dict[str, dict[str, float]] = {}
    orig_centers: dict[str, tuple[float, float]] = {}
    layers: dict[str, str] = {}

    for fp in layout.get("footprints", []):
        ref = str(fp.get("reference", ""))
        box = fp.get("bbox")
        if not ref or not box:
            continue
        boxes[ref] = {
            "min_x": float(box["min_x"]),
            "min_y": float(box["min_y"]),
            "max_x": float(box["max_x"]),
            "max_y": float(box["max_y"]),
        }
        orig_centers[ref] = (
            (boxes[ref]["min_x"] + boxes[ref]["max_x"]) * 0.5,
            (boxes[ref]["min_y"] + boxes[ref]["max_y"]) * 0.5,
        )
        layers[ref] = str(fp.get("layer", "F.Cu"))

    refs = sorted(boxes)
    edge_pad = 0.5

    def _shift(ref: str, dx: float, dy: float) -> None:
        b = boxes[ref]
        w = b["max_x"] - b["min_x"]
        h = b["max_y"] - b["min_y"]
        nx1 = max(board_bbox["min_x"] + edge_pad, min(board_bbox["max_x"] - edge_pad - w, b["min_x"] + dx))
        ny1 = max(board_bbox["min_y"] + edge_pad, min(board_bbox["max_y"] - edge_pad - h, b["min_y"] + dy))
        b["min_x"], b["max_x"] = nx1, nx1 + w
        b["min_y"], b["max_y"] = ny1, ny1 + h

    _, _tree_rc = pcb_inspector._parse_pcb_file(pcb_path)
    _nmap_rc = pcb_inspector._extract_net_map(_tree_rc)
    _, _pads_rc = pcb_inspector._parse_footprints_and_pads(_tree_rc, _nmap_rc)
    tht_refs_rc: set[str] = {
        str(p["reference"])
        for p in _pads_rc
        if "*.Cu" in (p.get("layers") or []) or str(p.get("pad_type", "")) in ("thru_hole", "np_thru_hole")
    }

    iterations_run = 0
    for it in range(max(1, int(max_iterations))):
        iterations_run = it + 1
        moved_any = False
        for i in range(len(refs)):
            ra = refs[i]
            for j in range(i + 1, len(refs)):
                rb = refs[j]
                if layers[ra] != layers[rb] and (ra not in tht_refs_rc) and (rb not in tht_refs_rc):
                    continue
                mtv = _bbox_overlap_mtv(boxes[ra], boxes[rb], clearance=min_clearance_mm)
                if mtv is None:
                    continue
                dx, dy = mtv
                a_pin = ra in pinned
                b_pin = rb in pinned
                if a_pin and b_pin:
                    continue
                if a_pin:
                    _shift(rb, dx, dy)
                elif b_pin:
                    _shift(ra, -dx, -dy)
                else:
                    _shift(ra, -dx * 0.5, -dy * 0.5)
                    _shift(rb, dx * 0.5, dy * 0.5)
                moved_any = True
        if not moved_any:
            break

    placements: dict[str, dict[str, Any]] = {}
    for ref in refs:
        if ref in pinned:
            continue
        cx = (boxes[ref]["min_x"] + boxes[ref]["max_x"]) * 0.5
        cy = (boxes[ref]["min_y"] + boxes[ref]["max_y"]) * 0.5
        ox, oy = orig_centers[ref]
        if math.hypot(cx - ox, cy - oy) >= 0.05:
            placements[ref] = {"x": round(cx, 3), "y": round(cy, 3), "anchor": "center"}

    if not placements:
        return {
            "status": "ok",
            "dry_run": dry_run,
            "iterations": iterations_run,
            "moved_count": 0,
            "moved_refs": [],
        }

    edit_res = pcb_editor.edit_pcb_layout(
        pcb_path=pcb_path,
        footprint_placements=placements,
        output_path=output_path,
        dry_run=dry_run,
    )
    return {
        "status": edit_res.get("status", "ok"),
        "dry_run": dry_run,
        "iterations": iterations_run,
        "moved_count": len(placements),
        "moved_refs": sorted(placements),
        "placements": placements,
        "edit_result": edit_res,
    }


def optimize_orientations(
    pcb_path: str,
    pinned_refs: list[str] | None = None,
    respect_protected_tht: bool = True,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Try 0/90/180/270-degree rotations on unlocked non-edge footprints to reduce ratsnest HPWL."""
    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    mech = pcb_inspector.check_mechanical_fit(pcb_path)
    pinned = _compute_pinned_refs(layout, mech, pinned_refs, respect_protected_tht=respect_protected_tht)
    for item in mech.get("edge_interface_orientation_audit") or []:
        if item.get("reference"):
            pinned.add(str(item["reference"]))

    pcb_text = Path(pcb_path).read_text(encoding="utf-8", errors="replace")
    tree = pcb_inspector._parse_sexpr(pcb_text)
    net_map = pcb_inspector._extract_net_map(tree)
    _, all_pads = pcb_inspector._parse_footprints_and_pads(tree, net_map)

    pads_by_ref: dict[str, list[dict[str, Any]]] = {}
    net_pads: dict[str, list[tuple[str, float, float]]] = {}
    for p in all_pads:
        ref = str(p.get("reference", ""))
        net = str(p.get("net", ""))
        if not ref:
            continue
        pads_by_ref.setdefault(ref, []).append(p)
        if net and net.upper() != "GND":
            net_pads.setdefault(net, []).append((ref, float(p["x"]), float(p["y"])))

    board_bbox = layout.get("board_bbox")
    all_boxes: dict[str, tuple[str, dict[str, float]]] = {}
    for fp in layout.get("footprints", []):
        r = str(fp.get("reference", ""))
        b = fp.get("bbox")
        if r and b:
            all_boxes[r] = (str(fp.get("layer", "F.Cu")), b)

    placements: dict[str, dict[str, Any]] = {}
    total_saved_mm = 0.0

    tht_refs_opt: set[str] = {
        str(p["reference"])
        for p in all_pads
        if "*.Cu" in (p.get("layers") or []) or str(p.get("pad_type", "")) in ("thru_hole", "np_thru_hole")
    }
    try:
        import spatial_index as _sp_opt
    except ImportError:
        from . import spatial_index as _sp_opt
    sidx_opt = _sp_opt.BoardSpatialIndex(pcb_path)

    for fp in layout.get("footprints", []):
        ref = str(fp.get("reference", ""))
        if not ref or ref in pinned:
            continue
        fp_pads = [p for p in pads_by_ref.get(ref, []) if str(p.get("net", "")) and str(p.get("net", "")).upper() != "GND"]
        if len(fp_pads) < 2:
            continue
        box = fp["bbox"]
        fp_layer = str(fp.get("layer", "F.Cu"))
        cx = (box["min_x"] + box["max_x"]) * 0.5
        cy = (box["min_y"] + box["max_y"]) * 0.5
        half_w = (box["max_x"] - box["min_x"]) * 0.5
        half_h = (box["max_y"] - box["min_y"]) * 0.5
        cur_rot = float(fp["position"].get("rotation", 0.0)) % 360.0

        def _rot_is_collision_free(delta_deg: float) -> bool:
            hw, hh = (half_h, half_w) if int(round(delta_deg)) in (90, 270) else (half_w, half_h)
            cand = {"min_x": cx - hw, "max_x": cx + hw, "min_y": cy - hh, "max_y": cy + hh}
            for px_c, py_c in ((cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)):
                if not sidx_opt.point_inside_board(px_c, py_c, margin_mm=0.3):
                    return False
            is_tht_self = ref in tht_refs_opt
            for oref, (olyr, obox) in all_boxes.items():
                if oref == ref:
                    continue
                if olyr != fp_layer and (not is_tht_self) and (oref not in tht_refs_opt):
                    continue
                if _bbox_overlap_mtv(obox, cand, clearance=0.25) is not None:
                    return False
            return True

        def _score(delta_deg: float) -> float:
            total = 0.0
            for p in fp_pads:
                net = str(p["net"])
                others = [(ox, oy) for oref, ox, oy in net_pads.get(net, []) if oref != ref]
                if not others:
                    continue
                rx, ry = _rotate_vec(float(p["x"]) - cx, float(p["y"]) - cy, delta_deg)
                px, py = cx + rx, cy + ry
                xs = [ox for ox, _ in others] + [px]
                ys = [oy for _, oy in others] + [py]
                total += (max(xs) - min(xs)) + (max(ys) - min(ys))
            return total

        base_score = _score(0.0)
        best_delta = 0.0
        best_score = base_score
        for delta in (90.0, 180.0, 270.0):
            if not _rot_is_collision_free(delta):
                continue
            sc = _score(delta)
            if sc + 0.5 < best_score:
                best_score = sc
                best_delta = delta

        if best_delta != 0.0:
            total_saved_mm += base_score - best_score
            hw, hh = (half_h, half_w) if int(round(best_delta)) in (90, 270) else (half_w, half_h)
            all_boxes[ref] = (fp_layer, {"min_x": cx - hw, "max_x": cx + hw, "min_y": cy - hh, "max_y": cy + hh})
            placements[ref] = {
                "x": round(cx, 3),
                "y": round(cy, 3),
                "rotation": round((cur_rot + best_delta) % 360.0, 1),
                "anchor": "center",
            }

    if not placements:
        return {
            "status": "ok",
            "dry_run": dry_run,
            "rotated_count": 0,
            "rotated_refs": [],
            "estimated_hpwl_saved_mm": 0.0,
        }

    edit_res = pcb_editor.edit_pcb_layout(
        pcb_path=pcb_path,
        footprint_placements=placements,
        output_path=output_path,
        dry_run=dry_run,
    )
    return {
        "status": edit_res.get("status", "ok"),
        "dry_run": dry_run,
        "rotated_count": len(placements),
        "rotated_refs": sorted(placements),
        "estimated_hpwl_saved_mm": round(total_saved_mm, 2),
        "placements": placements,
        "edit_result": edit_res,
    }


def auto_place_pcb(
    pcb_path: str,
    edge_margin_mm: float = 0.2,
    min_clearance_mm: float = 0.5,
    pinned_refs: list[str] | None = None,
    respect_protected_tht: bool = True,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Run safe 3-phase placement polish: edge snap -> ratsnest orientation -> courtyard collision resolution."""
    working = pcb_path
    edge_res = snap_edge_connectors(
        pcb_path=working,
        edge_margin_mm=edge_margin_mm,
        pinned_refs=pinned_refs,
        respect_protected_tht=respect_protected_tht,
        dry_run=dry_run,
        output_path=output_path,
    )
    if not dry_run:
        er_path = (edge_res.get("edit_result") or {}).get("saved_path") or (edge_res.get("edit_result") or {}).get("output_path")
        if er_path:
            working = str(er_path)

    orient_res = optimize_orientations(
        pcb_path=working,
        pinned_refs=pinned_refs,
        respect_protected_tht=respect_protected_tht,
        dry_run=dry_run,
        output_path=output_path,
    )
    if not dry_run:
        or_path = (orient_res.get("edit_result") or {}).get("saved_path") or (orient_res.get("edit_result") or {}).get("output_path")
        if or_path:
            working = str(or_path)

    coll_res = resolve_collisions(
        pcb_path=working,
        min_clearance_mm=min_clearance_mm,
        pinned_refs=pinned_refs,
        respect_protected_tht=respect_protected_tht,
        dry_run=dry_run,
        output_path=output_path,
    )
    return {
        "status": "ok",
        "dry_run": dry_run,
        "pcb_path": working,
        "edge_snap": {k: v for k, v in edge_res.items() if k != "edit_result"},
        "orientation_opt": {k: v for k, v in orient_res.items() if k != "edit_result"},
        "collision_resolve": {k: v for k, v in coll_res.items() if k != "edit_result"},
    }


def add_module_standoffs(
    pcb_path: str,
    target_modules: list[str] | None = None,
    drill_mm: float = 2.2,
    keepout_dia_mm: float = 4.8,
    positions: list[dict[str, float]] | None = None,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Place `MountingHole` standoff footprints on the PCB for unsupported mezzanine modules (or explicit `positions`)."""
    import tempfile

    mech = pcb_inspector.check_mechanical_fit(pcb_path)
    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    existing_refs = {str(fp.get("reference", "")) for fp in layout.get("footprints", []) if fp.get("reference")}

    planned: list[dict[str, Any]] = []
    if positions:
        for idx, pt in enumerate(positions, start=1):
            planned.append({"module": "custom", "x": float(pt["x"]), "y": float(pt["y"]), "idx": idx})
    else:
        mez = (mech.get("mezzanine_and_standoff_audit") or {}).get("mezzanine_25d") or {}
        target_set = set(target_modules or [])
        for entry in mez.get("standoff_support") or []:
            mod_ref = str(entry.get("module", ""))
            if target_set and mod_ref not in target_set:
                continue
            if not entry.get("needs_standoff"):
                continue
            for idx, pt in enumerate(entry.get("suggested_standoffs") or [], start=1):
                planned.append({"module": mod_ref, "x": float(pt["x"]), "y": float(pt["y"]), "idx": idx})

    if not planned:
        return {"status": "ok", "dry_run": dry_run, "added_count": 0, "added_standoffs": []}

    next_num = 1
    while f"H_MOD{next_num}" in existing_refs:
        next_num += 1

    with tempfile.TemporaryDirectory(prefix="kicad_standoff_") as tmp:
        fp_name = f"MountingHole_{drill_mm:g}mm_Standoff"
        kr = keepout_dia_mm * 0.5
        fp_file = Path(tmp) / f"{fp_name}.kicad_mod"
        fp_file.write_text(
            f'(footprint "{fp_name}"\n'
            f"\t(version 20260206)\n"
            f'\t(generator "kicad_mcp")\n'
            f'\t(layer "F.Cu")\n'
            f'\t(descr "Module support standoff mounting hole {drill_mm:g}mm")\n'
            f'\t(property "Reference" "REF**" (at 0 {-kr - 1.0:g} 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
            f'\t(property "Value" "Standoff_{drill_mm:g}mm" (at 0 {kr + 1.0:g} 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
            f"\t(attr exclude_from_bom exclude_from_pos_files)\n"
            f'\t(fp_circle (center 0 0) (end {kr:g} 0) (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))\n'
            f'\t(fp_circle (center 0 0) (end {kr:g} 0) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))\n'
            f'\t(pad "" np_thru_hole circle (at 0 0) (size {drill_mm:g} {drill_mm:g}) (drill {drill_mm:g}) (layers "*.Cu" "*.Mask"))\n'
            f")\n",
            encoding="utf-8",
        )

        to_add: list[dict[str, Any]] = []
        added_meta: list[dict[str, Any]] = []
        for item in planned:
            ref = f"H_MOD{next_num}"
            next_num += 1
            to_add.append({
                "fp_path": str(fp_file),
                "reference": ref,
                "value": f"Standoff_{drill_mm:g}mm",
                "x": item["x"],
                "y": item["y"],
                "rotation": 0.0,
            })
            added_meta.append({"reference": ref, "module": item["module"], "x": item["x"], "y": item["y"], "drill_mm": drill_mm})

        add_res = pcb_editor.add_footprints_to_pcb(
            pcb_path=pcb_path,
            footprints=to_add,
            output_path=output_path,
            dry_run=dry_run,
        )

    return {
        "status": add_res.get("status", "ok"),
        "dry_run": dry_run,
        "added_count": len(added_meta),
        "added_standoffs": added_meta,
        "edit_result": add_res,
    }


def place_relative(
    pcb_path: str,
    ref: str,
    anchor_ref: str,
    anchor_pad: str = "",
    side: str = "nearest_free",
    distance_mm: float = 1.5,
    align_rotation: bool = True,
    min_clearance_mm: float = 0.35,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Place `ref` at `distance_mm` relative to `anchor_ref` (or specific `anchor_pad`), collision-free and orientation-aligned."""
    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    board_bbox = layout.get("board_bbox")
    fp_by_ref = {str(fp["reference"]): fp for fp in layout.get("footprints", []) if fp.get("reference")}
    if ref not in fp_by_ref:
        return {"status": "error", "error": f"Target footprint '{ref}' not found on PCB."}
    if anchor_ref not in fp_by_ref:
        return {"status": "error", "error": f"Anchor footprint '{anchor_ref}' not found on PCB."}

    target_fp = fp_by_ref[ref]
    anchor_fp = fp_by_ref[anchor_ref]
    tbox = target_fp["bbox"]
    abox = anchor_fp["bbox"]
    t_hw = (float(tbox["max_x"]) - float(tbox["min_x"])) * 0.5
    t_hh = (float(tbox["max_y"]) - float(tbox["min_y"])) * 0.5
    t_layer = str(target_fp.get("layer", "F.Cu"))

    ax = (float(abox["min_x"]) + float(abox["max_x"])) * 0.5
    ay = (float(abox["min_y"]) + float(abox["max_y"])) * 0.5
    a_hw = (float(abox["max_x"]) - float(abox["min_x"])) * 0.5
    a_hh = (float(abox["max_y"]) - float(abox["min_y"])) * 0.5

    pad_xy: tuple[float, float] | None = None
    if anchor_pad:
        _, tree = pcb_inspector._parse_pcb_file(pcb_path)
        nmap = pcb_inspector._extract_net_map(tree)
        _, all_pads = pcb_inspector._parse_footprints_and_pads(tree, nmap)
        for p in all_pads:
            if str(p["reference"]) == anchor_ref and str(p["pad_number"]) == str(anchor_pad):
                pad_xy = (float(p["x"]), float(p["y"]))
                break

    def _side_candidate(s: str, extra_dist: float) -> tuple[float, float]:
        d = max(0.2, float(distance_mm)) + extra_dist
        if pad_xy is not None:
            px, py = pad_xy
            if s == "north":
                return (px, min(float(abox["min_y"]), py) - t_hh - d)
            if s == "south":
                return (px, max(float(abox["max_y"]), py) + t_hh + d)
            if s == "west":
                return (min(float(abox["min_x"]), px) - t_hw - d, py)
            return (max(float(abox["max_x"]), px) + t_hw + d, py)
        if s == "north":
            return (ax, ay - a_hh - t_hh - d)
        if s == "south":
            return (ax, ay + a_hh + t_hh + d)
        if s == "west":
            return (ax - a_hw - t_hw - d, ay)
        return (ax + a_hw + t_hw + d, ay)

    _, _tree_pr = pcb_inspector._parse_pcb_file(pcb_path)
    _nmap_pr = pcb_inspector._extract_net_map(_tree_pr)
    _, _pads_pr = pcb_inspector._parse_footprints_and_pads(_tree_pr, _nmap_pr)
    tht_refs_pr: set[str] = {
        str(p["reference"])
        for p in _pads_pr
        if "*.Cu" in (p.get("layers") or []) or str(p.get("pad_type", "")) in ("thru_hole", "np_thru_hole")
    }
    t_is_tht = ref in tht_refs_pr

    other_boxes = [
        (str(fp["reference"]), str(fp.get("layer", "F.Cu")), fp["bbox"])
        for fp in layout.get("footprints", [])
        if str(fp.get("reference", "")) != ref and fp.get("bbox")
    ]

    try:
        import spatial_index as _sp_pr
    except ImportError:
        from . import spatial_index as _sp_pr
    sidx_pr = _sp_pr.BoardSpatialIndex(pcb_path)

    def _cand_clear(cx: float, cy: float, hw: float, hh: float) -> bool:
        cand = {"min_x": cx - hw, "max_x": cx + hw, "min_y": cy - hh, "max_y": cy + hh}
        for px_c, py_c in ((cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)):
            if not sidx_pr.point_inside_board(px_c, py_c, margin_mm=0.3):
                return False
        for oref, olyr, obox in other_boxes:
            if olyr != t_layer and (not t_is_tht) and (oref not in tht_refs_pr):
                continue
            if _bbox_overlap_mtv(obox, cand, clearance=min_clearance_mm) is not None:
                return False
        return True

    def _dims_for_side(s_name: str) -> tuple[float, float]:
        if align_rotation:
            if s_name in ("north", "south") and t_hh > t_hw:
                return t_hh, t_hw
            if s_name in ("east", "west") and t_hw > t_hh:
                return t_hh, t_hw
        return t_hw, t_hh

    norm_side = side.strip().lower()
    if norm_side in ("north", "top"):
        sides_order = ["north", "east", "west", "south"]
    elif norm_side in ("south", "bottom"):
        sides_order = ["south", "east", "west", "north"]
    elif norm_side in ("west", "left"):
        sides_order = ["west", "north", "south", "east"]
    elif norm_side in ("east", "right"):
        sides_order = ["east", "north", "south", "west"]
    else:
        if pad_xy is not None:
            dxp, dyp = pad_xy[0] - ax, pad_xy[1] - ay
            if abs(dxp) >= abs(dyp):
                sides_order = ["east" if dxp >= 0 else "west", "north", "south", "west" if dxp >= 0 else "east"]
            else:
                sides_order = ["south" if dyp >= 0 else "north", "east", "west", "north" if dyp >= 0 else "south"]
        else:
            sides_order = ["east", "south", "north", "west"]

    chosen: tuple[float, float, str] | None = None
    for extra in (0.0, 0.8, 1.8, 3.0):
        for s in sides_order:
            eff_hw, eff_hh = _dims_for_side(s)
            cx, cy = _side_candidate(s, extra)
            if _cand_clear(cx, cy, eff_hw, eff_hh):
                chosen = (round(cx, 3), round(cy, 3), s)
                break
        if chosen is not None:
            break

    if chosen is None:
        cx, cy = _side_candidate(sides_order[0], 0.0)
        chosen = (round(cx, 3), round(cy, 3), sides_order[0])

    cur_rot = float(target_fp["position"].get("rotation", 0.0)) % 360.0
    final_rot = cur_rot
    if align_rotation:
        if chosen[2] in ("north", "south") and t_hh > t_hw:
            final_rot = (cur_rot + 90.0) % 360.0
        elif chosen[2] in ("east", "west") and t_hw > t_hh:
            final_rot = (cur_rot + 90.0) % 360.0

    placement = {ref: {"x": chosen[0], "y": chosen[1], "rotation": round(final_rot, 1), "anchor": "center"}}
    edit_res = pcb_editor.edit_pcb_layout(
        pcb_path=pcb_path,
        footprint_placements=placement,
        output_path=output_path,
        dry_run=dry_run,
    )
    return {
        "status": edit_res.get("status", "ok"),
        "dry_run": dry_run,
        "ref": ref,
        "anchor_ref": anchor_ref,
        "anchor_pad": anchor_pad or None,
        "placed_side": chosen[2],
        "placement": placement[ref],
        "saved_path": edit_res.get("saved_path"),
    }


def place_cluster(
    pcb_path: str,
    refs: list[str],
    origin_x: float,
    origin_y: float,
    spacing_mm: float = 1.0,
    max_width_mm: float = 35.0,
    layer: str | None = None,
    dry_run: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Pack a functional group of components into a compact cluster avoiding existing parts (cross-layer THT), cutouts, and keepouts."""
    try:
        import spatial_index
        from core.rule_engine import _extract_keepout_zones, _point_in_polygon
    except ImportError:
        from . import spatial_index
        from .core.rule_engine import _extract_keepout_zones, _point_in_polygon

    layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
    fp_by_ref = {str(fp["reference"]): fp for fp in layout.get("footprints", []) if fp.get("reference")}
    board_bbox = layout.get("board_bbox")
    sidx_cl = spatial_index.BoardSpatialIndex(pcb_path)
    keepouts_cl = _extract_keepout_zones(sidx_cl.tree)
    tht_refs_cl: set[str] = {
        str(p["reference"])
        for p in sidx_cl.pads
        if "*.Cu" in (p.get("layers") or []) or str(p.get("pad_type", "")) in ("thru_hole", "np_thru_hole")
    }
    cluster_set = {str(r) for r in refs}
    fixed_obstacles: list[tuple[str, str, dict[str, float]]] = [
        (str(fp["reference"]), str(fp.get("layer", "F.Cu")), fp["bbox"])
        for fp in layout.get("footprints", [])
        if str(fp.get("reference", "")) not in cluster_set and fp.get("bbox")
    ]
    placed_boxes: list[tuple[str, str, dict[str, float]]] = []

    def _slot_clear(cx: float, cy: float, w: float, h: float, ref_name: str, target_lyr: str) -> bool:
        hw, hh = w * 0.5, h * 0.5
        cand = {"min_x": cx - hw, "max_x": cx + hw, "min_y": cy - hh, "max_y": cy + hh}
        if not sidx_cl.point_inside_board(cx, cy, margin_mm=0.4):
            return False
        for px, py in ((cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)):
            if not sidx_cl.point_inside_board(px, py, margin_mm=0.2):
                return False
        for ko in keepouts_cl:
            if not ko["flags"].get("footprints"):
                continue
            k_lyrs = ko.get("layers") or []
            if k_lyrs and "*.Cu" not in k_lyrs and target_lyr not in k_lyrs and not ("F&B.Cu" in k_lyrs and target_lyr in ("F.Cu", "B.Cu")):
                continue
            if any(
                _point_in_polygon(px, py, ko["polygon"])
                for px, py in ((cx, cy), (cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh))
            ):
                return False
        is_tht = ref_name in tht_refs_cl
        for oref, olyr, obox in fixed_obstacles + placed_boxes:
            if olyr != target_lyr and (not is_tht) and (oref not in tht_refs_cl):
                continue
            if _bbox_overlap_mtv(obox, cand, clearance=max(0.3, float(spacing_mm) * 0.5)) is not None:
                return False
        return True

    placements: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    cur_x = float(origin_x)
    cur_y = float(origin_y)
    row_h = 0.0
    max_x_limit = float(origin_x) + max(5.0, float(max_width_mm))
    max_y_limit = float(board_bbox["max_y"]) - 1.0 if board_bbox else float(origin_y) + 120.0
    if board_bbox:
        max_x_limit = min(max_x_limit, float(board_bbox["max_x"]) - 1.0)

    for ref in refs:
        if ref not in fp_by_ref:
            missing.append(ref)
            continue
        box = fp_by_ref[ref]["bbox"]
        w = max(1.0, float(box["max_x"]) - float(box["min_x"]))
        h = max(1.0, float(box["max_y"]) - float(box["min_y"]))
        target_lyr = str(layer) if layer else str(fp_by_ref[ref].get("layer", "F.Cu"))

        # Advance across rows/columns until slot clears fixed parts, THTs, cutouts, and keepouts
        chosen_xy: tuple[float, float] | None = None
        tx, ty, rh = cur_x, cur_y, row_h
        for _ in range(120):
            if tx > float(origin_x) and tx + w > max_x_limit:
                tx = float(origin_x)
                ty += max(rh, h) + float(spacing_mm)
                rh = 0.0
            if ty + h > max_y_limit:
                break
            cx_c, cy_c = round(tx + w * 0.5, 3), round(ty + h * 0.5, 3)
            if _slot_clear(cx_c, cy_c, w, h, ref, target_lyr):
                chosen_xy = (cx_c, cy_c)
                cur_x = tx + w + float(spacing_mm)
                cur_y = ty
                row_h = max(rh, h)
                break
            tx += max(2.0, float(spacing_mm))
        if chosen_xy is None:
            if cur_x > float(origin_x) and cur_x + w > max_x_limit:
                cur_x = float(origin_x)
                cur_y += row_h + float(spacing_mm)
                row_h = 0.0
            chosen_xy = (round(cur_x + w * 0.5, 3), round(cur_y + h * 0.5, 3))
            cur_x += w + float(spacing_mm)
            row_h = max(row_h, h)

        cx, cy = chosen_xy
        entry: dict[str, Any] = {"x": cx, "y": cy, "anchor": "center"}
        if layer:
            entry["layer"] = layer
        placements[ref] = entry
        placed_boxes.append((ref, target_lyr, {"min_x": cx - w * 0.5, "max_x": cx + w * 0.5, "min_y": cy - h * 0.5, "max_y": cy + h * 0.5}))

    if not placements:
        return {"status": "error", "error": f"No matching references found for cluster: {missing}"}

    edit_res = pcb_editor.edit_pcb_layout(
        pcb_path=pcb_path,
        footprint_placements=placements,
        output_path=output_path,
        dry_run=dry_run,
    )
    return {
        "status": edit_res.get("status", "ok"),
        "dry_run": dry_run,
        "placed_count": len(placements),
        "placed_refs": sorted(placements),
        "missing_refs": missing,
        "placements": placements,
        "saved_path": edit_res.get("saved_path"),
    }
