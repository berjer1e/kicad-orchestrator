"""Deterministic KiCad 10 schematic generator with valid unit symbols, 2.54mm grid auto-layout, and outward wire stubs."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any


VERSION = "20260306"
GRID_MM = 2.54


def _uid() -> str:
    """Return a new UUID4 string."""
    return str(uuid.uuid4())


def _fmt(value: float) -> str:
    """Format a coordinate value without trailing zeros."""
    return f"{float(value):.4f}".rstrip("0").rstrip(".") or "0"


def _snap(value: float) -> float:
    """Snap a millimeter coordinate to the nearest `2.54 mm` (100 mil) KiCad schematic grid."""
    return round(round(float(value) / GRID_MM) * GRID_MM, 4)


def _esc(value: str) -> str:
    """Escape backslashes and double quotes for S-expression strings."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _font() -> str:
    """Return standard `1.27 mm` KiCad schematic font block."""
    return "\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)"


def _property(name: str, value: str, x: float, y: float, hidden: bool = False) -> str:
    """Format a schematic `(property ...)` S-expression block."""
    hide = "\n\t\t\t(hide yes)" if hidden else ""
    return (
        f'\t\t(property "{_esc(name)}" "{_esc(value)}"\n'
        f"\t\t\t(at {_fmt(x)} {_fmt(y)} 0)\n"
        "\t\t\t(show_name no)\n"
        "\t\t\t(do_not_autoplace no)"
        f"{hide}\n"
        f"\t\t\t(effects\n{_font()}\n\t\t\t)\n"
        "\t\t)"
    )


def _pin(pin: dict[str, Any], x: float, y: float, angle: int) -> str:
    """Format a symbol `(pin ...)` definition in symbol-local coordinates."""
    number = _esc(str(pin["number"]))
    name = _esc(str(pin.get("name", number)))
    electrical = str(pin.get("electrical_type", "passive"))
    return (
        f"\t\t\t\t(pin {electrical} line\n"
        f"\t\t\t\t\t(at {_fmt(x)} {_fmt(y)} {angle})\n"
        "\t\t\t\t\t(length 5.08)\n"
        f'\t\t\t\t\t(name "{name}"\n'
        f"\t\t\t\t\t\t(effects\n{_font()}\n\t\t\t\t\t\t)\n"
        "\t\t\t\t\t)\n"
        f'\t\t\t\t\t(number "{number}"\n'
        f"\t\t\t\t\t\t(effects\n{_font()}\n\t\t\t\t\t\t)\n"
        "\t\t\t\t\t)\n"
        "\t\t\t\t)"
    )


def _symbol_definition(lib_id: str, value: str, pins: list[dict[str, Any]]) -> str:
    """Emit a KiCad 10 `(symbol ...)` library definition with unprefixed `_0_1` / `_1_1` unit sub-symbols."""
    unit_base = lib_id.split(":", 1)[-1]
    left = [pin for index, pin in enumerate(pins) if index % 2 == 0]
    right = [pin for index, pin in enumerate(pins) if index % 2 == 1]
    height = max(5.08, (max(len(left), len(right)) + 1) * 2.54)
    blocks: list[str] = [
        f'\t\t(symbol "{_esc(lib_id)}"',
        "\t\t\t(exclude_from_sim no)",
        "\t\t\t(in_bom yes)",
        "\t\t\t(on_board yes)",
        "\t\t\t(in_pos_files yes)",
        "\t\t\t(duplicate_pin_numbers_are_jumpers no)",
        _property("Reference", "U", -7.62, height + 2.54),
        _property("Value", value, 0, -height - 2.54),
        _property("Footprint", "", 0, 0, True),
        _property("Datasheet", "", 0, 0, True),
        _property("Description", "", 0, 0, True),
        f'\t\t\t(symbol "{_esc(unit_base)}_0_1"',
        "\t\t\t\t(rectangle",
        f"\t\t\t\t\t(start -7.62 {_fmt(height)})",
        f"\t\t\t\t\t(end 7.62 -{_fmt(height)})",
        "\t\t\t\t\t(stroke (width 0.254) (type default))",
        "\t\t\t\t\t(fill (type background))",
        "\t\t\t\t)",
        "\t\t\t)",
        f'\t\t\t(symbol "{_esc(unit_base)}_1_1"',
    ]
    for index, pin in enumerate(left):
        blocks.append(_pin(pin, -12.7, (len(left) - 1 - index) * 2.54, 0))
    for index, pin in enumerate(right):
        blocks.append(_pin(pin, 12.7, (len(right) - 1 - index) * 2.54, 180))
    blocks.extend(["\t\t\t)", "\t\t\t(embedded_fonts no)", "\t\t)"])
    return "\n".join(blocks)


