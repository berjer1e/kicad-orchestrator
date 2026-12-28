"""Generic parametric KiCad 10 footprint/symbol builder from datasheet dimensions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .footprint_gen import (
    GENERATOR_NAME,
    GENERATOR_VERSION,
    KICAD_MOD_VERSION,
    _det_uuid,
    _esc,
    _fmt,
    _fp_rect_lines,
    _pad_sexpr,
    _property,
    build_footprint_sexpr,
)
from .spice_gen import generate_spice_model_file
from .symbol_gen import KICAD_SYM_VERSION, build_symbol_sexpr
from .templates import ModuleSpec, PinSpec
from .vrml_gen import generate_vrml_file


def _build_pin_specs(spec: dict[str, Any]) -> tuple[tuple[PinSpec, ...], float, float, str]:
    """Build `(pins, body_w, body_h, attr)` from standard package family or custom pin list."""
    pkg = str(spec.get("package_type", "custom")).strip().lower()
    raw_pins = spec.get("pins")

    if pkg == "custom" or isinstance(raw_pins, list):
        if not isinstance(raw_pins, list) or not raw_pins:
            raise ValueError("Custom package requires a non-empty 'pins' list.")
        pins: list[PinSpec] = []
        for idx, item in enumerate(raw_pins, start=1):
            pins.append(
                PinSpec(
                    number=str(item.get("number", idx)),
                    name=str(item.get("name", f"P{idx}")),
                    x=float(item.get("x", 0.0)),
                    y=float(item.get("y", 0.0)),
                    electrical_type=str(item.get("electrical_type", "passive")),
                    side=str(item.get("side", "left")),
                    shape=str(item.get("shape", "rect" if idx == 1 else "circle")),
                    pad_w=float(item["pad_w"]) if item.get("pad_w") is not None else None,
                    pad_h=float(item["pad_h"]) if item.get("pad_h") is not None else None,
                    drill=float(item["drill"]) if item.get("drill") is not None else None,
                    slot_w=float(item["slot_w"]) if item.get("slot_w") is not None else None,
                    slot_h=float(item["slot_h"]) if item.get("slot_h") is not None else None,
                    pad_type=str(item["pad_type"]) if item.get("pad_type") else None,
                )
            )
        xs = [p.x for p in pins]
        ys = [p.y for p in pins]
        body_w = float(spec.get("body_width", max(4.0, (max(xs) - min(xs)) + 2.54)))
        body_h = float(spec.get("body_height", max(4.0, (max(ys) - min(ys)) + 2.54)))
        attr = str(spec.get("attr", "through_hole" if float(spec.get("drill", 0.8)) > 0 else "smd"))
        return tuple(pins), body_w, body_h, attr

    pin_count = int(raw_pins or spec.get("pin_count", 0))
    if pin_count <= 0:
        raise ValueError("'pin_count' (or integer 'pins') must be > 0.")

    if pkg in ("dip", "header"):
        cols = int(spec.get("rows", 2 if pkg == "dip" else 1))
        pitch_y = float(spec.get("pitch_y", spec.get("pitch", 2.54)))
        pitch_x = float(spec.get("row_spacing", spec.get("pitch_x", 7.62 if pkg == "dip" else 2.54)))
        per_col = max(1, (pin_count + cols - 1) // cols)
        y0 = -((per_col - 1) * pitch_y) / 2.0
        x0 = -((cols - 1) * pitch_x) / 2.0
        pins_list: list[PinSpec] = []
        for i in range(pin_count):
            col = i // per_col if pkg == "dip" else i % cols
            row = i % per_col if pkg == "dip" else i // cols
            if pkg == "dip" and col == 1:
                row = (per_col - 1) - row
            pins_list.append(
                PinSpec(
                    number=str(i + 1),
                    name=f"P{i + 1}",
                    x=round(x0 + col * pitch_x, 4),
                    y=round(y0 + row * pitch_y, 4),
                    side="left" if col == 0 else "right",
                    shape="rect" if i == 0 else "circle",
                )
            )
        body_w = float(spec.get("body_width", max(2.54, (cols - 1) * pitch_x + 2.54)))
        body_h = float(spec.get("body_height", max(2.54, (per_col - 1) * pitch_y + 2.54)))
        return tuple(pins_list), body_w, body_h, str(spec.get("attr", "through_hole"))

    if pkg in ("soic", "sop", "ssop"):
        if pin_count % 2 != 0:
            raise ValueError(f"Package '{pkg}' requires an even pin_count.")
        half = pin_count // 2
        pitch = float(spec.get("pitch", 1.27))
        span = float(spec.get("row_spacing", spec.get("span_x", 5.4)))
        y0 = -((half - 1) * pitch) / 2.0
        pins_list = []
        for i in range(half):
            pins_list.append(PinSpec(str(i + 1), f"P{i + 1}", round(-span / 2.0, 4), round(y0 + i * pitch, 4), side="left", shape="roundrect"))
        for i in range(half):
            pins_list.append(PinSpec(str(half + i + 1), f"P{half + i + 1}", round(span / 2.0, 4), round(-y0 - i * pitch, 4), side="right", shape="roundrect"))
        body_w = float(spec.get("body_width", max(3.0, span - 1.5)))
        body_h = float(spec.get("body_height", max(3.0, (half - 1) * pitch + 1.5)))
        return tuple(pins_list), body_w, body_h, "smd"

    if pkg in ("qfp", "lqfp", "qfn", "dfn"):
        if pin_count % 4 != 0:
            raise ValueError(f"Package '{pkg}' requires pin_count divisible by 4.")
        side_n = pin_count // 4
        pitch = float(spec.get("pitch", 0.5))
        span_x = float(spec.get("span_x", spec.get("row_spacing", side_n * pitch + 2.0)))
        span_y = float(spec.get("span_y", span_x))
        offset0 = -((side_n - 1) * pitch) / 2.0
        pins_list = []
        for i in range(side_n):
            pins_list.append(PinSpec(str(i + 1), f"P{i + 1}", round(-span_x / 2.0, 4), round(offset0 + i * pitch, 4), side="left", shape="roundrect"))
        for i in range(side_n):
            pins_list.append(PinSpec(str(side_n + i + 1), f"P{side_n + i + 1}", round(offset0 + i * pitch, 4), round(span_y / 2.0, 4), side="bottom", shape="roundrect"))
        for i in range(side_n):
            pins_list.append(PinSpec(str(2 * side_n + i + 1), f"P{2 * side_n + i + 1}", round(span_x / 2.0, 4), round(-offset0 - i * pitch, 4), side="right", shape="roundrect"))
        for i in range(side_n):
            pins_list.append(PinSpec(str(3 * side_n + i + 1), f"P{3 * side_n + i + 1}", round(-offset0 - i * pitch, 4), round(-span_y / 2.0, 4), side="top", shape="roundrect"))
        if pkg in ("qfn", "dfn") and float(spec.get("ep_width", 0.0)) > 0 and float(spec.get("ep_height", 0.0)) > 0:
            pins_list.append(
                PinSpec(
                    str(pin_count + 1),
                    "EP",
                    0.0,
                    0.0,
                    electrical_type="power_in",
                    side="bottom",
                    shape="rect",
                    pad_w=float(spec["ep_width"]),
                    pad_h=float(spec["ep_height"]),
                    pad_type="smd",
                )
            )
        body_w = float(spec.get("body_width", max(2.0, span_x - 1.0)))
        body_h = float(spec.get("body_height", max(2.0, span_y - 1.0)))
        return tuple(pins_list), body_w, body_h, "smd"

    if pkg in ("radial", "axial", "two_pin"):
        pitch = float(spec.get("pitch", 2.54))
        pins_list = [
            PinSpec("1", "1", round(-pitch / 2.0, 4), 0.0, side="left", shape="rect"),
            PinSpec("2", "2", round(pitch / 2.0, 4), 0.0, side="right", shape="circle"),
        ]
        body_w = float(spec.get("body_width", max(3.0, pitch + 2.5)))
        body_h = float(spec.get("body_height", max(3.0, pitch + 2.5)))
        return tuple(pins_list), body_w, body_h, str(spec.get("attr", "through_hole"))

    if pkg == "mezzanine":
        cols = int(spec.get("rows", 1))
        pitch_y = float(spec.get("pitch_y", spec.get("pitch", 2.54)))
        pitch_x = float(spec.get("row_spacing", spec.get("pitch_x", 2.54)))
        per_col = max(1, (pin_count + cols - 1) // cols)
        y0 = -((per_col - 1) * pitch_y) / 2.0
        x0 = -((cols - 1) * pitch_x) / 2.0
        pins_list = []
        for i in range(pin_count):
            col = i % cols
            row = i // cols
            pins_list.append(
                PinSpec(
                    number=str(i + 1),
                    name=f"P{i + 1}",
                    x=round(x0 + col * pitch_x, 4),
                    y=round(y0 + row * pitch_y, 4),
                    side="left" if col == 0 else "right",
                    shape="rect" if i == 0 else "circle",
                )
            )
        body_w = float(spec.get("body_width", max(15.0, (cols - 1) * pitch_x + 15.0)))
        body_h = float(spec.get("body_height", max(15.0, (per_col - 1) * pitch_y + 6.0)))
        return tuple(pins_list), body_w, body_h, str(spec.get("attr", "through_hole"))

    raise ValueError(f"Unsupported package_type '{pkg}'. Use: dip, header, soic, qfp, qfn, radial, mezzanine, custom.")


def build_mezzanine_footprint_sexpr(
    mod_spec: ModuleSpec,
    standoff_height_mm: float = 8.5,
    body_offset_x: float = 0.0,
    body_offset_y: float = 0.0,
    mounting_holes: list[dict[str, Any]] | None = None,
) -> str:
    """Build a 2.5D mezzanine KiCad 10 footprint: `F.CrtYd` around pins/standoffs only, full body on `F.Fab`/`User.Drawings`."""
    hw = mod_spec.board_width / 2.0
    hh = mod_spec.board_height / 2.0
    bx1, bx2 = body_offset_x - hw, body_offset_x + hw
    by1, by2 = body_offset_y - hh, body_offset_y + hh
    scope = f"mez_{mod_spec.name}_{len(mod_spec.pins)}_{_fmt(mod_spec.board_width)}x{_fmt(mod_spec.board_height)}"

    pad_r = mod_spec.pad_size / 2.0
    px1 = min(p.x for p in mod_spec.pins) - pad_r - 0.5
    px2 = max(p.x for p in mod_spec.pins) + pad_r + 0.5
    py1 = min(p.y for p in mod_spec.pins) - pad_r - 0.5
    py2 = max(p.y for p in mod_spec.pins) + pad_r + 0.5

    parts: list[str] = [
        f'(footprint "{_esc(mod_spec.name)}"',
        f"\t(version {KICAD_MOD_VERSION})",
        f'\t(generator "{GENERATOR_NAME}")',
        f'\t(generator_version "{GENERATOR_VERSION}")',
        '\t(layer "F.Cu")',
        f'\t(descr "{_esc(mod_spec.description)} (Mezzanine Z={_fmt(standoff_height_mm)}mm; low SMD allowed under F.Fab)")',
        f'\t(tags "{_esc(mod_spec.tags)} mezzanine")',
        _property("Reference", "MOD**", body_offset_x, by1 - 1.2, "F.SilkS", 1.0, scope),
        _property("Value", mod_spec.name, body_offset_x, by2 + 1.2, "F.Fab", 1.0, scope),
        _property("Mezzanine_Height_mm", _fmt(standoff_height_mm), body_offset_x, body_offset_y, "F.Fab", 1.0, scope, hide=True, unlocked=True),
        _property("Datasheet", mod_spec.datasheet, 0.0, 0.0, "F.Fab", 1.27, scope, hide=True, unlocked=True),
        f"\t(attr {mod_spec.attr})",
        "\t(duplicate_pad_numbers_are_jumpers no)",
    ]

    # Full module body projection on F.Fab and User.Drawings (NOT F.CrtYd, so low SMD can sit underneath)
    parts.extend(_fp_rect_lines(bx1, by1, bx2, by2, "F.Fab", 0.12, scope, "fab_body"))
    parts.extend(_fp_rect_lines(bx1, by1, bx2, by2, "User.Drawings", 0.12, scope, "user_body"))

    # Pin-header-only courtyard on F.CrtYd
    parts.extend(_fp_rect_lines(px1, py1, px2, py2, "F.CrtYd", 0.05, scope, "pin_courtyard"))

    for pin in mod_spec.pins:
        parts.append(_pad_sexpr(pin, mod_spec, scope))

    # Optional standoff / mounting holes inside the module footprint
    for idx, hole in enumerate(mounting_holes or [], start=1):
        hx = float(hole.get("x", 0.0))
        hy = float(hole.get("y", 0.0))
        hdrill = float(hole.get("drill", 2.2))
        kdia = float(hole.get("keepout_dia", max(hdrill + 2.5, 4.8)))
        kr = kdia * 0.5
        uid = _det_uuid(scope, f"npth_{idx}")
        parts.append(
            f'\t(pad "" np_thru_hole circle\n'
            f'\t\t(at {_fmt(hx)} {_fmt(hy)})\n'
            f'\t\t(size {_fmt(hdrill)} {_fmt(hdrill)})\n'
            f'\t\t(drill {_fmt(hdrill)})\n'
            f'\t\t(layers "*.Cu" "*.Mask")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)'
        )
        parts.extend(_fp_rect_lines(hx - kr, hy - kr, hx + kr, hy + kr, "F.CrtYd", 0.05, scope, f"standoff_crtyd_{idx}"))

    parts.append(")")
    return "\n".join(parts) + "\n"


def _attach_model_3d(fp_text: str, model_path: str) -> str:
    """Insert a KiCad 10 `(model ...)` node before the closing parenthesis of a footprint S-expression."""
    if not model_path or "(model " in fp_text:
        return fp_text
    close_i = fp_text.rfind(")")
    if close_i == -1:
        return fp_text
    model_blk = (
        f'\t(model "{_esc(model_path)}"\n'
        f"\t\t(offset (xyz 0 0 0))\n"
        f"\t\t(scale (xyz 1 1 1))\n"
        f"\t\t(rotate (xyz 0 0 0))\n"
        f"\t)\n"
    )
    return fp_text[:close_i] + model_blk + fp_text[close_i:]


def generate_parametric_component(
    spec: dict[str, Any],
    output_dir: str,
    kind: str = "both",
) -> dict[str, Any]:
    """Generate a matched 4-file component bundle: `.kicad_mod`, `.kicad_sym`, `.wrl` (3D), and `.lib` (SPICE)."""
    name = str(spec.get("name", "")).strip()
    if not name:
        return {"status": "error", "error": "Parametric spec requires a non-empty 'name'."}

    try:
        pins, body_w, body_h, attr = _build_pin_specs(spec)
    except Exception as exc:
        return {"status": "error", "error": str(exc)}

    drill = float(spec.get("drill", 0.0 if attr == "smd" else 0.9))
    pitch_val = float(spec.get("pitch", spec.get("pitch_y", 1.27)))
    default_smd_pad = round(max(0.25, min(1.2, pitch_val * 0.62)), 3)
    pad_size = float(spec.get("pad_size", spec.get("pad_width", default_smd_pad if attr == "smd" else 1.7)))
    final_w = max(body_w, float(spec.get("overhang_width", 0.0)))
    final_h = max(body_h, float(spec.get("overhang_height", 0.0)))
    is_mez = str(spec.get("package_type", "")).strip().lower() == "mezzanine" or bool(spec.get("mezzanine", False))
    want_3d = bool(spec.get("generate_3d", True))
    want_spice = bool(spec.get("generate_spice", True))
    explicit_model = str(spec.get("model_3d", "")).strip()

    mod_spec = ModuleSpec(
        name=name,
        display_name=str(spec.get("display_name", name)),
        category=str(spec.get("package_type", "Custom")),
        description=str(spec.get("description", f"Parametric {name}")),
        tags=str(spec.get("tags", name)),
        board_width=final_w,
        board_height=final_h,
        drill=drill,
        pad_size=pad_size,
        pins=pins,
        attr=attr,
        reference_prefix=str(spec.get("reference_prefix", "U")),
        datasheet=str(spec.get("datasheet", "")),
        model_3d=explicit_model or (f"${{KIPRJMOD}}/models/{name}.wrl" if want_3d else ""),
    )

    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    lib_name = str(spec.get("lib_name", "Project_Local")).strip() or "Project_Local"
    norm_kind = kind.strip().lower()
    if norm_kind not in ("footprint", "symbol", "both", "model", "spice", "all"):
        return {"status": "error", "error": f"Unsupported kind '{kind}'. Use: footprint, symbol, both, model, spice, all."}

    result: dict[str, Any] = {
        "status": "ok",
        "name": name,
        "package_type": spec.get("package_type", "custom"),
        "pin_count": len(pins),
    }

    if want_3d and norm_kind in ("footprint", "both", "model", "all") and not explicit_model:
        result["model_3d"] = generate_vrml_file(
            mod_spec,
            str(out_dir / "models"),
            body_height_mm=float(spec.get("body_height_z", spec.get("height_mm", 1.6))),
            is_mezzanine=is_mez,
            standoff_height_mm=float(spec.get("standoff_height_mm", 8.5)),
            body_offset_x=float(spec.get("body_offset_x", 0.0)),
            body_offset_y=float(spec.get("body_offset_y", 0.0)),
            mounting_holes=spec.get("mounting_holes"),
        )

    sim_props: dict[str, str] | None = None
    if want_spice and norm_kind in ("symbol", "both", "spice", "all"):
        spice_res = generate_spice_model_file(
            mod_spec,
            str(out_dir / "spice"),
            spice_cfg=spec.get("spice") if isinstance(spec.get("spice"), dict) else None,
        )
        result["spice"] = spice_res
        sim_props = spice_res.get("sim_properties")

    if norm_kind in ("footprint", "both", "all"):
        fp_file = out_dir / f"{name}.kicad_mod"
        if is_mez:
            fp_text = build_mezzanine_footprint_sexpr(
                mod_spec,
                standoff_height_mm=float(spec.get("standoff_height_mm", 8.5)),
                body_offset_x=float(spec.get("body_offset_x", 0.0)),
                body_offset_y=float(spec.get("body_offset_y", 0.0)),
                mounting_holes=spec.get("mounting_holes"),
            )
        else:
            fp_text = build_footprint_sexpr(mod_spec)
        fp_text = _attach_model_3d(fp_text, mod_spec.model_3d)
        fp_file.write_text(fp_text, encoding="utf-8")
        result["footprint"] = {
            "status": "ok",
            "module": name,
            "file_path": str(fp_file),
            "kicad_version": KICAD_MOD_VERSION,
            "pad_count": len(pins),
            "mezzanine": is_mez,
            "model_3d": mod_spec.model_3d or None,
        }

    if norm_kind in ("symbol", "both", "all"):
        sym_file = out_dir / f"{name}.kicad_sym"
        footprint_ref = str(spec.get("footprint_ref") or f"{lib_name}:{name}")
        sym_file.write_text(
            build_symbol_sexpr(mod_spec, footprint_ref=footprint_ref, sim_properties=sim_props),
            encoding="utf-8",
        )
        result["symbol"] = {
            "status": "ok",
            "symbol_name": name,
            "file_path": str(sym_file),
            "kicad_version": KICAD_SYM_VERSION,
            "pin_count": len(pins),
            "footprint_ref": footprint_ref,
            "has_spice_model": bool(sim_props),
        }

    return result
