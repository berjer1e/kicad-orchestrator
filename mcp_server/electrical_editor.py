"""Electrical connectivity mutators for KiCad PCB files.

The KiCad 10 files used by this project store net names inline on pads and
tracks. Older files may still contain a top-level integer net table; both
formats are supported here without importing ``pcbnew``.
"""

from __future__ import annotations

import fnmatch
import json
import re
import uuid
from pathlib import Path
from typing import Any

NETCLASS_PRESETS: dict[str, dict[str, Any]] = {
    "standard_2layer": {
        "classes": [
            {"name": "Default", "track_width": 0.25, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Signal", "track_width": 0.25, "clearance": 0.20, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Bus", "track_width": 0.30, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Clock", "track_width": 0.25, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "DiffPair_90", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.5, "via_drill": 0.25, "diff_pair_width": 0.20, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
            {"name": "DiffPair_100", "track_width": 0.18, "clearance": 0.20, "via_diameter": 0.5, "via_drill": 0.25, "diff_pair_width": 0.18, "diff_pair_gap": 0.20, "diff_pair_via_gap": 0.25},
            {"name": "RF_50", "track_width": 0.35, "clearance": 0.30, "via_diameter": 0.5, "via_drill": 0.25},
            {"name": "Power", "track_width": 0.50, "clearance": 0.20, "via_diameter": 0.8, "via_drill": 0.4},
            {"name": "Power_High", "track_width": 1.20, "clearance": 0.25, "via_diameter": 1.0, "via_drill": 0.5},
        ],
        "patterns": [
            {"pattern": "*VBAT*", "netclass": "Power_High"},
            {"pattern": "*VBUS*", "netclass": "Power_High"},
            {"pattern": "*BATT*", "netclass": "Power_High"},
            {"pattern": "*+12V*", "netclass": "Power_High"},
            {"pattern": "*-12V*", "netclass": "Power_High"},
            {"pattern": "*+24V*", "netclass": "Power_High"},
            {"pattern": "*+48V*", "netclass": "Power_High"},
            {"pattern": "*USB_5V*", "netclass": "Power_High"},
            {"pattern": "*PWR*", "netclass": "Power_High"},
            {"pattern": "*+5V*", "netclass": "Power"},
            {"pattern": "*P_5V*", "netclass": "Power"},
            {"pattern": "*+3V3*", "netclass": "Power"},
            {"pattern": "*+3.3V*", "netclass": "Power"},
            {"pattern": "*VCC*", "netclass": "Power"},
            {"pattern": "*VDD*", "netclass": "Power"},
            {"pattern": "*GND*", "netclass": "Power"},
            {"pattern": "*VSS*", "netclass": "Power"},
            {"pattern": "*USB_D*", "netclass": "DiffPair_90"},
            {"pattern": "*D+*", "netclass": "DiffPair_90"},
            {"pattern": "*D-*", "netclass": "DiffPair_90"},
            {"pattern": "*CANH*", "netclass": "DiffPair_100"},
            {"pattern": "*CANL*", "netclass": "DiffPair_100"},
            {"pattern": "*ETH_*", "netclass": "DiffPair_100"},
            {"pattern": "*RF*", "netclass": "RF_50"},
            {"pattern": "*ANT*", "netclass": "RF_50"},
            {"pattern": "*XTAL*", "netclass": "Clock"},
            {"pattern": "*CLK*", "netclass": "Clock"},
            {"pattern": "*SCK*", "netclass": "Clock"},
            {"pattern": "*SDA*", "netclass": "Bus"},
            {"pattern": "*SCL*", "netclass": "Bus"},
            {"pattern": "*ROW*", "netclass": "Bus"},
            {"pattern": "*COL*", "netclass": "Bus"},
            {"pattern": "/*", "netclass": "Signal"},
        ],
    },
    "dense_smd": {
        "classes": [
            {"name": "Default", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.5, "via_drill": 0.25},
            {"name": "Signal", "track_width": 0.20, "clearance": 0.18, "via_diameter": 0.5, "via_drill": 0.25},
            {"name": "Bus", "track_width": 0.25, "clearance": 0.20, "via_diameter": 0.5, "via_drill": 0.25},
            {"name": "Clock", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.5, "via_drill": 0.25},
            {"name": "DiffPair_90", "track_width": 0.18, "clearance": 0.18, "via_diameter": 0.5, "via_drill": 0.25, "diff_pair_width": 0.18, "diff_pair_gap": 0.16, "diff_pair_via_gap": 0.25},
            {"name": "DiffPair_100", "track_width": 0.16, "clearance": 0.18, "via_diameter": 0.5, "via_drill": 0.25, "diff_pair_width": 0.16, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
            {"name": "RF_50", "track_width": 0.32, "clearance": 0.25, "via_diameter": 0.5, "via_drill": 0.25},
            {"name": "Power", "track_width": 0.60, "clearance": 0.20, "via_diameter": 0.7, "via_drill": 0.35},
            {"name": "Power_High", "track_width": 1.20, "clearance": 0.25, "via_diameter": 0.9, "via_drill": 0.45},
        ],
        "patterns": [],
    },
    "high_current": {
        "classes": [
            {"name": "Default", "track_width": 0.30, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Signal", "track_width": 0.30, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Bus", "track_width": 0.35, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Clock", "track_width": 0.30, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "DiffPair_90", "track_width": 0.22, "clearance": 0.22, "via_diameter": 0.6, "via_drill": 0.3, "diff_pair_width": 0.22, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
            {"name": "DiffPair_100", "track_width": 0.20, "clearance": 0.22, "via_diameter": 0.6, "via_drill": 0.3, "diff_pair_width": 0.20, "diff_pair_gap": 0.20, "diff_pair_via_gap": 0.25},
            {"name": "RF_50", "track_width": 0.38, "clearance": 0.30, "via_diameter": 0.6, "via_drill": 0.3},
            {"name": "Power", "track_width": 1.20, "clearance": 0.30, "via_diameter": 0.9, "via_drill": 0.45},
            {"name": "Power_High", "track_width": 2.50, "clearance": 0.35, "via_diameter": 1.2, "via_drill": 0.6},
        ],
        "patterns": [],
    },
}
NETCLASS_PRESETS["jlcpcb_2layer"] = {
    "classes": [
        {"name": "Default", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Signal", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Bus", "track_width": 0.25, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Clock", "track_width": 0.25, "clearance": 0.25, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "DiffPair_90", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30, "diff_pair_width": 0.20, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
        {"name": "DiffPair_100", "track_width": 0.18, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30, "diff_pair_width": 0.18, "diff_pair_gap": 0.20, "diff_pair_via_gap": 0.25},
        {"name": "RF_50", "track_width": 0.35, "clearance": 0.30, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Power", "track_width": 0.50, "clearance": 0.20, "via_diameter": 0.80, "via_drill": 0.40},
        {"name": "Power_High", "track_width": 1.00, "clearance": 0.25, "via_diameter": 1.00, "via_drill": 0.50},
    ],
    "patterns": list(NETCLASS_PRESETS["standard_2layer"]["patterns"]),
}
NETCLASS_PRESETS["jlcpcb_4layer"] = {
    "classes": [
        {"name": "Default", "track_width": 0.20, "clearance": 0.15, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Signal", "track_width": 0.18, "clearance": 0.15, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Bus", "track_width": 0.20, "clearance": 0.15, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Clock", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "DiffPair_90", "track_width": 0.19, "clearance": 0.18, "via_diameter": 0.45, "via_drill": 0.20, "diff_pair_width": 0.19, "diff_pair_gap": 0.15, "diff_pair_via_gap": 0.25},
        {"name": "DiffPair_100", "track_width": 0.16, "clearance": 0.18, "via_diameter": 0.45, "via_drill": 0.20, "diff_pair_width": 0.16, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
        {"name": "RF_50", "track_width": 0.33, "clearance": 0.25, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Power", "track_width": 0.40, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Power_High", "track_width": 0.80, "clearance": 0.25, "via_diameter": 0.80, "via_drill": 0.40},
    ],
    "patterns": list(NETCLASS_PRESETS["standard_2layer"]["patterns"]),
}
NETCLASS_PRESETS["pcbway_2layer"] = {
    "classes": [
        {"name": "Default", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Signal", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Bus", "track_width": 0.25, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Clock", "track_width": 0.25, "clearance": 0.25, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "DiffPair_90", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30, "diff_pair_width": 0.20, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
        {"name": "DiffPair_100", "track_width": 0.18, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30, "diff_pair_width": 0.18, "diff_pair_gap": 0.20, "diff_pair_via_gap": 0.25},
        {"name": "RF_50", "track_width": 0.35, "clearance": 0.30, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Power", "track_width": 0.50, "clearance": 0.20, "via_diameter": 0.80, "via_drill": 0.40},
        {"name": "Power_High", "track_width": 1.00, "clearance": 0.25, "via_diameter": 1.00, "via_drill": 0.50},
    ],
    "patterns": list(NETCLASS_PRESETS["standard_2layer"]["patterns"]),
}
NETCLASS_PRESETS["pcbway_4layer"] = {
    "classes": [
        {"name": "Default", "track_width": 0.20, "clearance": 0.15, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Signal", "track_width": 0.18, "clearance": 0.15, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Bus", "track_width": 0.20, "clearance": 0.15, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Clock", "track_width": 0.20, "clearance": 0.20, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "DiffPair_90", "track_width": 0.19, "clearance": 0.18, "via_diameter": 0.45, "via_drill": 0.20, "diff_pair_width": 0.19, "diff_pair_gap": 0.15, "diff_pair_via_gap": 0.25},
        {"name": "DiffPair_100", "track_width": 0.16, "clearance": 0.18, "via_diameter": 0.45, "via_drill": 0.20, "diff_pair_width": 0.16, "diff_pair_gap": 0.18, "diff_pair_via_gap": 0.25},
        {"name": "RF_50", "track_width": 0.33, "clearance": 0.25, "via_diameter": 0.45, "via_drill": 0.20},
        {"name": "Power", "track_width": 0.40, "clearance": 0.20, "via_diameter": 0.60, "via_drill": 0.30},
        {"name": "Power_High", "track_width": 0.80, "clearance": 0.25, "via_diameter": 0.80, "via_drill": 0.40},
    ],
    "patterns": list(NETCLASS_PRESETS["standard_2layer"]["patterns"]),
}
NETCLASS_PRESETS["dense_smd"]["patterns"] = list(NETCLASS_PRESETS["standard_2layer"]["patterns"])
NETCLASS_PRESETS["high_current"]["patterns"] = list(NETCLASS_PRESETS["standard_2layer"]["patterns"])

try:
    import pcb_editor
except ImportError:
    from . import pcb_editor


def _resolve_output(
    pcb_path: str,
    output_path: str | None,
    suffix: str,
) -> tuple[Path, Path]:
    """Resolve source PCB path and lock-safe destination path."""
    source = Path(pcb_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"PCB file does not exist: {source}")
    if output_path:
        destination = Path(output_path).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
    else:
        lock_info = pcb_editor.pcb_inspector.check_kicad_lock_files(str(source))
        destination = (
            source.with_name(f"{source.stem}{suffix}{source.suffix}")
            if lock_info.get("target_locked")
            else source
        )
    return source, destination


def _extract_footprint_blocks(text: str) -> list[tuple[int, int, str]]:
    """Extract top-level `(footprint ...)` spans from PCB S-expression text."""
    return [
        (start, end, block)
        for start, end, tag, block in pcb_editor._extract_top_level_blocks(text, {"footprint"})
        if tag == "footprint"
    ]


def _quote_net(name: str) -> str:
    """Validate and normalize a KiCad net name string."""
    value = str(name).strip()
    if not value:
        raise ValueError("Net names must be non-empty strings.")
    if "\n" in value or "\r" in value or '"' in value:
        raise ValueError(f"Invalid net name: {name!r}")
    return value


def _existing_net_names(text: str) -> set[str]:
    """Collect all net names currently declared or referenced in PCB text."""
    return {
        match.group(1)
        for match in re.finditer(r'\(net(?:\s+\d+)?\s+"([^"]*)"\)', text)
    } | {
        match.group(1)
        for match in re.finditer(r'\(net\s+"([^"]*)"\)', text)
    }


def add_nets_to_pcb(
    pcb_path: str,
    nets: list[str | dict[str, Any]],
    output_path: str | None = None,
) -> dict[str, Any]:
    """Declare PCB nets, supporting both legacy net tables and KiCad 10 inline nets."""
    source, destination = _resolve_output(pcb_path, output_path, "_nets")
    text = source.read_text(encoding="utf-8")
    requested: list[str] = []
    for item in nets:
        name = item.get("name") if isinstance(item, dict) else item
        normalized = _quote_net(str(name))
        if normalized not in requested:
            requested.append(normalized)

    existing = _existing_net_names(text)
    added = [name for name in requested if name not in existing]
    legacy_matches = list(re.finditer(r'^\s*\(net\s+(\d+)\s+"([^"]*)"\)', text, re.MULTILINE))
    if legacy_matches and added:
        next_id = max(int(match.group(1)) for match in legacy_matches) + 1
        anchor = legacy_matches[-1].end()
        declarations = "".join(
            f'\n\t(net {next_id + index} "{name}")' for index, name in enumerate(added)
        )
        text = text[:anchor] + declarations + text[anchor:]
    destination.write_text(text, encoding="utf-8")
    return {
        "status": "ok" if destination == source else "ok_staged",
        "saved_path": str(destination),
        "requested_nets": requested,
        "existing_nets": sorted(existing),
        "added_nets": added,
        "format": "legacy_net_table" if legacy_matches else "kicad10_inline",
    }


def _replace_or_insert_pad_net(pad_block: str, net_name: str) -> str:
    """Replace or insert `(net ...)` and ensure a `(uuid ...)` exists on a pad S-expression."""
    quoted = _quote_net(net_name)
    net_pat = r'\(net\s+(?:\d+\s+)?"[^"]*"\)|\(net\s+\d+\)'
    if re.search(net_pat, pad_block):
        updated = re.sub(net_pat, f'(net "{quoted}")', pad_block, count=1)
    else:
        replacement = f'\t\t\t(net "{quoted}")'
        marker = re.search(r'\n(\s*)\((?:pinfunction|pintype|uuid)\b', pad_block)
        if marker:
            updated = pad_block[: marker.start()] + "\n" + replacement + pad_block[marker.start() :]
        else:
            close = pad_block.rfind(")")
            updated = pad_block[:close] + "\n" + replacement + "\n" + pad_block[close:]
    if not re.search(r'\(uuid\s+"[^"]+"\)', updated):
        close = updated.rfind(")")
        updated = updated[:close] + f'\n\t\t\t(uuid "{uuid.uuid4()}")\n\t\t' + updated[close:]
    return updated


def assign_pad_nets(
    pcb_path: str,
    assignments: list[dict[str, Any]],
    output_path: str | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Assign net names to footprint pads by reference and pad number, failing on missing pads when strict."""
    source, destination = _resolve_output(pcb_path, output_path, "_pad_nets")
    text = source.read_text(encoding="utf-8")
    by_ref: dict[str, dict[str, str]] = {}
    for assignment in assignments:
        reference = str(assignment.get("reference", "")).strip()
        pad_number = str(assignment.get("pad", assignment.get("pad_number", ""))).strip()
        net = _quote_net(str(assignment.get("net", "")))
        if not reference or not pad_number:
            raise ValueError("Each assignment requires reference, pad, and net.")
        by_ref.setdefault(reference, {})[pad_number] = net

    changed: list[dict[str, str]] = []
    parts: list[str] = []
    last = 0
    for start, end, block in _extract_footprint_blocks(text):
        ref_match = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block)
        reference = ref_match.group(1) if ref_match else ""
        updates = by_ref.get(reference, {})
        if not updates:
            continue
        updated = block
        pad_blocks = pcb_editor._extract_top_level_blocks(updated, {"pad"})
        for pad_start, pad_end, _tag, pad_block in reversed(pad_blocks):
            number_match = re.match(r'\(pad\s+"([^"]+)"', pad_block)
            if not number_match or number_match.group(1) not in updates:
                continue
            net = updates[number_match.group(1)]
            replacement = _replace_or_insert_pad_net(pad_block, net)
            updated = updated[:pad_start] + replacement + updated[pad_end:]
            changed.append({"reference": reference, "pad": number_match.group(1), "net": net})
        parts.append(text[last:start])
        parts.append(updated)
        last = end
    if changed:
        parts.append(text[last:])
        text = "".join(parts)
    missing = [
        assignment
        for assignment in assignments
        if not any(
            item["reference"] == str(assignment.get("reference", ""))
            and item["pad"] == str(assignment.get("pad", assignment.get("pad_number", "")))
            for item in changed
        )
    ]
    destination.write_text(text, encoding="utf-8")
    status = "error" if (strict and missing) else ("ok" if destination == source else "ok_staged")
    result: dict[str, Any] = {
        "status": status,
        "saved_path": str(destination),
        "assigned": changed,
        "missing_assignments": missing,
    }
    if strict and missing:
        result["error"] = f"{len(missing)} pad assignment(s) did not match any footprint/pad on PCB."
    return result


def create_netlist_from_bom(
    output_path: str,
    nets: list[dict[str, Any]],
    components: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write a portable connectivity manifest consumed by PCB and schematic workflows."""
    normalized_nets: list[dict[str, Any]] = []
    for item in nets:
        name = _quote_net(str(item.get("name", "")))
        connections = item.get("connections", [])
        if not isinstance(connections, list):
            raise ValueError(f"Connections for net {name!r} must be a list.")
        normalized_nets.append(
            {
                "name": name,
                "class": str(item.get("class", "Default")),
                "current_a": float(item.get("current_a", 0.0)),
                "connections": [
                    {"reference": str(conn["reference"]), "pad": str(conn["pad"])}
                    for conn in connections
                ],
            }
        )
    destination = Path(output_path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "format": "kicad-orchestrator-netlist-v1",
        "components": components or [],
        "nets": normalized_nets,
    }
    destination.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "output_path": str(destination),
        "net_count": len(normalized_nets),
        "connection_count": sum(len(net["connections"]) for net in normalized_nets),
    }


def apply_netlist_to_pcb(
    pcb_path: str,
    netlist_path: str,
    output_path: str | None = None,
    gnd_zone: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a connectivity manifest and optionally add its GND copper zone."""
    manifest = Path(netlist_path).expanduser().resolve()
    if not manifest.is_file():
        raise FileNotFoundError(f"Netlist file does not exist: {manifest}")
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("nets"), list):
        raise ValueError("Netlist must be an object containing a 'nets' list.")

    source, destination = _resolve_output(pcb_path, output_path, "_electrical")
    destination_str = str(destination)
    net_specs = payload["nets"]
    nets = [
        {
            "name": item["name"],
            "class": item.get("class", "Default"),
            "current_a": item.get("current_a", 0.0),
        }
        for item in net_specs
    ]
    assignments = [
        {
            "reference": connection["reference"],
            "pad": connection["pad"],
            "net": item["name"],
        }
        for item in net_specs
        for connection in item.get("connections", [])
    ]
    declared = add_nets_to_pcb(str(source), nets, destination_str)
    assigned = assign_pad_nets(destination_str, assignments, destination_str)
    zone_result: dict[str, Any] | None = None
    if gnd_zone is not None:
        zone = dict(gnd_zone)
        zone.setdefault("net", "GND")
        zone_result = pcb_editor.edit_pcb_layout(
            pcb_path=destination_str,
            zones=[zone],
            output_path=destination_str,
        )
    return {
        "status": "error" if assigned.get("status") == "error" else "ok",
        "saved_path": destination_str,
        "declared": declared,
        "assigned": assigned,
        "gnd_zone": zone_result,
        "missing_assignments": assigned["missing_assignments"],
        **({"error": assigned["error"]} if assigned.get("error") else {}),
    }


def set_netclasses(
    pcb_path: str,
    preset: str = "standard_2layer",
    classes: list[dict[str, Any]] | None = None,
    patterns: list[dict[str, str]] | None = None,
    min_track_width_mm: float = 0.2,
    custom_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write KiCad 10 `net_settings.classes`, `netclass_patterns`, `min_track_width` in `.kicad_pro` and optional `.kicad_dru`."""
    pcb = Path(pcb_path).expanduser().resolve()
    pro_path = pcb.with_suffix(".kicad_pro")
    data: dict[str, Any] = {}
    if pro_path.is_file():
        try:
            data = json.loads(pro_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}

    preset_key = str(preset).strip().lower()
    if preset_key not in NETCLASS_PRESETS:
        raise ValueError(f"Unknown preset '{preset}'. Use one of: {sorted(NETCLASS_PRESETS)}.")
    base = NETCLASS_PRESETS[preset_key]

    merged_classes: dict[str, dict[str, Any]] = {
        str(c["name"]): dict(c) for c in base["classes"]
    }
    for custom in classes or []:
        cname = str(custom["name"]).strip()
        entry = dict(merged_classes.get(cname, {"name": cname}))
        entry.update(custom)
        entry["name"] = cname
        if "track_width" in entry:
            entry["track_width"] = max(float(min_track_width_mm), float(entry["track_width"]))
        merged_classes[cname] = entry

    for entry in merged_classes.values():
        entry["track_width"] = max(float(min_track_width_mm), float(entry.get("track_width", 0.25)))

    merged_patterns = list(patterns or []) + [
        p
        for p in base["patterns"]
        if not any(str(cp.get("pattern")) == p["pattern"] for cp in (patterns or []))
    ]

    net_settings = data.setdefault("net_settings", {})
    net_settings["classes"] = list(merged_classes.values())
    net_settings["netclass_patterns"] = merged_patterns

    board_cfg = data.setdefault("board", {})
    design_cfg = board_cfg.setdefault("design_settings", {})
    rules_cfg = design_cfg.setdefault("rules", {})
    rules_cfg["min_track_width"] = max(float(min_track_width_mm), float(rules_cfg.get("min_track_width", 0.0)))

    pro_path.parent.mkdir(parents=True, exist_ok=True)
    pro_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    dru_path: str | None = None
    if custom_rules:
        dru_file = pcb.with_suffix(".kicad_dru")
        dru_lines = ["(version 1)"]

        def _fmt_mm(val: Any) -> str:
            """Format a numeric or `'0.5mm'` string value as `<num>mm`."""
            s = str(val).strip()
            if s.endswith("mm"):
                return s
            return f"{float(s):g}mm"

        for r_idx, rspec in enumerate(custom_rules):
            rname = str(rspec.get("name", f"Rule_{r_idx + 1}")).replace('"', "'")
            cond = str(rspec.get("condition", "")).replace('"', "'")
            rblock = [f'(rule "{rname}"']
            if rspec.get("layer"):
                rblock.append(f'  (layer "{rspec["layer"]}")')
            if cond:
                rblock.append(f'  (condition "{cond}")')
            nested = rspec.get("constraints")
            if isinstance(nested, dict) and nested:
                for ck, cv in nested.items():
                    if isinstance(cv, dict):
                        parts = [f"  (constraint {ck}"]
                        for k2 in ("min", "opt", "max"):
                            if k2 in cv:
                                parts.append(f"({k2} {_fmt_mm(cv[k2])})")
                        rblock.append(" ".join(parts) + ")")
                    else:
                        rblock.append(f"  (constraint {ck} (min {_fmt_mm(cv)}))")
            else:
                ctype = str(rspec.get("constraint", "clearance")).strip()
                c_parts = [f"  (constraint {ctype}"]
                for k2 in ("min", "opt", "max"):
                    if k2 in rspec:
                        c_parts.append(f"({k2} {_fmt_mm(rspec[k2])})")
                rblock.append(" ".join(c_parts) + ")")
            rblock.append(")")
            dru_lines.append("\n".join(rblock))
        dru_file.write_text("\n\n".join(dru_lines) + "\n", encoding="utf-8")
        dru_path = str(dru_file)

    return {
        "status": "ok",
        "preset": preset_key,
        "pro_path": str(pro_path),
        "dru_path": dru_path,
        "class_count": len(net_settings["classes"]),
        "pattern_count": len(merged_patterns),
        "min_track_width_mm": rules_cfg["min_track_width"],
    }


def parse_dru_clearances(
    pcb_path: str,
    net_names: list[str] | set[str],
    net_to_class: dict[str, str] | None = None,
) -> dict[str, float]:
    """Parse `<stem>.kicad_dru` custom clearance rules and map matched nets to their minimum clearance (mm)."""
    dru_path = Path(pcb_path).expanduser().resolve().with_suffix(".kicad_dru")
    if not dru_path.is_file():
        return {}
    try:
        raw = dru_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}

    per_net: dict[str, float] = {}
    # Extract `(rule "name" ...)` blocks
    idx = 0
    while True:
        pos = raw.find("(rule ", idx)
        if pos == -1:
            break
        depth, j = 0, pos
        while j < len(raw):
            ch = raw[j]
            if ch == '"':
                j += 1
                while j < len(raw) and raw[j] != '"':
                    if raw[j] == "\\":
                        j += 1
                    j += 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            j += 1
        blk = raw[pos:j]
        idx = j

        c_pos = blk.find("(constraint clearance")
        if c_pos == -1:
            continue
        cd, cj = 0, c_pos
        while cj < len(blk):
            if blk[cj] == "(":
                cd += 1
            elif blk[cj] == ")":
                cd -= 1
                if cd == 0:
                    cj += 1
                    break
            cj += 1
        c_blk = blk[c_pos:cj]
        m_clr = re.search(r"\(min\s+([0-9.]+)\s*(mm|mil)?\)", c_blk)
        if not m_clr:
            continue
        clr_mm = float(m_clr.group(1))
        if (m_clr.group(2) or "mm").lower() == "mil":
            clr_mm *= 0.0254

        m_cond = re.search(r'\(condition\s+"([^"]+)"\)', blk)
        if not m_cond:
            continue
        cond = m_cond.group(1)

        # Match net names via A.NetName == '...', A.NetName.matches('...'), A.NetClass == '...', A.inNetClass('...')
        exact_nets = set(re.findall(r"NetName\s*==\s*'([^']+)'", cond))
        glob_pats = re.findall(r"NetName\.matches\(\s*'([^']+)'\s*\)", cond)
        cls_names = set(re.findall(r"(?:NetClass\s*==\s*'|inNetClass\(\s*')([^']+)'", cond))

        for raw_net in net_names:
            net = str(raw_net).strip()
            if not net:
                continue
            matched = False
            if net in exact_nets or net.lstrip("/") in exact_nets:
                matched = True
            elif net_to_class and net_to_class.get(net) in cls_names:
                matched = True
            else:
                for gp in glob_pats:
                    try:
                        if fnmatch.fnmatchcase(net, gp) or re.search(gp, net):
                            matched = True
                            break
                    except re.error:
                        if fnmatch.fnmatchcase(net, gp):
                            matched = True
                            break
            if matched:
                per_net[net] = max(per_net.get(net, 0.0), round(clr_mm, 4))
    return per_net


def resolve_netclasses_from_pro(
    pcb_path: str,
    net_names: list[str] | set[str],
) -> dict[str, dict[str, float]]:
    """Resolve per-net full class rules (`track_width`, `clearance`, `via_diameter`, `via_drill`) from `<stem>.kicad_pro` + `<stem>.kicad_dru`."""
    pro_path = Path(pcb_path).expanduser().resolve().with_suffix(".kicad_pro")
    class_map: dict[str, dict[str, float]] = {}
    assignments: dict[str, Any] = {}
    patterns: list[Any] = []
    if pro_path.is_file():
        try:
            data = json.loads(pro_path.read_text(encoding="utf-8"))
            net_settings = data.get("net_settings") or {}
            for cls in net_settings.get("classes") or []:
                if isinstance(cls, dict) and cls.get("name"):
                    class_map[str(cls["name"])] = {
                        "track_width": float(cls.get("track_width", 0.25)),
                        "clearance": float(cls.get("clearance", 0.20)),
                        "via_diameter": float(cls.get("via_diameter", 0.6)),
                        "via_drill": float(cls.get("via_drill", 0.3)),
                    }
            assignments = net_settings.get("netclass_assignments") or {}
            patterns = net_settings.get("netclass_patterns") or []
        except (OSError, json.JSONDecodeError):
            pass

    resolved: dict[str, dict[str, float]] = {}
    net_to_class: dict[str, str] = {}
    for raw_net in net_names:
        net = str(raw_net).strip()
        if not net:
            continue
        cls_name = assignments.get(net)
        if not cls_name:
            for pat_entry in patterns:
                if not isinstance(pat_entry, dict):
                    continue
                pat = str(pat_entry.get("pattern", ""))
                if pat and (fnmatch.fnmatchcase(net, pat) or fnmatch.fnmatch(net.upper(), pat.upper())):
                    cls_name = str(pat_entry.get("netclass", ""))
                    break
        if cls_name:
            net_to_class[net] = str(cls_name)
        if cls_name and cls_name in class_map:
            resolved[net] = dict(class_map[cls_name])

    dru_clrs = parse_dru_clearances(pcb_path, net_names, net_to_class=net_to_class)
    for net, dru_clr in dru_clrs.items():
        if net in resolved:
            resolved[net]["clearance"] = max(resolved[net]["clearance"], dru_clr)
        else:
            resolved[net] = {
                "track_width": 0.25,
                "clearance": dru_clr,
                "via_diameter": 0.6,
                "via_drill": 0.3,
            }
    return resolved


def resolve_net_widths_from_pro(
    pcb_path: str,
    net_names: list[str] | set[str],
) -> dict[str, float]:
    """Resolve per-net track widths from `<stem>.kicad_pro` classes, assignments, and glob patterns."""
    return {net: info["track_width"] for net, info in resolve_netclasses_from_pro(pcb_path, net_names).items()}


def parse_kicad_netlist(netlist_text: str) -> dict[str, Any]:
    """Parse a KiCad S-expression `.net` file into `{components, nets, assignments}`."""
    try:
        import pcb_inspector
    except ImportError:
        from . import pcb_inspector

    tree = pcb_inspector._parse_sexpr(netlist_text)
    components: list[dict[str, str]] = []
    nets: list[str] = []
    assignments: list[dict[str, str]] = []

    comp_section = pcb_inspector._first_child(tree, "components")
    if comp_section:
        for comp in pcb_inspector._child_nodes(comp_section, "comp"):
            ref_node = pcb_inspector._first_child(comp, "ref")
            val_node = pcb_inspector._first_child(comp, "value")
            fp_node = pcb_inspector._first_child(comp, "footprint")
            ref = str(ref_node[1]) if ref_node and len(ref_node) >= 2 else ""
            if ref:
                components.append({
                    "reference": ref,
                    "value": str(val_node[1]) if val_node and len(val_node) >= 2 else "",
                    "footprint": str(fp_node[1]) if fp_node and len(fp_node) >= 2 else "",
                })

    nets_section = pcb_inspector._first_child(tree, "nets")
    if nets_section:
        for net_node in pcb_inspector._child_nodes(nets_section, "net"):
            name_node = pcb_inspector._first_child(net_node, "name")
            net_name = str(name_node[1]) if name_node and len(name_node) >= 2 else ""
            if not net_name or net_name.startswith("unconnected-("):
                continue
            nets.append(net_name)
            for node in pcb_inspector._child_nodes(net_node, "node"):
                ref_n = pcb_inspector._first_child(node, "ref")
                pin_n = pcb_inspector._first_child(node, "pin")
                if ref_n and pin_n and len(ref_n) >= 2 and len(pin_n) >= 2:
                    assignments.append({
                        "reference": str(ref_n[1]),
                        "pad": str(pin_n[1]),
                        "net": net_name,
                    })

    return {"components": components, "nets": sorted(set(nets)), "assignments": assignments}


def _resolve_footprint_path_for_id(fp_id: str, project_dir: str) -> Path | None:
    """Resolve a KiCad `Lib:Footprint` identifier to an on-disk `.kicad_mod` file."""
    if not fp_id.strip():
        return None
    try:
        import library_manager
    except ImportError:
        from . import library_manager

    if ":" in fp_id:
        want_lib, want_name = fp_id.split(":", 1)
    else:
        want_lib, want_name = "", fp_id.strip()

    for lib_name, pretty_dir, _src in library_manager._collect_library_locations("footprint", project_dir):
        if want_lib and lib_name != want_lib:
            continue
        cand = pretty_dir / f"{want_name}.kicad_mod"
        if cand.is_file():
            return cand
    return None


def _propagate_properties_to_pcb(pcb_path: Path, prop_map: dict[str, dict[str, str]]) -> int:
    """Stamp `LCSC`/`MPN`/`Datasheet` properties from schematic onto matching PCB footprints."""
    if not prop_map:
        return 0
    text = pcb_path.read_text(encoding="utf-8", errors="replace")
    parts: list[str] = []
    last = 0
    stamped = 0
    for start, end, block in _extract_footprint_blocks(text):
        m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block)
        ref = m_ref.group(1) if m_ref else ""
        wanted = prop_map.get(ref)
        if not wanted:
            continue
        updated = block
        changed = False
        for k, v in wanted.items():
            if not v:
                continue
            pat = rf'(\(property\s+"{re.escape(k)}"\s+)"[^"]*"'
            if re.search(pat, updated):
                updated = re.sub(pat, rf'\1"{v}"', updated, count=1)
                changed = True
            else:
                prop_blk = (
                    f'\t\t(property "{k}" "{v}"\n'
                    f'\t\t\t(at 0 0 0)\n'
                    f'\t\t\t(layer "F.Fab")\n'
                    f'\t\t\t(hide yes)\n'
                    f'\t\t\t(uuid "{uuid.uuid4()}")\n'
                    f'\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n'
                    f'\t\t)'
                )
                ins = updated.find("\n\t\t(pad ")
                if ins == -1:
                    ins = updated.rfind(")")
                updated = updated[:ins] + "\n" + prop_blk + updated[ins:]
                changed = True
        if changed:
            parts.append(text[last:start])
            parts.append(updated)
            last = end
            stamped += 1
    if stamped:
        parts.append(text[last:])
        pcb_path.write_text("".join(parts), encoding="utf-8")
    return stamped


def sync_pcb_from_schematic(
    pcb_path: str,
    sch_path: str = "",
    output_path: str | None = None,
    cli: Any | None = None,
    netlist_file: str = "",
    strict: bool = False,
    dry_run: bool = False,
    place_missing_footprints: bool = True,
) -> dict[str, Any]:
    """True headless F8: export `.kicad_sch` netlist, optionally place missing footprints, propagate LCSC/MPN, and sync nets."""
    import tempfile

    try:
        import pcb_inspector
        import schematic_generator
    except ImportError:
        from . import pcb_inspector, schematic_generator

    pcb = Path(pcb_path).expanduser().resolve()
    if not pcb.is_file():
        return {"status": "error", "error": f"PCB file not found: {pcb}"}

    sch = Path(sch_path).expanduser().resolve() if sch_path else pcb.with_suffix(".kicad_sch")
    net_text = ""
    if netlist_file:
        nf = Path(netlist_file).expanduser().resolve()
        if not nf.is_file():
            return {"status": "error", "error": f"Netlist file not found: {nf}"}
        net_text = nf.read_text(encoding="utf-8", errors="replace")
    else:
        if not sch.is_file():
            return {"status": "error", "error": f"Schematic file not found: {sch}"}
        if cli is None:
            try:
                from cli_wrapper import KiCadCLI
            except ImportError:
                from .cli_wrapper import KiCadCLI
            cli = KiCadCLI()
        with tempfile.TemporaryDirectory(prefix="kicad_sch_sync_") as tmp:
            out_net = Path(tmp) / f"{sch.stem}.net"
            exp = cli.export_sch_netlist(str(sch), str(out_net))
            if exp.get("status") not in ("ok", "ok_staged") or not out_net.is_file():
                return {"status": "error", "error": f"Failed to export schematic netlist: {exp}"}
            net_text = out_net.read_text(encoding="utf-8", errors="replace")

    parsed = parse_kicad_netlist(net_text)
    sch_props: dict[str, dict[str, str]] = {}
    if sch.is_file():
        sch_info = schematic_generator.read_schematic(str(sch), compact=True)
        if sch_info.get("status") == "ok":
            for c in sch_info.get("components") or []:
                ref = str(c.get("reference", ""))
                if not ref:
                    continue
                pm: dict[str, str] = {}
                if c.get("lcsc"):
                    pm["LCSC"] = str(c["lcsc"])
                if c.get("mpn"):
                    pm["MPN"] = str(c["mpn"])
                if c.get("datasheet"):
                    pm["Datasheet"] = str(c["datasheet"])
                if pm:
                    sch_props[ref] = pm

    layout = pcb_inspector.inspect_pcb_layout(str(pcb), compact=False)
    pcb_refs = {
        str(fp.get("reference") or fp.get("ref") or "")
        for fp in layout.get("footprints", [])
        if fp.get("reference") or fp.get("ref")
    }
    comp_by_ref = {c["reference"]: c for c in parsed["components"] if not c["reference"].startswith("#")}
    sch_refs = set(comp_by_ref)

    missing_on_pcb = sorted(sch_refs - pcb_refs)
    extra_on_pcb = sorted(r for r in (pcb_refs - sch_refs) if not r.upper().startswith(("H", "FID", "TP", "MH")))

    planned_additions: list[dict[str, Any]] = []
    unresolved_footprints: list[dict[str, str]] = []
    if place_missing_footprints and missing_on_pcb:
        bbox = layout.get("board_bbox") or {"min_x": 0.0, "min_y": 0.0, "max_x": 100.0, "max_y": 80.0}
        start_x = float(bbox["min_x"]) + 10.0
        start_y = float(bbox["min_y"]) + 10.0
        max_x = max(start_x + 20.0, float(bbox["max_x"]) - 10.0)
        col_step, row_step = 12.0, 10.0
        cx, cy = start_x, start_y
        for ref in missing_on_pcb:
            cinfo = comp_by_ref[ref]
            fp_id = cinfo.get("footprint", "")
            fp_path = _resolve_footprint_path_for_id(fp_id, str(pcb.parent))
            if fp_path is None:
                unresolved_footprints.append({"reference": ref, "footprint": fp_id})
                continue
            planned_additions.append({
                "fp_path": str(fp_path),
                "reference": ref,
                "value": cinfo.get("value", ref),
                "x": round(cx, 3),
                "y": round(cy, 3),
                "anchor": "center",
            })
            cx += col_step
            if cx > max_x:
                cx = start_x
                cy += row_step

    effective_refs = pcb_refs | {item["reference"] for item in planned_additions}
    applicable_assignments = [
        a for a in parsed["assignments"] if a["reference"] in effective_refs
    ]
    if dry_run:
        return {
            "status": "ok",
            "dry_run": True,
            "pcb_path": str(pcb),
            "schematic_components": len(sch_refs),
            "pcb_components": len(pcb_refs),
            "missing_on_pcb": missing_on_pcb,
            "footprints_to_place": [item["reference"] for item in planned_additions],
            "unresolved_footprints": unresolved_footprints,
            "extra_on_pcb": extra_on_pcb,
            "net_count": len(parsed["nets"]),
            "assignments_planned": len(applicable_assignments),
        }

    target_pcb = output_path or str(pcb)
    working_pcb = str(pcb)
    placed_refs: list[str] = []
    if planned_additions:
        add_res = pcb_editor.add_footprints_to_pcb(
            pcb_path=working_pcb,
            footprints=planned_additions,
            output_path=target_pcb,
        )
        if add_res.get("status") == "error":
            return add_res
        working_pcb = str(add_res.get("saved_path") or target_pcb)
        placed_refs = list(add_res.get("added_footprints") or [])
        missing_on_pcb = sorted(set(missing_on_pcb) - set(placed_refs))

    if parsed["nets"]:
        decl_res = add_nets_to_pcb(working_pcb, parsed["nets"], output_path=target_pcb)
        if decl_res.get("status") == "error":
            return decl_res
        working_pcb = str(decl_res.get("saved_path") or target_pcb)

    assign_res = assign_pad_nets(
        working_pcb,
        applicable_assignments,
        output_path=target_pcb,
        strict=strict,
    )
    final_pcb = str(assign_res.get("saved_path") or target_pcb)
    stamped_props = _propagate_properties_to_pcb(Path(final_pcb), sch_props) if Path(final_pcb).is_file() else 0

    return {
        "status": assign_res.get("status", "ok"),
        "pcb_path": final_pcb,
        "saved_path": final_pcb,
        "schematic_components": len(sch_refs),
        "pcb_components": len(pcb_refs) + len(placed_refs),
        "placed_footprints": placed_refs,
        "missing_on_pcb": missing_on_pcb,
        "unresolved_footprints": unresolved_footprints,
        "extra_on_pcb": extra_on_pcb,
        "properties_propagated": stamped_props,
        "net_count": len(parsed["nets"]),
        "assignments_applied": len(applicable_assignments),
        "assign_details": assign_res,
    }
