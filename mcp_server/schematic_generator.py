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
    unit = int(component.get("unit", 1))
    x, y = xy
    pins = component["pins"]
    n_side = max(1, (len(pins) + 1) // 2)
    half_h = max(5.08, (n_side + 1) * 2.54)
    footprint = str(component.get("footprint", ""))
    lines = [
        "\t(symbol",
        f'\t\t(lib_id "{_esc(lib_id)}")',
        f"\t\t(at {_fmt(x)} {_fmt(y)} 0)",
        f"\t\t(unit {unit})",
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
    for extra_key, comp_key in (("LCSC", "lcsc"), ("MPN", "mpn"), ("Tolerance", "tolerance"), ("Voltage", "voltage")):
        extra_val = component.get(comp_key) or component.get(extra_key)
        if extra_val:
            lines.append(_property(extra_key, str(extra_val), float(x), float(y), True))
    for pin in pins:
        number = str(pin["number"])
        lines.extend([f'\t\t(pin "{_esc(number)}"', f'\t\t\t(uuid "{pin_uuids[number]}")', "\t\t)"])
    lines.extend(
        [
            "\t\t(instances",
            f'\t\t\t(project "{_esc(project_name)}"',
            f'\t\t\t\t(path "/{project_uuid}"',
            f'\t\t\t\t\t(reference "{_esc(reference)}")',
            f"\t\t\t\t\t(unit {unit})",
            "\t\t\t\t)",
            "\t\t\t)",
            "\t\t)",
            "\t)",
        ]
    )
    return "\n".join(lines)


def _iter_net_connections(net: dict[str, Any]) -> list[tuple[str, str]]:
    """Normalize both `connections: [{reference, pad}]` and shorthand `pins: ['R1.1']` net specs."""
    conns: list[tuple[str, str]] = []
    for connection in net.get("connections") or []:
        if isinstance(connection, dict):
            conns.append((str(connection["reference"]), str(connection["pad"])))
    for token in net.get("pins") or []:
        if isinstance(token, str) and "." in token:
            ref, pad = token.split(".", 1)
            conns.append((ref.strip(), pad.strip()))
    return conns


def _normalize_nets_count(nets: list[dict[str, Any]]) -> int:
    return sum(len(_iter_net_connections(net)) for net in nets)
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
        for key in _iter_net_connections(net):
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
            for key in _iter_net_connections(net):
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
                lib_close = re.search(r"\n\t\)\s*\n\t\((?:text|symbol|wire|label|no_connect|sheet|sheet_instances)\b", updated)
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
            "connection_count": _normalize_nets_count(nets),
        }

    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "output_path": str(destination),
        "project_name": project_name,
        "component_count": len(components),
        "net_count": len(nets),
        "connection_count": _normalize_nets_count(nets),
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


def _insert_lib_symbols_and_body(sch_text: str, new_defs: list[str], body_blocks: list[str]) -> str:
    """Safely splice new `(lib_symbols ...)` definitions and sheet body blocks into a `.kicad_sch`."""
    updated = sch_text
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
            lib_close = re.search(r"\n\t\)\s*\n\t\((?:text|symbol|wire|label|global_label|hierarchical_label|no_connect|sheet|sheet_instances)\b", updated)
            if lib_close:
                updated = updated[: lib_close.start()] + "\n" + "\n".join(new_defs) + updated[lib_close.start() :]
    if body_blocks:
        insert_pos = updated.rfind("\t(sheet_instances")
        if insert_pos == -1:
            insert_pos = updated.rfind(")")
        updated = updated[:insert_pos] + "\n".join(body_blocks) + "\n" + updated[insert_pos:]
    return updated


def read_schematic(sch_path: str, compact: bool = True) -> dict[str, Any]:
    """Parse a KiCad 10 `.kicad_sch` into structured components, labels, power symbols, no-connects, and subsheets."""
    try:
        from core.sexpr import child_nodes, first_child, parse_sexpr
    except ImportError:
        from .core.sexpr import child_nodes, first_child, parse_sexpr

    target = Path(sch_path).expanduser().resolve()
    if not target.is_file():
        return {"status": "error", "error": f"Schematic file not found: {target}"}

    text = target.read_text(encoding="utf-8", errors="replace")
    tree = parse_sexpr(text)

    lib_pins: dict[str, dict[str, tuple[float, float, int]]] = {}
    lib_section = first_child(tree, "lib_symbols")
    if lib_section:
        for sym_def in child_nodes(lib_section, "symbol"):
            if len(sym_def) < 2:
                continue
            lid = str(sym_def[1])
            pmap: dict[str, tuple[float, float, int]] = {}
            for sub in child_nodes(sym_def, "symbol"):
                for p in child_nodes(sub, "pin"):
                    at_n = first_child(p, "at")
                    num_n = first_child(p, "number")
                    if at_n and num_n and len(at_n) >= 3 and len(num_n) >= 2:
                        ang = int(round(float(at_n[3]))) % 360 if len(at_n) >= 4 else 0
                        pmap[str(num_n[1])] = (float(at_n[1]), float(at_n[2]), ang)
            lib_pins[lid] = pmap

    components: list[dict[str, Any]] = []
    power_symbols: list[dict[str, Any]] = []
    for sym in child_nodes(tree, "symbol"):
        lid_n = first_child(sym, "lib_id")
        at_n = first_child(sym, "at")
        unit_n = first_child(sym, "unit")
        lib_id = str(lid_n[1]) if (lid_n and len(lid_n) >= 2) else ""
        x = float(at_n[1]) if (at_n and len(at_n) >= 3) else 0.0
        y = float(at_n[2]) if (at_n and len(at_n) >= 3) else 0.0
        rot = float(at_n[3]) if (at_n and len(at_n) >= 4) else 0.0
        unit = int(unit_n[1]) if (unit_n and len(unit_n) >= 2) else 1

        props: dict[str, str] = {}
        for prop in child_nodes(sym, "property"):
            if len(prop) >= 3:
                props[str(prop[1])] = str(prop[2])
        ref = props.get("Reference", "")
        entry: dict[str, Any] = {
            "reference": ref,
            "value": props.get("Value", ""),
            "lib_id": lib_id,
            "footprint": props.get("Footprint", ""),
            "unit": unit,
            "at": [round(x, 3), round(y, 3), round(rot, 1)],
        }
        for opt_k in ("LCSC", "MPN", "Datasheet", "Tolerance", "Voltage"):
            if props.get(opt_k):
                entry[opt_k.lower()] = props[opt_k]
        if not compact and lib_id in lib_pins:
            entry["pins"] = {
                pnum: [round(x + lx, 3), round(y - ly, 3)]
                for pnum, (lx, ly, _ang) in lib_pins[lib_id].items()
            }
        if ref.startswith("#") or lib_id.startswith("power:"):
            power_symbols.append(entry)
        else:
            components.append(entry)

    labels: list[dict[str, Any]] = []
    for tag in ("label", "global_label", "hierarchical_label"):
        for lbl in child_nodes(tree, tag):
            if len(lbl) < 2:
                continue
            at_n = first_child(lbl, "at")
            labels.append({
                "kind": tag,
                "name": str(lbl[1]),
                "at": [float(at_n[1]), float(at_n[2])] if (at_n and len(at_n) >= 3) else [0.0, 0.0],
            })

    no_connects: list[list[float]] = []
    for nc in child_nodes(tree, "no_connect"):
        at_n = first_child(nc, "at")
        if at_n and len(at_n) >= 3:
            no_connects.append([float(at_n[1]), float(at_n[2])])

    subsheets: list[dict[str, Any]] = []
    for sh in child_nodes(tree, "sheet"):
        s_props = {str(p[1]): str(p[2]) for p in child_nodes(sh, "property") if len(p) >= 3}
        s_pins = [str(p[1]) for p in child_nodes(sh, "pin") if len(p) >= 2]
        subsheets.append({
            "name": s_props.get("Sheetname", ""),
            "file": s_props.get("Sheetfile", ""),
            "pins": s_pins,
        })

    unique_nets = sorted({lbl["name"] for lbl in labels})
    return {
        "status": "ok",
        "sch_path": str(target),
        "component_count": len(components),
        "power_symbol_count": len(power_symbols),
        "label_count": len(labels),
        "net_names": unique_nets,
        "no_connect_count": len(no_connects),
        "subsheet_count": len(subsheets),
        "components": components,
        "power_symbols": power_symbols,
        "subsheets": subsheets,
        **({} if compact else {"labels": labels, "no_connects": no_connects}),
    }


def _fallback_power_symbol_def(net_name: str, is_pwr_flag: bool = False) -> str:
    """Emit a valid KiCad 10 `(power)` symbol definition when the installed `power.kicad_sym` is unavailable."""
    lib_id = f"power:{net_name}"
    ptype = "power_out" if is_pwr_flag else "power_in"
    ref_pref = "#FLG" if is_pwr_flag else "#PWR"
    return "\n".join([
        f'\t\t(symbol "{_esc(lib_id)}"',
        "\t\t\t(power)",
        "\t\t\t(pin_numbers (hide yes))",
        "\t\t\t(pin_names (offset 0) (hide yes))",
        "\t\t\t(exclude_from_sim no)",
        "\t\t\t(in_bom yes)",
        "\t\t\t(on_board yes)",
        "\t\t\t(in_pos_files no)",
        _property("Reference", ref_pref, 0, -2.54, True),
        _property("Value", net_name, 0, 2.54, False),
        _property("Footprint", "", 0, 0, True),
        _property("Datasheet", "", 0, 0, True),
        _property("Description", f"Power symbol for {net_name}", 0, 0, True),
        f'\t\t\t(symbol "{_esc(net_name)}_0_1"',
        "\t\t\t\t(polyline (pts (xy 0 0) (xy 0 1.27)) (stroke (width 0) (type default)) (fill (type none)))",
        "\t\t\t)",
        f'\t\t\t(symbol "{_esc(net_name)}_1_1"',
        f'\t\t\t\t(pin {ptype} line (at 0 0 90) (length 0) (name "{_esc(net_name)}" (effects {_font()})) (number "1" (effects {_font()})))',
        "\t\t\t)",
        "\t\t\t(embedded_fonts no)",
        "\t\t)",
    ])


def add_power_symbols(
    sch_path: str,
    project_name: str,
    power_nets: list[str],
    add_pwr_flag: bool = True,
) -> dict[str, Any]:
    """Add KiCad `power:<net>` symbols (and optional `power:PWR_FLAG` drivers) tied to net labels for clean ERC."""
    target = Path(sch_path).expanduser().resolve()
    if not target.is_file():
        return {"status": "error", "error": f"Schematic file not found: {target}"}

    existing = target.read_text(encoding="utf-8", errors="replace")
    m_root_uid = re.search(r'^\s*\(uuid\s+"([^"]+)"\)', existing, re.MULTILINE)
    proj_uid = m_root_uid.group(1) if m_root_uid else _uid()

    existing_pwr_nums = [int(m) for m in re.findall(r'"#PWR(\d+)"', existing)]
    existing_flg_nums = [int(m) for m in re.findall(r'"#FLG(\d+)"', existing)]
    next_pwr = max(existing_pwr_nums, default=0) + 1
    next_flg = max(existing_flg_nums, default=0) + 1

    new_defs: list[str] = []
    body_blocks: list[str] = []
    added_refs: list[str] = []

    base_x = 25.4
    base_y = 25.4

    def _ensure_power_def(sym_name: str, is_flag: bool) -> str:
        lid = f"power:{sym_name}"
        if f'(symbol "{lid}"' not in existing and not any(f'(symbol "{lid}"' in d for d in new_defs):
            loaded = _load_kicad_lib_symbol(lid, project_dir=target.parent)
            if loaded is not None:
                new_defs.append(loaded[0])
            else:
                new_defs.append(_fallback_power_symbol_def(sym_name, is_pwr_flag=is_flag))
        return lid

    for idx, raw_net in enumerate(power_nets):
        net_name = str(raw_net).strip()
        if not net_name:
            continue
        x = _snap(base_x + idx * 15.24)
        y = _snap(base_y)
        lid = _ensure_power_def(net_name, is_flag=False)
        ref = f"#PWR{next_pwr:02d}"
        next_pwr += 1
        body_blocks.append(
            _instance(
                proj_uid,
                project_name,
                {"reference": ref, "value": net_name, "pins": [{"number": "1", "name": net_name}]},
                lid,
                {"1": _uid()},
                (x, y),
            )
        )
        body_blocks.append(
            f'\t(wire\n\t\t(pts\n\t\t\t(xy {_fmt(x)} {_fmt(y)}) (xy {_fmt(x)} {_fmt(_snap(y + 5.08))})\n'
            f'\t\t)\n\t\t(stroke (width 0) (type default))\n\t\t(uuid "{_uid()}")\n\t)'
        )
        body_blocks.append(_label(net_name, x, _snap(y + 5.08), angle=0))
        added_refs.append(ref)

        if add_pwr_flag:
            flg_lid = _ensure_power_def("PWR_FLAG", is_flag=True)
            flg_ref = f"#FLG{next_flg:02d}"
            next_flg += 1
            body_blocks.append(
                _instance(
                    proj_uid,
                    project_name,
                    {"reference": flg_ref, "value": "PWR_FLAG", "pins": [{"number": "1", "name": "pwr"}]},
                    flg_lid,
                    {"1": _uid()},
                    (x, _snap(y + 5.08)),
                )
            )
            added_refs.append(flg_ref)

    updated = _insert_lib_symbols_and_body(existing, new_defs, body_blocks)
    target.write_text(updated, encoding="utf-8")
    return {
        "status": "ok",
        "sch_path": str(target),
        "power_nets": power_nets,
        "added_references": added_refs,
    }


def add_no_connects(sch_path: str, pins: list[str | dict[str, Any]]) -> dict[str, Any]:
    """Attach `(no_connect ...)` markers onto specified component pins (`'U1.5'` or `{'reference':'U1','pad':'5'}`)."""
    info = read_schematic(sch_path, compact=False)
    if info.get("status") != "ok":
        return info

    comp_pins = {c["reference"]: c.get("pins") or {} for c in info.get("components") or []}
    blocks: list[str] = []
    placed: list[str] = []
    missing: list[str] = []

    for item in pins:
        if isinstance(item, str) and "." in item:
            ref, pad = item.split(".", 1)
            ref, pad = ref.strip(), pad.strip()
        elif isinstance(item, dict):
            ref = str(item.get("reference", "")).strip()
            pad = str(item.get("pad", item.get("pin", ""))).strip()
        else:
            continue
        xy = (comp_pins.get(ref) or {}).get(pad)
        if not xy:
            missing.append(f"{ref}.{pad}")
            continue
        blocks.append(f'\t(no_connect (at {_fmt(xy[0])} {_fmt(xy[1])}) (uuid "{_uid()}"))')
        placed.append(f"{ref}.{pad}")

    target = Path(sch_path).expanduser().resolve()
    if blocks:
        updated = _insert_lib_symbols_and_body(target.read_text(encoding="utf-8", errors="replace"), [], blocks)
        target.write_text(updated, encoding="utf-8")

    return {
        "status": "ok" if not missing else ("partial" if placed else "error"),
        "sch_path": str(target),
        "placed_no_connects": placed,
        "missing_pins": missing,
    }


def add_subsheet(
    sch_path: str,
    sheet_name: str,
    sheet_file: str,
    pins: list[dict[str, Any]] | None = None,
    at: list[float] | None = None,
    size: list[float] | None = None,
) -> dict[str, Any]:
    """Add a hierarchical `(sheet ...)` block to a parent `.kicad_sch` and create the child sheet with matching hierarchical labels."""
    parent = Path(sch_path).expanduser().resolve()
    if not parent.is_file():
        return {"status": "error", "error": f"Parent schematic not found: {parent}"}

    sx = _snap(float(at[0])) if (at and len(at) >= 2) else 25.4
    sy = _snap(float(at[1])) if (at and len(at) >= 2) else 25.4
    sw = _snap(float(size[0])) if (size and len(size) >= 2) else 35.56
    sh = _snap(float(size[1])) if (size and len(size) >= 2) else max(15.24, _snap((len(pins or []) + 2) * 2.54))

    sheet_uid = _uid()
    pin_lines: list[str] = []
    child_hlabels: list[str] = []
    for idx, pin in enumerate(pins or []):
        pname = str(pin.get("name", f"PIN_{idx + 1}"))
        pdir = str(pin.get("direction", "bidirectional")).lower()
        if pdir not in ("input", "output", "bidirectional", "tri_state", "passive"):
            pdir = "bidirectional"
        py = _snap(sy + 2.54 * (idx + 1))
        pin_lines.append(
            f'\t\t(pin "{_esc(pname)}" {pdir}\n'
            f"\t\t\t(at {_fmt(sx + sw)} {_fmt(py)} 0)\n"
            f"\t\t\t(effects {_font()} (justify right))\n"
            f'\t\t\t(uuid "{_uid()}")\n'
            f"\t\t)"
        )
        child_hlabels.append(
            f'\t(hierarchical_label "{_esc(pname)}"\n'
            f"\t\t(shape {pdir})\n"
            f"\t\t(at 25.4 {_fmt(_snap(25.4 + idx * 5.08))} 180)\n"
            f"\t\t(fields_autoplaced yes)\n"
            f"\t\t(effects {_font()})\n"
            f'\t\t(uuid "{_uid()}")\n'
            f"\t)"
        )

    sheet_block = "\n".join([
        "\t(sheet",
        f"\t\t(at {_fmt(sx)} {_fmt(sy)})",
        f"\t\t(size {_fmt(sw)} {_fmt(sh)})",
        "\t\t(exclude_from_sim no)",
        "\t\t(in_bom yes)",
        "\t\t(on_board yes)",
        "\t\t(dnp no)",
        "\t\t(fields_autoplaced yes)",
        "\t\t(stroke (width 0.1524) (type solid))",
        "\t\t(fill (color 0 0 0 0.0000))",
        f'\t\t(uuid "{sheet_uid}")',
        _property("Sheetname", sheet_name, sx, _snap(sy - 2.54)),
        _property("Sheetfile", sheet_file, sx, _snap(sy + sh + 2.54)),
        *pin_lines,
        "\t)",
    ])

    updated_parent = _insert_lib_symbols_and_body(
        parent.read_text(encoding="utf-8", errors="replace"),
        [],
        [sheet_block],
    )
    parent.write_text(updated_parent, encoding="utf-8")

    child_path = parent.parent / sheet_file
    if not child_path.is_file():
        child_lines = [
            "(kicad_sch",
            f"\t(version {VERSION})",
            '\t(generator "eeschema")',
            '\t(generator_version "10.0")',
            f'\t(uuid "{_uid()}")',
            '\t(paper "A4")',
            "\t(lib_symbols)",
            *child_hlabels,
            "\t(sheet_instances",
            '\t\t(path "/"',
            '\t\t\t(page "2")',
            "\t\t)",
            "\t)",
            "\t(embedded_fonts no)",
            ")",
        ]
        child_path.write_text("\n".join(child_lines) + "\n", encoding="utf-8")

    return {
        "status": "ok",
        "parent_sch": str(parent),
        "child_sch": str(child_path),
        "sheet_name": sheet_name,
        "pin_count": len(pins or []),
    }