def _auto_place_components(components: list[dict[str, Any]], start_y: float = 38.1) -> dict[str, tuple[float, float]]:
    """Assign `2.54 mm`-grid-aligned `(x, y)` coordinates to components, auto-tiling any without explicit `at`."""
    coords: dict[str, tuple[float, float]] = {}
    col_x = [45.72, 106.68, 167.64, 228.60]
    col_y = [_snap(start_y) for _ in col_x]
    auto_idx = 0

    for comp in components:
        ref = str(comp["reference"])
        if "at" in comp and isinstance(comp["at"], (list, tuple)) and len(comp["at"]) >= 2:
            coords[ref] = (_snap(float(comp["at"][0])), _snap(float(comp["at"][1])))
            continue
        pins = comp.get("pins", [])
        n_rows = max(2, (len(pins) + 1) // 2)
        sym_half_h = _snap(max(5.08, (n_rows + 1) * 2.54))
        c_idx = auto_idx % len(col_x)
        auto_idx += 1
        cy = _snap(col_y[c_idx] + sym_half_h)
        coords[ref] = (col_x[c_idx], cy)
        col_y[c_idx] = _snap(cy + sym_half_h + 12.7)
    return coords


def _instance(
    project_uuid: str,
    project_name: str,
    component: dict[str, Any],
    lib_id: str,
    pin_uuids: dict[str, str],
    xy: tuple[float, float],
) -> str:
    """Emit a placed `(symbol ...)` instance block on the schematic sheet."""
    reference = str(component["reference"])
    value = str(component.get("value", lib_id.split(":")[-1]))
    x, y = xy
    pins = component["pins"]
    n_side = max(1, (len(pins) + 1) // 2)
    half_h = max(5.08, (n_side + 1) * 2.54)
    footprint = str(component.get("footprint", ""))
    lines = [
        "\t(symbol",
        f'\t\t(lib_id "{_esc(lib_id)}")',
        f"\t\t(at {_fmt(x)} {_fmt(y)} 0)",
        "\t\t(unit 1)",
        "\t\t(body_style 1)",
        "\t\t(exclude_from_sim no)",
        "\t\t(in_bom yes)",
        "\t\t(on_board yes)",
        "\t\t(in_pos_files yes)",
        "\t\t(dnp no)",
        "\t\t(fields_autoplaced yes)",
        f'\t\t(uuid "{_uid()}")',
        _property("Reference", reference, float(x), _snap(float(y) - half_h - 2.54)),
        _property("Value", value, float(x), _snap(float(y) + half_h + 2.54)),
        _property("Footprint", footprint, float(x), float(y), True),
        _property("Datasheet", str(component.get("datasheet", "")), float(x), float(y), True),
        _property("Description", str(component.get("description", "")), float(x), float(y), True),
    ]
    for pin in pins:
        number = str(pin["number"])
        lines.extend([f'\t\t(pin "{_esc(number)}"', f'\t\t\t(uuid "{pin_uuids[number]}")', "\t\t)"])
    lines.extend(
        [
            "\t\t(instances",
            f'\t\t\t(project "{_esc(project_name)}"',
            f'\t\t\t\t(path "/{project_uuid}"',
            f'\t\t\t\t\t(reference "{_esc(reference)}")',
            "\t\t\t\t\t(unit 1)",
            "\t\t\t\t)",
            "\t\t\t)",
            "\t\t)",
            "\t)",
        ]
    )
    return "\n".join(lines)


def _label(name: str, x: float, y: float, angle: int = 0) -> str:
    """Format a schematic net `(label ...)` block oriented outward from the wire stub."""
    return (
        f'\t(label "{_esc(name)}"\n'
        f"\t\t(at {_fmt(x)} {_fmt(y)} {angle})\n"
        "\t\t(fields_autoplaced yes)\n"
        "\t\t(effects\n"
        "\t\t\t(font\n"
        "\t\t\t\t(size 1.27 1.27)\n"
        "\t\t\t)\n"
        "\t\t)\n"
        f'\t\t(uuid "{_uid()}")\n'
        "\t)"
    )


def _extract_balanced_symbol_block(text: str, sym_name: str) -> str | None:
    """Extract a top-level `(symbol "<sym_name>" ...)` S-expression block from a `.kicad_sym` file."""
    target = f'(symbol "{sym_name}"'
    pos = text.find(target)
    if pos == -1:
        return None
    depth = 0
    quoted = False
    escaped = False
    n = len(text)
    for j in range(pos, n):
        ch = text[j]
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[pos : j + 1]
    return None


def _parse_symbol_pins(sym_block: str) -> dict[str, tuple[float, float, int]]:
    """Parse `{pin_number: (local_x, local_y, angle)}` from a KiCad `.kicad_sym` symbol block."""
    pins: dict[str, tuple[float, float, int]] = {}
    pin_re = re.compile(
        r'\(pin\s+[a-z_]+\s+[a-z_]+\s+[\s\S]*?\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)[\s\S]*?\(number\s+"([^"]+)"',
        re.IGNORECASE,
    )
    for m in pin_re.finditer(sym_block):
        lx, ly, ang, num = float(m.group(1)), float(m.group(2)), int(round(float(m.group(3)))) % 360, m.group(4)
        pins[num] = (lx, ly, ang)
    return pins


def _load_kicad_lib_symbol(
    lib_id: str,
    project_dir: Path | None = None,
) -> tuple[str, dict[str, tuple[float, float, int]]] | None:
    """Load and adapt a real KiCad `.kicad_sym` symbol for embedding in `(lib_symbols ...)`."""
    if ":" not in lib_id:
        return None
    lib_name, sym_name = lib_id.split(":", 1)
    if not lib_name or not sym_name or lib_name == "Orchestrator":
        return None

    try:
        try:
            import library_manager
        except ImportError:
            from . import library_manager
        locations = library_manager._collect_library_locations("symbol", str(project_dir) if project_dir else "")
    except Exception:
        return None

    sym_file: Path | None = None
    for lname, lpath, _src in locations:
        if lname == lib_name and lpath.is_file():
            sym_file = lpath
            break
    if sym_file is None:
        return None

    text = sym_file.read_text(encoding="utf-8", errors="replace")
    raw_block = _extract_balanced_symbol_block(text, sym_name)
    if not raw_block:
        return None

    # Resolve single-level `(extends "Parent")` symbols when needed
    ext_m = re.search(r'\(extends\s+"([^"]+)"\)', raw_block)
    if ext_m:
        parent_name = ext_m.group(1)
        parent_block = _extract_balanced_symbol_block(text, parent_name)
        if not parent_block:
            return None
        raw_block = parent_block.replace(f'(symbol "{parent_name}"', f'(symbol "{sym_name}"', 1)
        raw_block = raw_block.replace(f'(symbol "{parent_name}_', f'(symbol "{sym_name}_')

    pins = _parse_symbol_pins(raw_block)
    if not pins:
        return None

    adapted = raw_block.replace(f'(symbol "{sym_name}"', f'(symbol "{_esc(lib_id)}"', 1)
    indented = "\n".join("\t\t" + ln if ln.strip() else ln for ln in adapted.splitlines())
    return indented, pins


def _compute_pin_sheet_endpoints(
    components: list[dict[str, Any]],
    comp_xy: dict[str, tuple[float, float]],
    real_symbol_pins: dict[str, dict[str, tuple[float, float, int]]] | None = None,
) -> dict[tuple[str, str], tuple[float, float, float, float, int]]:
    """Compute exact sheet `(pin_x, pin_y, stub_end_x, stub_end_y, label_angle)` accounting for KiCad's inverted sheet Y-axis."""
    endpoints: dict[tuple[str, str], tuple[float, float, float, float, int]] = {}
    real_map = real_symbol_pins or {}
    for component in components:
        ref = str(component["reference"])
        x, y = comp_xy[ref]
        if ref in real_map:
            for num, (lx, ly, ang) in real_map[ref].items():
                px = round(float(x) + lx, 4)
                py = round(float(y) - ly, 4)
                if ang == 0:
                    sx, sy, lang = round(px - 5.08, 4), py, 180
                elif ang == 180:
                    sx, sy, lang = round(px + 5.08, 4), py, 0
                elif ang == 90:
                    sx, sy, lang = px, round(py + 5.08, 4), 270
                else:
                    sx, sy, lang = px, round(py - 5.08, 4), 90
                endpoints[(ref, str(num))] = (px, py, sx, sy, lang)
            continue

        pins = component["pins"]
        left = [pin for index, pin in enumerate(pins) if index % 2 == 0]
        right = [pin for index, pin in enumerate(pins) if index % 2 == 1]
        for index, pin in enumerate(left):
            sym_y = (len(left) - 1 - index) * 2.54
            px = round(float(x) - 12.7, 4)
            py = round(float(y) - sym_y, 4)
            endpoints[(ref, str(pin["number"]))] = (px, py, round(px - 5.08, 4), py, 180)
        for index, pin in enumerate(right):
            sym_y = (len(right) - 1 - index) * 2.54
            px = round(float(x) + 12.7, 4)
            py = round(float(y) - sym_y, 4)
            endpoints[(ref, str(pin["number"]))] = (px, py, round(px + 5.08, 4), py, 0)
    return endpoints


def _remove_schematic_symbols_by_ref(sch_text: str, remove_refs: set[str]) -> tuple[str, list[str]]:
    """Remove top-level `(symbol ...)` blocks matching `remove_refs` from a `.kicad_sch` string."""
    removed: list[str] = []
    out_parts: list[str] = []
    last = 0
    idx = 0
    n = len(sch_text)
    while idx < n:
        pos = sch_text.find("\t(symbol\n", idx)
        if pos == -1:
            pos = sch_text.find("\t(symbol ", idx)
        if pos == -1:
            break
        start = pos + 1
        depth = 0
        quoted = False
        escaped = False
        j = start
        while j < n:
            ch = sch_text[j]
            if quoted:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    quoted = False
            elif ch == '"':
                quoted = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            j += 1
        block = sch_text[start:j]
        m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block)
        ref = m_ref.group(1) if m_ref else None
        if ref and ref in remove_refs:
            out_parts.append(sch_text[last:pos])
            last = j
            removed.append(ref)
        idx = j
    out_parts.append(sch_text[last:])
    return "".join(out_parts), removed


def create_schematic(
    output_path: str,
    project_name: str,
    components: list[dict[str, Any]],
    nets: list[dict[str, Any]],
    title: str = "",
    append: bool = False,
    remove_references: list[str] | None = None,
) -> dict[str, Any]:
    """Create a KiCad 10 schematic (with `A3` paper for large designs) or incrementally append/remove symbols."""
    if not project_name.strip():
        raise ValueError("project_name must be non-empty.")
    if not components and not (append and remove_references):
        raise ValueError("At least one component is required.")
    component_by_ref = {str(item["reference"]): item for item in components}
    if len(component_by_ref) != len(components):
        raise ValueError("Component references must be unique.")

    destination = Path(output_path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    definitions: dict[str, str] = {}
    lib_ids: dict[str, str] = {}
    pin_uuids: dict[str, dict[str, str]] = {}
    real_symbol_pins: dict[str, dict[str, tuple[float, float, int]]] = {}
    embedded_real_symbols: list[str] = []

    for component in components:
        reference = str(component["reference"])
        lib_id = str(component.get("lib_id", f"Orchestrator:{reference}"))
        lib_ids[reference] = lib_id

        loaded_real = _load_kicad_lib_symbol(lib_id, project_dir=destination.parent)
        if loaded_real is not None:
            sym_block, sym_pins = loaded_real
            definitions.setdefault(lib_id, sym_block)
            real_symbol_pins[reference] = sym_pins
            embedded_real_symbols.append(lib_id)
            if not component.get("pins"):
                component["pins"] = [{"number": n, "name": n} for n in sorted(sym_pins)]

        pins = component.get("pins", [])
        if not pins:
            raise ValueError(f"Component {reference} has no pins.")
        numbers = [str(pin["number"]) for pin in pins]
        if len(set(numbers)) != len(numbers):
            raise ValueError(f"Component {reference} has duplicate pin numbers.")
        if lib_id not in definitions:
            definitions[lib_id] = _symbol_definition(lib_id, str(component.get("value", reference)), pins)
        pin_uuids[reference] = {number: _uid() for number in numbers}

    start_y = 38.1
    if append and destination.is_file():
        existing_tmp = destination.read_text(encoding="utf-8")
        ys_found = [float(m.group(1)) for m in re.finditer(r"\n\t\t\(at\s+[-\d.]+\s+([-\d.]+)\s+0\)", existing_tmp)]
        if ys_found:
            start_y = _snap(max(ys_found) + 30.48)

    comp_xy = _auto_place_components(components, start_y=start_y)
    endpoints = _compute_pin_sheet_endpoints(components, comp_xy, real_symbol_pins=real_symbol_pins)

    paper = "A3" if len(components) > 12 else "A4"
    project_uuid = _uid()
    lines = [
        "(kicad_sch",
        f"\t(version {VERSION})",
        '\t(generator "eeschema")',
        '\t(generator_version "10.0")',
        f'\t(uuid "{project_uuid}")',
        f'\t(paper "{paper}")',
        "\t(lib_symbols",
        *definitions.values(),
        "\t)",
    ]
    if title:
        lines.extend(
            [
                f'\t(text "{_esc(title)}"',
                "\t\t(exclude_from_sim no)",
                "\t\t(at 25.4 15.24 0)",
                "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 2.54 2.54)\n\t\t\t)\n\t\t)",
                f'\t\t(uuid "{_uid()}")',
                "\t)",
            ]
        )
    lines.extend(
        _instance(
            project_uuid,
            project_name,
            component,
            lib_ids[str(component["reference"])],
            pin_uuids[str(component["reference"])],
            comp_xy[str(component["reference"])],
        )
        for component in components
    )

    for net in nets:
        name = str(net["name"])
        for connection in net.get("connections", []):
            key = (str(connection["reference"]), str(connection["pad"]))
            if key not in endpoints:
                raise ValueError(f"Net {name!r} references unknown pin {key[0]}:{key[1]}.")
            px, py, sx_end, sy_end, lbl_ang = endpoints[key]
            lines.append(
                f'\t(wire\n\t\t(pts\n\t\t\t(xy {_fmt(px)} {_fmt(py)}) (xy {_fmt(sx_end)} {_fmt(sy_end)})\n'
                '\t\t)\n\t\t(stroke (width 0) (type default))\n'
                f'\t\t(uuid "{_uid()}")\n\t)'
            )
            lines.append(_label(name, sx_end, sy_end, angle=lbl_ang))
    lines.extend(["\t(sheet_instances", '\t\t(path "/"', '\t\t\t(page "1")', "\t\t)", "\t)", "\t(embedded_fonts no)", ")"])

    if append and destination.is_file():
        existing = destination.read_text(encoding="utf-8")
        m_root_uid = re.search(r'^\s*\(uuid\s+"([^"]+)"\)', existing, re.MULTILINE)
        existing_proj_uuid = m_root_uid.group(1) if m_root_uid else _uid()

        new_defs = [
            defn
            for lib_id, defn in definitions.items()
            if f'(symbol "{lib_id}"' not in existing
        ]
        new_insts = [
            _instance(
                existing_proj_uuid,
                project_name,
                component,
                lib_ids[str(component["reference"])],
                pin_uuids[str(component["reference"])],
                comp_xy[str(component["reference"])],
            )
            for component in components
        ]
        new_wires: list[str] = []
        for net in nets:
            name = str(net["name"])
            for connection in net.get("connections", []):
                key = (str(connection["reference"]), str(connection["pad"]))
                if key not in endpoints:
                    continue
                px, py, sx_end, sy_end, lbl_ang = endpoints[key]
                new_wires.append(
                    f'\t(wire\n\t\t(pts\n\t\t\t(xy {_fmt(px)} {_fmt(py)}) (xy {_fmt(sx_end)} {_fmt(sy_end)})\n'
                    '\t\t)\n\t\t(stroke (width 0) (type default))\n'
                    f'\t\t(uuid "{_uid()}")\n\t)'
                )
                new_wires.append(_label(name, sx_end, sy_end, angle=lbl_ang))

        updated = existing
        removed_refs: list[str] = []
        if remove_references:
            updated, removed_refs = _remove_schematic_symbols_by_ref(
                updated, {str(r).strip() for r in remove_references if str(r).strip()}
            )
        if new_defs:
            lib_sym_empty = re.search(r"\t\(lib_symbols\s*\)", updated)
            if lib_sym_empty:
                updated = (
                    updated[: lib_sym_empty.start()]
                    + "\t(lib_symbols\n"
                    + "\n".join(new_defs)
                    + "\n\t)"
                    + updated[lib_sym_empty.end() :]
                )
            else:
                lib_close = re.search(r"\n\t\)\s*\n\t\((?:text|symbol|wire|label|sheet_instances)\b", updated)
                if lib_close:
                    updated = updated[: lib_close.start()] + "\n" + "\n".join(new_defs) + updated[lib_close.start() :]
        insert_pos = updated.rfind("\t(sheet_instances")
        if insert_pos == -1:
            insert_pos = updated.rfind(")")
        body_add = "\n".join(new_insts + new_wires)
        if body_add:
            updated = updated[:insert_pos] + body_add + "\n" + updated[insert_pos:]
        destination.write_text(updated, encoding="utf-8")
        return {
            "status": "ok",
            "mode": "append",
            "output_path": str(destination),
            "project_name": project_name,
            "removed_references": removed_refs,
            "component_count": len(components),
            "net_count": len(nets),
            "connection_count": sum(len(net.get("connections", [])) for net in nets),
        }

    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "output_path": str(destination),
        "project_name": project_name,
        "component_count": len(components),
        "net_count": len(nets),
        "connection_count": sum(len(net.get("connections", [])) for net in nets),
    }


def create_schematic_from_netlist(
    output_path: str,
    project_name: str,
    components: list[dict[str, Any]],
    netlist_path: str,
    title: str = "",
) -> dict[str, Any]:
    """Create a schematic using the same JSON netlist consumed by PCB tooling."""
    payload = json.loads(Path(netlist_path).expanduser().resolve().read_text(encoding="utf-8"))
    return create_schematic(output_path, project_name, components, payload["nets"], title)
