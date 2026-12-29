"""FastMCP server exposing 15 focused AI-first tools for KiCad 10 hardware design (Headless + Live IPC)."""

from __future__ import annotations

import functools
import importlib
import inspect
import json
import sys
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from mcp.server.fastmcp import FastMCP
from pydantic import Field

_PACKAGE_DIR = Path(__file__).resolve().parent
if str(_PACKAGE_DIR) not in sys.path:
    sys.path.insert(0, str(_PACKAGE_DIR))

from cli_wrapper import KiCadCLI
import circuit_blocks
from core.backend import get_backend_status, resolve_backend
from core.rule_engine import (
    RuleEngine,
    audit_diff_pairs,
    audit_keepout_violations,
    audit_return_paths,
    collect_compact_metrics,
)
from core.transactions import TransactionManager
import electrical_editor
import engineering_calc
import lcsc_importer
import library_manager
import manufacturing_export
import part_lookup
import pcb_editor
import pcb_inspector
import pipeline
import placement_solver
import project_generator
import schematic_generator
import spice_simulator
import trajectory_logger
import visual_crop

DEFAULT_SCHEMA_DIR: Path = (
    Path.home() / ".gemini" / "antigravity" / "mcp" / "kicad-orchestrator_kicad_mcp"
)

mcp = FastMCP("kicad-mcp")
_cli: KiCadCLI | None = None


def _get_cli() -> KiCadCLI:
    """Lazily instantiate and return the cached `KiCadCLI` wrapper."""
    global _cli
    if _cli is None:
        _cli = KiCadCLI()
    return _cli


_READ_ONLY_ACTIONS: frozenset[str] = frozenset({
    "read", "inspect", "get", "list", "footprint_info",
    "inspect_footprints", "footprints_info", "list_snapshots", "check", "parse_bom",
})


import threading

_TRAJ_LOCAL = threading.local()


def _track_trajectory(tool_name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Opt-in RL trajectory logger decorator for mutating MCP tools (`KICAD_MCP_TRAJECTORY_LOG=1`)."""
    def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            if not trajectory_logger.is_trajectory_recording_enabled():
                return fn(*args, **kwargs)
            if getattr(_TRAJ_LOCAL, "active", False):
                return fn(*args, **kwargs)
            bound = sig.bind_partial(*args, **kwargs)
            bound.apply_defaults()
            call_args = dict(bound.arguments)
            act = str(call_args.get("action", "")).strip().lower()
            if call_args.get("dry_run") or act in _READ_ONLY_ACTIONS:
                return fn(*args, **kwargs)

            _TRAJ_LOCAL.active = True
            try:
                include_drc = trajectory_logger.is_trajectory_drc_enabled()
                cli = None
                if include_drc:
                    try:
                        cli = _get_cli()
                    except Exception:
                        cli = None
                pcb_before, proj_before = trajectory_logger.resolve_pcb_and_project_dir(call_args)
                m_before = (
                    trajectory_logger.collect_compact_pcb_metrics(pcb_before, include_drc=include_drc, cli=cli)
                    if pcb_before
                    else None
                )
                result = fn(*args, **kwargs)
                pcb_after, proj_after = trajectory_logger.resolve_pcb_and_project_dir(call_args, result)
                proj_dir = proj_after or proj_before
                m_after = (
                    trajectory_logger.collect_compact_pcb_metrics(pcb_after, include_drc=include_drc, cli=cli)
                    if pcb_after
                    else None
                )
                if proj_dir is not None:
                    try:
                        trajectory_logger.append_trajectory_record(
                            project_dir=proj_dir,
                            tool_name=tool_name,
                            args=call_args,
                            result=result,
                            metrics_before=m_before,
                            metrics_after=m_after,
                            session_id=trajectory_logger.default_trajectory_session_id(),
                        )
                    except Exception:
                        pass
                return result
            finally:
                _TRAJ_LOCAL.active = False

        return _wrapped
    return _decorator


def _call_generator(func_name: str, *args: Any, **kwargs: Any) -> Any:
    """Import `generators.<func_name>` on demand and invoke it with clear error reporting."""
    try:
        generators_mod = importlib.import_module("generators")
    except Exception as exc:
        return {"status": "error", "error": f"Failed to import 'generators': {exc}"}

    func: Callable[..., Any] | None = getattr(generators_mod, func_name, None)
    if func is None or not callable(func):
        return {"status": "error", "error": f"Generator function 'generators.{func_name}' is not implemented."}
    return func(*args, **kwargs)


def sync_mcp_schemas(schema_dir: str | Path | None = None) -> dict[str, Any]:
    """Write `<tool.name>.json` schema files for active FastMCP tools and remove stale JSON schemas."""
    target_dir = (
        Path(schema_dir).expanduser().resolve()
        if schema_dir is not None
        else DEFAULT_SCHEMA_DIR
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    tools = mcp._tool_manager.list_tools()
    active_names = {tool.name for tool in tools}
    removed_tools: list[str] = []
    for existing_file in target_dir.glob("*.json"):
        if existing_file.stem not in active_names:
            existing_file.unlink()
            removed_tools.append(existing_file.stem)

    written_tools: list[str] = []
    for tool in tools:
        params = tool.parameters
        assert isinstance(params, dict) and params.get("type") == "object", (
            f"Tool '{tool.name}' parameters schema must have type='object', got {params!r}"
        )
        payload = {
            "name": tool.name,
            "description": tool.description,
            "parameters": params,
        }
        (target_dir / f"{tool.name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        written_tools.append(tool.name)

    return {
        "status": "ok",
        "schema_dir": str(target_dir),
        "tool_count": len(written_tools),
        "tools": sorted(written_tools),
        "removed_tools": sorted(removed_tools),
    }


@mcp.tool()
def project(
    action: str = "decisions",
    project_dir: str = "",
    project_name: str = "LED_Controller",
    width_mm: float = 100.0,
    height_mm: float = 80.0,
    board_thickness_mm: float = 1.6,
    layers: int = 2,
    stackup_preset: str = "",
    overwrite: bool = False,
    source: str = "",
    decision_action: str = "check",
    decisions: dict[str, Any] | None = None,
    bom_or_pcb_path: str | None = None,
    pcb_path: str = "",
    label: str = "",
    snapshot_id: str = "",
) -> Any:
    """Manage KiCad project lifecycle & transactional snapshots: `create` (`layers=2|4|6`, fab `stackup_preset`), `parse_bom`, `decisions`, `snapshot`, `rollback`, `list_snapshots`."""
    act = action.strip().lower()
    if act == "create":
        return project_generator.create_kicad_project(
            project_dir=project_dir,
            project_name=project_name,
            width_mm=width_mm,
            height_mm=height_mm,
            board_thickness_mm=board_thickness_mm,
            layers=layers,
            stackup_preset=stackup_preset,
            overwrite=overwrite,
        )
    if act in ("parse_bom", "parse"):
        return _call_generator("parse_bom_spec", source or bom_or_pcb_path or project_dir)
    if act in ("decisions", "check", "load", "save"):
        d_act = decision_action if act == "decisions" else act
        return pcb_inspector.manage_design_decisions(
            project_dir=project_dir,
            action=d_act,
            decisions=decisions,
            bom_or_pcb_path=bom_or_pcb_path,
        )
    if act in ("snapshot", "rollback", "list_snapshots"):
        target_pcb = pcb_path or (bom_or_pcb_path or "")
        root_dir = project_dir or (str(Path(target_pcb).expanduser().resolve().parent) if target_pcb else "")
        if not root_dir:
            return {"status": "error", "error": f"'{act}' requires 'project_dir' or 'pcb_path'."}
        tm = TransactionManager(root_dir)
        if act == "list_snapshots":
            return tm.list_snapshots()
        if not target_pcb:
            return {"status": "error", "error": f"'{act}' requires 'pcb_path'."}
        if act == "snapshot":
            metrics = collect_compact_metrics(target_pcb)
            return tm.snapshot(target_pcb, label=label, metrics=metrics)
        return tm.rollback(target_pcb, snapshot_id=snapshot_id)
    return {
        "status": "error",
        "error": f"Unsupported project action '{action}'. Use: create, parse_bom, decisions, snapshot, rollback, list_snapshots.",
    }


@mcp.tool()
def module(
    action: str = "list",
    module_name: str = "",
    output_dir: str = "",
    kind: str = "both",
    overrides: dict[str, Any] | None = None,
    query: str = "",
    lcsc_id: str = "",
    source: str = "",
    project_dir: str = "",
    lib_name: str = "Project_Local",
    extra_dirs: list[str] | None = None,
    spec: dict[str, Any] | None = None,
    limit: int = 25,
    use_cli: bool = True,
    online: bool = True,
    datasheet_path: str = "",
) -> Any:
    """Manage KiCad libraries, parts & JLCPCB supply chain: `lookup_part`, `search`, `verify`, `install`, `install_lcsc`, `generate_custom`, `preflight_bom`, `list`, `generate`."""
    act = action.strip().lower()
    cli = None
    if use_cli:
        try:
            cli = _get_cli()
        except Exception:
            cli = None

    if act in ("lookup_part", "lookup", "datasheet"):
        return part_lookup.lookup_part(
            query=query or module_name or lcsc_id,
            project_dir=project_dir,
            extra_dirs=extra_dirs,
            online=online,
            limit=min(limit, 20),
            datasheet_path=datasheet_path,
        )
    if act == "install_lcsc":
        code = lcsc_id or query or module_name
        if not code or not project_dir:
            return {"status": "error", "error": "install_lcsc requires 'lcsc_id' (e.g. 'C165948') and 'project_dir'."}
        return lcsc_importer.install_lcsc_part(
            lcsc_id=code,
            project_dir=project_dir,
            lib_name=lib_name,
            cli=cli,
        )
    if act in ("preflight_bom", "bom_preflight"):
        target = source or output_dir or project_dir
        if not target:
            return {"status": "error", "error": "preflight_bom requires 'source' (.kicad_pcb or .kicad_sch)."}
        return lcsc_importer.preflight_bom(target_path=target, online=online)
    if act == "search":
        return library_manager.search_libraries(
            query=query or module_name,
            kind=kind,
            project_dir=project_dir,
            extra_dirs=extra_dirs,
            limit=limit,
        )
    if act == "verify":
        target = source or output_dir
        if not target:
            return {"status": "error", "error": "verify requires 'source' (path to .kicad_mod or .kicad_sym)."}
        return library_manager.verify_library_asset(target, kind=kind if kind != "both" else "auto", cli=cli)
    if act == "install":
        if not source or not project_dir:
            return {"status": "error", "error": "install requires both 'source' (file or URL) and 'project_dir'."}
        return library_manager.install_library_asset(
            source=source,
            project_dir=project_dir,
            lib_name=lib_name,
            kind=kind if kind != "both" else "auto",
            cli=cli,
        )
    if act == "generate_custom" or (act == "generate" and spec is not None):
        if not spec:
            return {"status": "error", "error": "generate_custom requires 'spec' dictionary."}
        target_out = output_dir or project_dir
        if not target_out:
            return {"status": "error", "error": "generate_custom requires 'output_dir' or 'project_dir'."}
        res = _call_generator("generate_parametric_component", spec, target_out, kind)
        if res.get("status") == "ok" and project_dir:
            import shutil

            proj_root = Path(project_dir).expanduser().resolve()
            installed: dict[str, Any] = {}
            for k in ("footprint", "symbol"):
                item = res.get(k)
                if isinstance(item, dict) and item.get("file_path"):
                    installed[k] = library_manager.install_library_asset(
                        source=item["file_path"],
                        project_dir=project_dir,
                        lib_name=lib_name,
                        kind=k,
                        cli=cli,
                    )
            for asset_key, subdir in (("model_3d", "models"), ("spice", "spice")):
                item = res.get(asset_key)
                src_str = item.get("file_path") if isinstance(item, dict) else None
                if src_str and Path(src_str).is_file():
                    dest_dir = proj_root / subdir
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest_file = dest_dir / Path(src_str).name
                    if Path(src_str).resolve() != dest_file.resolve():
                        shutil.copy2(src_str, dest_file)
                    installed[asset_key] = {"status": "ok", "installed_path": str(dest_file)}
            res["installed"] = installed
        return res
    if act == "list":
        return _call_generator("list_supported_modules")
    if act == "generate":
        normalized = kind.strip().lower()
        if normalized == "footprint":
            return _call_generator("generate_footprint", module_name, output_dir, overrides)
        if normalized == "symbol":
            return _call_generator("generate_symbol", module_name, output_dir, overrides)
        if normalized == "both":
            fp_res = _call_generator("generate_footprint", module_name, output_dir, overrides)
            sym_res = _call_generator("generate_symbol", module_name, output_dir, overrides)
            ok = fp_res.get("status") != "error" and sym_res.get("status") != "error"
            return {"status": "ok" if ok else "error", "module_name": module_name, "footprint": fp_res, "symbol": sym_res}
        return {"status": "error", "error": f"Unsupported kind '{kind}'. Use: footprint, symbol, both."}
    return {
        "status": "error",
        "error": f"Unsupported module action '{action}'. Use: lookup_part, search, verify, install, install_lcsc, generate_custom, preflight_bom, list, generate.",
    }


@mcp.tool()
@_track_trajectory("schematic")
def schematic(
    action: str = "read",
    sch_path: str = "",
    output_path: str = "",
    project_name: str = "",
    components: list[dict[str, Any]] | None = None,
    nets: list[dict[str, Any]] | None = None,
    title: str = "",
    remove_references: list[str] | None = None,
    power_nets: list[str] | None = None,
    add_pwr_flag: bool = True,
    pins: list[Any] | None = None,
    sheet_name: str = "",
    sheet_file: str = "",
    edits: dict[str, Any] | None = None,
    compact: bool = True,
) -> dict[str, Any]:
    """Full CRUD for KiCad 10 `.kicad_sch`: `read` (recursive subsheets), `create`, `append` (supports wiring to existing symbols), `edit` (`update_properties`, `relabel_pins`, `add_pins_connections`), `remove` (cleans dangling wires/labels), `add_power`, `add_no_connect`, `add_subsheet`."""
    act = action.strip().lower()
    target = sch_path or output_path
    if act in ("read", "inspect", "get"):
        return schematic_generator.read_schematic(sch_path=target, compact=compact)
    if act == "create":
        return schematic_generator.create_schematic(
            output_path=target,
            project_name=project_name,
            components=components or [],
            nets=nets or [],
            title=title,
            append=False,
        )
    if act == "edit":
        return schematic_generator.edit_schematic(
            sch_path=target,
            edits=edits or {},
            output_path=output_path or None,
        )
    if act in ("append", "add", "update"):
        return schematic_generator.create_schematic(
            output_path=target,
            project_name=project_name,
            components=components or [],
            nets=nets or [],
            title=title,
            append=True,
            remove_references=remove_references,
        )
    if act == "remove":
        return schematic_generator.create_schematic(
            output_path=target,
            project_name=project_name,
            components=components or [],
            nets=nets or [],
            title=title,
            append=True,
            remove_references=remove_references,
        )
    if act in ("add_power", "power"):
        return schematic_generator.add_power_symbols(
            sch_path=target,
            project_name=project_name or Path(target).stem,
            power_nets=power_nets or ["GND", "+3V3"],
            add_pwr_flag=add_pwr_flag,
        )
    if act in ("add_no_connect", "no_connect"):
        return schematic_generator.add_no_connects(sch_path=target, pins=pins or [])
    if act in ("add_subsheet", "subsheet"):
        if not sheet_name or not sheet_file:
            return {"status": "error", "error": "add_subsheet requires 'sheet_name' and 'sheet_file'."}
        return schematic_generator.add_subsheet(
            sch_path=target,
            sheet_name=sheet_name,
            sheet_file=sheet_file,
            pins=pins,
        )
    return {
        "status": "error",
        "error": f"Unsupported schematic action '{action}'. Use: read, create, append, edit, remove, add_power, add_no_connect, add_subsheet.",
    }


@mcp.tool()
@_track_trajectory("circuit_block")
def circuit_block(
    action: str = "list",
    block_name: str = "",
    sch_path: str = "",
    project_name: str = "",
    prefix: str = "",
    params: dict[str, Any] | None = None,
    origin_x: float = 20.0,
    origin_y: float = 20.0,
) -> dict[str, Any]:
    """List or insert verified parametric subcircuit blocks (`usb_c_power_esd`, `buck_dcdc`, `ldo_reg`, `mcu_min_system`, `i2c_pullups`, `rs485_transceiver`, `reverse_polarity_pmos`)."""
    act = action.strip().lower()
    if act == "list":
        return circuit_blocks.list_circuit_blocks()
    if act in ("insert", "add"):
        if not block_name or not sch_path:
            return {"status": "error", "error": "insert requires 'block_name' and 'sch_path'."}
        return circuit_blocks.insert_circuit_block(
            block_name=block_name,
            sch_path=sch_path,
            project_name=project_name or Path(sch_path).stem,
            prefix=prefix,
            params=params,
            origin_x=origin_x,
            origin_y=origin_y,
        )
    return {"status": "error", "error": f"Unsupported circuit_block action '{action}'. Use: list, insert."}


@mcp.tool()
def spice_sim(
    analysis: str = "op",
    netlist_text: str = "",
    target_path: str = "",
    sources: list[str] | None = None,
    expected_voltages: dict[str, dict[str, float]] | None = None,
    probe_node: str = "",
    timeout_s: int = 30,
) -> dict[str, Any]:
    """Run headless SPICE simulation (`.op`, `.ac`, `.tran`) via KiCad 10's bundled `ngspice` shared library."""
    cli = None
    try:
        cli = _get_cli()
    except Exception:
        cli = None
    return spice_simulator.run_spice_simulation(
        netlist_text=netlist_text,
        target_path=target_path,
        analysis=analysis,
        sources=sources,
        expected_voltages=expected_voltages,
        probe_node=probe_node,
        timeout_s=timeout_s,
        cli=cli,
    )


@mcp.tool()
@_track_trajectory("pcb_layout")
def pcb_layout(
    action: str = "read",
    pcb_path: str = "",
    compact: bool = True,
    fp_paths: list[str] | None = None,
    footprints: list[dict[str, Any]] | None = None,
    board_outline: dict[str, Any] | None = None,
    footprint_placements: dict[str, dict[str, Any]] | None = None,
    replace_footprints: dict[str, str | dict[str, Any]] | None = None,
    remove_footprints: list[str] | None = None,
    auto_fit_outline: dict[str, Any] | float | None = None,
    zones: list[dict[str, Any]] | None = None,
    clean_silkscreen: bool | dict[str, Any] = False,
    clear_graphics_layers: list[str] | None = None,
    graphics: list[dict[str, Any]] | None = None,
    output_path: str | None = None,
    dry_run: bool = False,
    backend: str = "auto",
) -> dict[str, Any]:
    """Manage `.kicad_pcb` geometry & footprints: `read`, `footprint_info`, `add` (supports `anchor='origin'|'center'`, `board_only=True`, `exclude_from_bom`, `flip`), `update` (`anchor='origin'|'center'`), `remove`, `set_outline` (rect/polygon/cutouts/`mouse_bites`), `clean_silkscreen`, `graphics` (auto-mirrors `B.SilkS`). Supports live KiCad 10 IPC when `backend='auto'|'ipc'`."""
    act = action.strip().lower()
    if act in ("footprint_info", "inspect_footprints", "footprints_info"):
        return pcb_inspector.inspect_footprint_files(fp_paths=fp_paths or [])
    if act in ("read", "inspect", "get"):
        return pcb_inspector.inspect_pcb_layout(pcb_path=pcb_path, compact=compact)
    if act == "add":
        return pcb_editor.add_footprints_to_pcb(
            pcb_path=pcb_path,
            footprints=footprints or [],
            output_path=output_path,
            dry_run=dry_run,
        )
    if act == "set_outline":
        return pcb_editor.edit_pcb_layout(
            pcb_path=pcb_path,
            board_outline=board_outline,
            auto_fit_outline=auto_fit_outline,
            output_path=output_path,
            dry_run=dry_run,
        )
    if act == "clean_silkscreen":
        return pcb_editor.edit_pcb_layout(
            pcb_path=pcb_path,
            clean_silkscreen=clean_silkscreen if clean_silkscreen else True,
            output_path=output_path,
            dry_run=dry_run,
        )
    if act == "graphics":
        return pcb_editor.edit_pcb_layout(
            pcb_path=pcb_path,
            graphics=graphics,
            clear_graphics_layers=clear_graphics_layers,
            output_path=output_path,
            dry_run=dry_run,
        )
    # Backward-compatible delegation to pcb_placement for legacy callers
    if act in ("auto_place", "snap_edges", "resolve_collisions", "optimize_orientations", "add_standoffs"):
        return pcb_placement(action=act, pcb_path=pcb_path, output_path=output_path, dry_run=dry_run)
    if act in ("update", "edit", "remove", "clean"):
        # Route pure footprint placement updates through Live IPC when session-pinned
        if (
            footprint_placements
            and not any([board_outline, replace_footprints, remove_footprints, auto_fit_outline, zones, clean_silkscreen, clear_graphics_layers, graphics])
        ):
            be = resolve_backend(pcb_path=pcb_path, mode=backend)
            if be.mode == "ipc":
                return be.move_footprints(
                    pcb_path=pcb_path,
                    placements=footprint_placements,
                    output_path=output_path,
                    dry_run=dry_run,
                )
        return pcb_editor.edit_pcb_layout(
            pcb_path=pcb_path,
            board_outline=board_outline,
            footprint_placements=footprint_placements,
            zones=zones,
            output_path=output_path,
            replace_footprints=replace_footprints,
            auto_fit_outline=auto_fit_outline,
            clean_silkscreen=clean_silkscreen,
            graphics=graphics,
            remove_footprints=remove_footprints,
            clear_graphics_layers=clear_graphics_layers,
            dry_run=dry_run,
        )
    return {
        "status": "error",
        "error": f"Unsupported pcb_layout action '{action}'. Use: read, footprint_info, add, update, remove, set_outline, clean_silkscreen, graphics.",
    }


@mcp.tool()
@_track_trajectory("pcb_placement")
def pcb_placement(
    action: str = "auto_place",
    pcb_path: str = "",
    ref: str = "",
    anchor_ref: str = "",
    anchor_pad: str = "",
    side: str = "nearest_free",
    distance_mm: float = 1.5,
    align_rotation: bool = True,
    refs: list[str] | None = None,
    origin_x: float = 15.0,
    origin_y: float = 15.0,
    spacing_mm: float = 1.0,
    max_width_mm: float = 35.0,
    layer: str | None = None,
    pinned_refs: list[str] | None = None,
    target_refs: list[str] | None = None,
    edge_margin_mm: float = 0.2,
    min_clearance_mm: float = 0.5,
    respect_protected_tht: bool = True,
    drill_mm: float = 2.2,
    keepout_dia_mm: float = 4.8,
    positions: list[dict[str, float]] | None = None,
    output_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """2.5D PCB placement solver: `place_relative` (pin-anchored decoupling/XTAL), `place_cluster` (functional block), `snap_edges`, `optimize_orientations`, `resolve_collisions`, `auto_place`, `add_standoffs`."""
    act = action.strip().lower()
    if act == "place_relative":
        if not ref or not anchor_ref:
            return {"status": "error", "error": "place_relative requires 'ref' and 'anchor_ref'."}
        return placement_solver.place_relative(
            pcb_path=pcb_path,
            ref=ref,
            anchor_ref=anchor_ref,
            anchor_pad=anchor_pad,
            side=side,
            distance_mm=distance_mm,
            align_rotation=align_rotation,
            min_clearance_mm=min_clearance_mm,
            dry_run=dry_run,
            output_path=output_path,
        )
    if act == "place_cluster":
        if not refs:
            return {"status": "error", "error": "place_cluster requires non-empty 'refs' list."}
        return placement_solver.place_cluster(
            pcb_path=pcb_path,
            refs=refs,
            origin_x=origin_x,
            origin_y=origin_y,
            spacing_mm=spacing_mm,
            max_width_mm=max_width_mm,
            layer=layer,
            dry_run=dry_run,
            output_path=output_path,
        )
    if act == "add_standoffs":
        return placement_solver.add_module_standoffs(
            pcb_path=pcb_path,
            target_modules=target_refs,
            drill_mm=drill_mm,
            keepout_dia_mm=keepout_dia_mm,
            positions=positions,
            dry_run=dry_run,
            output_path=output_path,
        )
    if act == "snap_edges":
        return placement_solver.snap_edge_connectors(
            pcb_path=pcb_path,
            edge_margin_mm=edge_margin_mm,
            pinned_refs=pinned_refs,
            target_refs=target_refs,
            respect_protected_tht=respect_protected_tht,
            dry_run=dry_run,
            output_path=output_path,
        )
    if act == "resolve_collisions":
        return placement_solver.resolve_collisions(
            pcb_path=pcb_path,
            min_clearance_mm=min_clearance_mm,
            pinned_refs=pinned_refs,
            respect_protected_tht=respect_protected_tht,
            dry_run=dry_run,
            output_path=output_path,
        )
    if act == "optimize_orientations":
        return placement_solver.optimize_orientations(
            pcb_path=pcb_path,
            pinned_refs=pinned_refs,
            respect_protected_tht=respect_protected_tht,
            dry_run=dry_run,
            output_path=output_path,
        )
    if act == "auto_place":
        return placement_solver.auto_place_pcb(
            pcb_path=pcb_path,
            edge_margin_mm=edge_margin_mm,
            min_clearance_mm=min_clearance_mm,
            pinned_refs=pinned_refs,
            respect_protected_tht=respect_protected_tht,
            dry_run=dry_run,
            output_path=output_path,
        )
    return {
        "status": "error",
        "error": f"Unsupported pcb_placement action '{action}'. Use: place_relative, place_cluster, snap_edges, optimize_orientations, resolve_collisions, auto_place, add_standoffs.",
    }


@mcp.tool()
@_track_trajectory("pcb_zones")
def pcb_zones(
    action: str = "add_copper",
    pcb_path: str = "",
    zones: list[dict[str, Any]] | None = None,
    keepout_zones: list[dict[str, Any]] | None = None,
    remove_filter: dict[str, Any] | None = None,
    force_when_locked: bool = False,
    output_path: str | None = None,
    dry_run: bool = False,
    backend: str = "auto",
) -> dict[str, Any]:
    """Manage PCB copper pours & rule-area keepouts: `add_copper` (`priority`, `connect_pads: thermal|solid`, `island_removal_mode`), `add_keepout` (RF/inductor/HV), `remove`, `refill`."""
    act = action.strip().lower()
    if act in ("refill", "refill_zones"):
        be = resolve_backend(pcb_path=pcb_path, mode=backend)
        if be.mode == "ipc":
            return be.refill_zones(pcb_path=pcb_path, output_path=output_path, force_when_locked=force_when_locked)
        return _get_cli().refill_pcb_zones(
            pcb_path=pcb_path,
            output_path=output_path,
            force_when_locked=force_when_locked,
        )
    if act in ("add_copper", "add"):
        return pcb_editor.edit_pcb_zones(
            pcb_path=pcb_path,
            add_copper=zones or [],
            output_path=output_path,
            dry_run=dry_run,
        )
    if act in ("add_keepout", "keepout"):
        return pcb_editor.edit_pcb_zones(
            pcb_path=pcb_path,
            add_keepout=keepout_zones or zones or [],
            output_path=output_path,
            dry_run=dry_run,
        )
    if act == "remove":
        return pcb_editor.edit_pcb_zones(
            pcb_path=pcb_path,
            remove_filter=remove_filter or {"all": True},
            output_path=output_path,
            dry_run=dry_run,
        )
    return {"status": "error", "error": f"Unsupported pcb_zones action '{action}'. Use: add_copper, add_keepout, remove, refill."}


@mcp.tool()
@_track_trajectory("pcb_nets")
def pcb_nets(
    action: str = "sync_from_schematic",
    pcb_path: str = "",
    output_path: str | None = None,
    nets: list[Any] | None = None,
    components: list[dict[str, Any]] | None = None,
    assignments: list[dict[str, Any]] | None = None,
    netlist_path: str = "",
    gnd_zone: dict[str, Any] | None = None,
    strict: bool = True,
    preset: str = "standard_2layer",
    classes: list[dict[str, Any]] | None = None,
    patterns: list[dict[str, str]] | None = None,
    custom_rules: list[dict[str, Any]] | None = None,
    min_track_width_mm: float = 0.2,
    sch_path: str = "",
    place_missing_footprints: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Manage PCB nets, F8 sync & fab netclasses: `sync_from_schematic` (auto-places missing footprints + propagates LCSC/MPN), `set_netclasses` (incl. DiffPair_90/100, RF_50, `.kicad_dru`), `create_manifest`, `declare`, `assign`, `apply`."""
    act = action.strip().lower()
    if act in ("sync_from_schematic", "sync_sch"):
        return electrical_editor.sync_pcb_from_schematic(
            pcb_path=pcb_path,
            sch_path=sch_path,
            output_path=output_path,
            cli=_get_cli() if not netlist_path else None,
            netlist_file=netlist_path,
            strict=strict,
            dry_run=dry_run,
            place_missing_footprints=place_missing_footprints,
        )
    if act in ("set_netclasses", "netclasses"):
        return electrical_editor.set_netclasses(
            pcb_path=pcb_path,
            preset=preset,
            classes=classes,
            patterns=patterns,
            min_track_width_mm=min_track_width_mm,
            custom_rules=custom_rules,
        )
    if act in ("create_manifest", "create_netlist"):
        return electrical_editor.create_netlist_from_bom(
            output_path=output_path or netlist_path,
            nets=nets or [],
            components=components,
        )
    if act in ("declare", "add"):
        return electrical_editor.add_nets_to_pcb(pcb_path=pcb_path, nets=nets or [], output_path=output_path)
    if act == "assign":
        return electrical_editor.assign_pad_nets(pcb_path=pcb_path, assignments=assignments or [], output_path=output_path, strict=strict)
    if act == "apply":
        return electrical_editor.apply_netlist_to_pcb(pcb_path=pcb_path, netlist_path=netlist_path, output_path=output_path, gnd_zone=gnd_zone)
    return {"status": "error", "error": f"Unsupported pcb_nets action '{action}'. Use: sync_from_schematic, set_netclasses, create_manifest, declare, assign, apply."}


class PcbTracesOptions(TypedDict, total=False):
    """Typed action-specific options for `pcb_traces` (prevents LLM key guessing)."""

    # edit / add / clear / buses
    add_segments: Annotated[list[dict[str, Any]], Field(description="edit: list of {start:[x,y], end:[x,y], width, layer, net}")]
    add_arcs: Annotated[list[dict[str, Any]], Field(description="edit: list of {start:[x,y], mid:[x,y], end:[x,y], width, layer, net}")]
    add_vias: Annotated[list[dict[str, Any]], Field(description="edit: list of {at:[x,y], size, drill, layers, net}")]
    buses: Annotated[list[dict[str, Any]], Field(description="edit: list of {net, layer, width, axis, pins:[{reference, pad}]}")]
    clear_nets: Annotated[list[str], Field(description="edit/clear: net names whose segments & vias to delete")]
    clear_bbox: Annotated[dict[str, float], Field(description="edit/clear: {min_x, min_y, max_x, max_y} region to clear")]
    clear_all: Annotated[bool, Field(description="edit/clear: True to remove all copper tracks and vias")]
    # route_diff_pair
    net_p: Annotated[str, Field(description="route_diff_pair: positive net name (e.g. /USB_DP, /XLR_HOT)")]
    net_n: Annotated[str, Field(description="route_diff_pair: negative net name (e.g. /USB_DN, /XLR_COLD)")]
    waypoints: Annotated[list[list[float]], Field(description="route_diff_pair: centerline [[x,y], ...] waypoints in mm")]
    gap_mm: Annotated[float, Field(description="route_diff_pair: intra-pair edge-to-edge gap in mm (default 0.18)")]
    match_length_mm: Annotated[float, Field(description="route_diff_pair: target length in mm for 45-deg trombone matching")]
    # via_stitch
    stitch_mode: Annotated[str, Field(description="via_stitch: 'grid' | 'perimeter' | 'thermal_pad' (default 'grid')")]
    spacing_mm: Annotated[float, Field(description="via_stitch: via pitch in mm (default 3.0)")]
    target_ref: Annotated[str, Field(description="via_stitch (thermal_pad): footprint reference (e.g. U1)")]
    target_pad: Annotated[str, Field(description="via_stitch (thermal_pad): pad number (e.g. EP or 9)")]
    area_bbox: Annotated[dict[str, float], Field(description="via_stitch: optional {min_x, min_y, max_x, max_y} clip region")]
    # fanout
    stub_length_mm: Annotated[float, Field(description="fanout: escape stub length in mm (default 1.0)")]
    # widen & autoroute shared
    auto_neckdown: Annotated[bool, Field(description="widen/autoroute: narrow trace entry near dense pads (default True)")]
    min_width_mm: Annotated[float, Field(description="widen/autoroute: minimum allowed track width in mm (default 0.2)")]
    neckdown_radius_mm: Annotated[float, Field(description="widen: neckdown radius around pads in mm (default 2.5)")]
    # autoroute
    route_first: Annotated[bool, Field(description="autoroute: route signal nets before post-route 4L fanout (default True on 4+L)")]
    route_layers: Annotated[list[str], Field(description="autoroute: explicit copper layers allow-list (e.g. ['F.Cu', 'B.Cu'])")]
    auto_fanout: Annotated[bool, Field(description="autoroute: auto-fanout SMD power/GND pads on 4+L boards (default True)")]
    grid_step_mm: Annotated[float, Field(description="autoroute (A*): grid step in mm (default 0.5)")]
    allow_vias: Annotated[bool, Field(description="autoroute: allow layer transitions via vias (default True)")]
    freerouting_jar: Annotated[str, Field(description="autoroute: optional explicit path to freerouting.jar")]
    freerouting_timeout_s: Annotated[int, Field(description="autoroute: Freerouting timeout in seconds (default 180)")]
    cleanup_with_astar: Annotated[bool, Field(description="autoroute: run built-in A* on any nets left unrouted by Freerouting")]
    # refill_zones
    force_when_locked: Annotated[bool, Field(description="refill_zones: allow refill even when lock files exist")]


@mcp.tool()
@_track_trajectory("pcb_traces")
def pcb_traces(
    action: str = "edit",
    pcb_path: str = "",
    output_path: str | None = None,
    nets: list[str] | None = None,
    trace_width_mm: float = 0.3,
    clearance_mm: float = 0.25,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    layer: str = "F.Cu",
    net_widths: dict[str, float] | None = None,
    router: str = "auto",
    dry_run: bool = False,
    backend: str = "auto",
    options: PcbTracesOptions | None = None,
) -> dict[str, Any]:
    """Manage copper routing: `edit`, `route_diff_pair`, `via_stitch`, `fanout`, `widen` (accepts `nets` or `net_widths`), `autoroute` (single-threaded `-mt 1` Specctra Freerouting + A*), `refill_zones`.
    Pass action-specific parameters inside `options`:
    - `edit`: `add_segments`, `add_arcs`, `add_vias`, `buses`, `clear_nets`, `clear_bbox`, `clear_all`
    - `route_diff_pair`: `net_p`, `net_n`, `waypoints`, `gap_mm` (0.18), `match_length_mm`
    - `via_stitch`: `stitch_mode` (`grid`|`perimeter`|`thermal_pad`), `spacing_mm` (3.0), `target_ref`, `target_pad`, `area_bbox`
    - `fanout`: `stub_length_mm` (1.0)
    - `widen`: `auto_neckdown` (True), `min_width_mm` (0.2), `neckdown_radius_mm` (2.5)
    - `autoroute`: `route_first` (True on 4+L), `route_layers`, `auto_fanout` (True), `grid_step_mm` (0.5), `allow_vias` (True), `auto_neckdown` (True), `min_width_mm` (0.2), `freerouting_jar`, `freerouting_timeout_s` (180), `cleanup_with_astar` (False)
    - `refill_zones`: `force_when_locked` (False)"""
    opt = dict(options or {})
    act = action.strip().lower()
    if dry_run and act not in ("edit", "add", "clear", "buses", "route_diff_pair", "via_stitch"):
        return {"status": "error", "error": f"dry_run is only supported for pcb_traces edit actions, not '{action}'."}
    if act in ("edit", "add", "clear", "buses"):
        add_segments = opt.get("add_segments")
        add_arcs = opt.get("add_arcs")
        add_vias = opt.get("add_vias")
        buses = opt.get("buses")
        clear_nets = opt.get("clear_nets")
        clear_bbox = opt.get("clear_bbox")
        clear_all = bool(opt.get("clear_all", False))
        if (add_segments or add_vias) and not any([add_arcs, buses, clear_nets, clear_bbox, clear_all]):
            be = resolve_backend(pcb_path=pcb_path, mode=backend)
            if be.mode == "ipc":
                return be.add_traces(pcb_path=pcb_path, segments=add_segments, vias=add_vias, output_path=output_path, dry_run=dry_run)
        return pcb_editor.edit_pcb_traces(
            pcb_path=pcb_path,
            add_segments=add_segments,
            add_arcs=add_arcs,
            add_vias=add_vias,
            clear_nets=clear_nets,
            clear_bbox=clear_bbox,
            output_path=output_path,
            buses=buses,
            clear_all=clear_all or (act == "clear" and not clear_nets and not clear_bbox),
            dry_run=dry_run,
        )
    def _opt_float(key: str, default: float, alias: str | None = None) -> float:
        val = opt.get(key)
        if val is None and alias is not None:
            val = opt.get(alias)
        return float(default if val is None else val)

    def _opt_int(key: str, default: int) -> int:
        val = opt.get(key)
        return int(default if val is None else val)

    if act in ("route_diff_pair", "diff_pair"):
        net_p = str(opt.get("net_p", ""))
        net_n = str(opt.get("net_n", ""))
        waypoints = opt.get("waypoints")
        if not net_p or not net_n or not waypoints:
            return {"status": "error", "error": "route_diff_pair requires options={'net_p', 'net_n', 'waypoints'}."}
        return pcb_editor.route_differential_pair(
            pcb_path=pcb_path,
            net_p=net_p,
            net_n=net_n,
            waypoints=waypoints,
            width_mm=trace_width_mm,
            gap_mm=_opt_float("gap_mm", 0.18),
            layer=layer,
            match_length_mm=opt.get("match_length_mm"),
            clearance_mm=clearance_mm,
            output_path=output_path,
            dry_run=dry_run,
        )
    if act in ("via_stitch", "stitch"):
        target_net = (nets[0] if nets else str(opt.get("net", "GND")))
        return pcb_editor.add_via_stitching(
            pcb_path=pcb_path,
            net=target_net,
            mode=str(opt.get("stitch_mode") or opt.get("mode") or "grid"),
            spacing_mm=_opt_float("spacing_mm", 3.0),
            clearance_mm=clearance_mm,
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            target_ref=str(opt.get("target_ref") or ""),
            target_pad=str(opt.get("target_pad") or ""),
            area_bbox=opt.get("area_bbox"),
            output_path=output_path,
            dry_run=dry_run,
        )
    if act in ("fanout", "fanout_vias"):
        return pcb_editor.fanout_power_vias(
            pcb_path=pcb_path,
            nets=nets,
            stub_length_mm=_opt_float("stub_length_mm", 1.0),
            trace_width_mm=trace_width_mm,
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            clearance_mm=clearance_mm,
            output_path=output_path,
        )
    if act in ("widen", "widen_nets", "update_widths"):
        eff_widths: dict[str, float] = dict(net_widths or {})
        if nets and not eff_widths:
            # Resolve target widths from .kicad_pro netclasses + IPC-2221 audit recommendations
            pro_w = electrical_editor.resolve_net_widths_from_pro(pcb_path, list(nets))
            ipc_map: dict[str, float] = {}
            try:
                tr = pcb_inspector.analyze_pcb_traces(pcb_path=pcb_path)
                for row in tr.get("power_net_analysis") or []:
                    rnet = str(row.get("net") or "")
                    if rnet:
                        rw = float(row.get("ipc_min_width_mm") or 0.5)
                        if row.get("voltage_drop_exceeded"):
                            rw = max(rw, round(rw * 1.4, 3))
                        ipc_map[rnet] = round(rw, 3)
            except Exception:
                pass
            for n in nets:
                eff_widths[n] = round(max(float(pro_w.get(n, 0.0)), float(ipc_map.get(n, 0.0)), float(trace_width_mm)), 3)
        return pcb_editor.update_trace_widths(
            pcb_path=pcb_path,
            net_widths=eff_widths or None,
            min_width_mm=_opt_float("min_width_mm", 0.2, alias="min_track_width_mm"),
            adaptive_neckdown=bool(True if opt.get("auto_neckdown") is None else opt.get("auto_neckdown")),
            neckdown_radius_mm=_opt_float("neckdown_radius_mm", 2.5),
            clearance_mm=clearance_mm,
            output_path=output_path,
        )
    if act == "autoroute":
        return pcb_editor.autoroute_pcb_nets(
            pcb_path=pcb_path,
            nets=nets,
            grid_step_mm=_opt_float("grid_step_mm", 0.5),
            trace_width_mm=trace_width_mm,
            clearance_mm=clearance_mm,
            allow_vias=bool(True if opt.get("allow_vias") is None else opt.get("allow_vias")),
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            output_path=output_path,
            net_widths=net_widths,
            auto_neckdown=bool(True if opt.get("auto_neckdown") is None else opt.get("auto_neckdown")),
            router=router,
            freerouting_jar=opt.get("freerouting_jar"),
            freerouting_timeout_s=_opt_int("freerouting_timeout_s", 180),
            min_track_width_mm=_opt_float("min_width_mm", 0.2, alias="min_track_width_mm"),
            cleanup_with_astar=bool(opt.get("cleanup_with_astar", False)),
            auto_fanout=bool(True if opt.get("auto_fanout") is None else opt.get("auto_fanout")),
            route_first=opt.get("route_first"),
            route_layers=opt.get("route_layers"),
        )
    if act in ("refill_zones", "refill"):
        be = resolve_backend(pcb_path=pcb_path, mode=backend)
        if be.mode == "ipc":
            return be.refill_zones(
                pcb_path=pcb_path,
                output_path=output_path,
                force_when_locked=bool(opt.get("force_when_locked", False)),
            )
        return _get_cli().refill_pcb_zones(
            pcb_path=pcb_path,
            output_path=output_path,
            force_when_locked=bool(opt.get("force_when_locked", False)),
        )
    return {
        "status": "error",
        "error": f"Unsupported pcb_traces action '{action}'. Use: edit, route_diff_pair, via_stitch, fanout, widen, autoroute, refill_zones.",
    }


@mcp.tool()
def calc_engineering(
    calc_type: str = "impedance",
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministic EE/PCB calculator: `impedance` (50/90/100 Ohm on fab stackups), `trace_current` (IPC-2221 & ΔU), `thermal_vias` (QFN/LDO R_th), `creepage` (IPC-2221/IEC 62368 HV), `decoupling`."""
    kind = calc_type.strip().lower()
    kw = dict(params or {})
    if kind == "impedance":
        return engineering_calc.calc_impedance(**kw)
    if kind in ("trace_current", "current", "ipc2221"):
        return engineering_calc.calc_trace_current(**kw)
    if kind in ("thermal_vias", "thermal"):
        return engineering_calc.calc_thermal_vias(**kw)
    if kind in ("creepage", "clearance", "hv"):
        return engineering_calc.calc_creepage_clearance(**kw)
    if kind == "decoupling":
        return engineering_calc.calc_decoupling(**kw)
    return {
        "status": "error",
        "error": f"Unsupported calc_type '{calc_type}'. Use: impedance, trace_current, thermal_vias, creepage, decoupling.",
    }


@mcp.tool()
def pcb_audit(
    pcb_path: str,
    check: str = "all",
    compact: bool = True,
    net_filter: str | None = None,
    tolerance_mm: float = 0.05,
    net_currents_a: dict[str, float] | None = None,
    copper_oz: float = 1.0,
    max_temp_rise_c: float = 10.0,
    max_voltage_drop_v: float = 0.1,
    neckdown_max_length_mm: float = 3.0,
    min_clearance_mm: float = 0.5,
    connector_clearance_mm: float = 2.0,
    standoff_keepout_dia_mm: float = 6.5,
    standoff_height_mm: float = 10.0,
    mezzanine_modules: list[dict[str, Any]] | None = None,
    max_diff_skew_mm: float = 0.5,
    ref: str = "",
    center_mm: list[float] | None = None,
    window_mm: float = 20.0,
) -> dict[str, Any]:
    """Unified RuleEngine PCB audit: `all` (compact=True default), `ratsnest`, `unrouted`, `traces`, `mechanical`, `keepouts`, `return_path`, `diff_pairs`, `spatial` (2D vector spatial digest around `ref` or `center_mm`)."""
    kind = check.strip().lower()
    if kind in ("spatial", "spatial_digest"):
        import spatial_index

        return spatial_index.build_spatial_digest(
            pcb_path=pcb_path,
            ref=ref,
            center_mm=center_mm,
            window_mm=window_mm,
        )
    if kind == "ratsnest":
        return pcb_inspector.analyze_ratsnest(pcb_path=pcb_path)
    if kind == "unrouted":
        return pcb_inspector.find_unrouted_pads(pcb_path=pcb_path, net_filter=net_filter, tolerance_mm=tolerance_mm)
    if kind == "traces":
        return pcb_inspector.analyze_pcb_traces(
            pcb_path=pcb_path,
            net_currents_a=net_currents_a,
            copper_oz=copper_oz,
            max_temp_rise_c=max_temp_rise_c,
            max_voltage_drop_v=max_voltage_drop_v,
            neckdown_max_length_mm=neckdown_max_length_mm,
        )
    if kind == "mechanical":
        return pcb_inspector.check_mechanical_fit(
            pcb_path=pcb_path,
            min_clearance_mm=min_clearance_mm,
            connector_clearance_mm=connector_clearance_mm,
            standoff_keepout_dia_mm=standoff_keepout_dia_mm,
            standoff_height_mm=standoff_height_mm,
            mezzanine_modules=mezzanine_modules,
        )
    if kind in ("keepouts", "return_path", "diff_pairs"):
        _, tree = pcb_inspector._parse_pcb_file(pcb_path)
        net_map = pcb_inspector._extract_net_map(tree)
        segs = pcb_inspector._extract_segments(tree, net_map)
        if kind == "keepouts":
            return {"status": "ok", **audit_keepout_violations(tree, segs, pcb_inspector._extract_vias(tree, net_map))}
        if kind == "return_path":
            return {"status": "ok", **audit_return_paths(tree, segs, pcb_inspector._extract_zones(tree, net_map))}
        return {"status": "ok", **audit_diff_pairs(segs, max_skew_mm=max_diff_skew_mm)}
    if kind == "all":
        return RuleEngine.evaluate(
            pcb_path=pcb_path,
            net_filter=net_filter,
            tolerance_mm=tolerance_mm,
            net_currents_a=net_currents_a,
            copper_oz=copper_oz,
            max_temp_rise_c=max_temp_rise_c,
            max_voltage_drop_v=max_voltage_drop_v,
            neckdown_max_length_mm=neckdown_max_length_mm,
            min_clearance_mm=min_clearance_mm,
            connector_clearance_mm=connector_clearance_mm,
            standoff_keepout_dia_mm=standoff_keepout_dia_mm,
            standoff_height_mm=standoff_height_mm,
            mezzanine_modules=mezzanine_modules,
            max_diff_skew_mm=max_diff_skew_mm,
            compact=compact,
        )
    return {
        "status": "error",
        "error": f"Unsupported pcb_audit check '{check}'. Use: all, ratsnest, unrouted, traces, mechanical, keepouts, return_path, diff_pairs, spatial.",
    }


@mcp.tool()
@_track_trajectory("run_electrical_pipeline")
def run_electrical_pipeline(
    pcb_path: str,
    netlist_path: str | None = None,
    output_path: str | None = None,
    gnd_zone: dict[str, Any] | None = None,
    route: bool = True,
    nets: list[str] | None = None,
    grid_step_mm: float = 0.5,
    trace_width_mm: float = 0.3,
    clearance_mm: float = 0.25,
    refill_zones: bool = False,
    run_drc: bool = False,
    drc_output_path: str | None = None,
    create_if_missing: bool = True,
    width_mm: float = 100.0,
    height_mm: float = 80.0,
    sch_path: str | None = None,
    auto_place: bool = False,
) -> dict[str, Any]:
    """Run the deterministic electrical PCB pipeline (init, schematic sync, optional auto_place, netlist, routing, refill, inspection, DRC) in one call."""
    return pipeline.run_electrical_pipeline(
        pcb_path=pcb_path,
        netlist_path=netlist_path,
        output_path=output_path,
        gnd_zone=gnd_zone,
        route=route,
        nets=nets,
        grid_step_mm=grid_step_mm,
        trace_width_mm=trace_width_mm,
        clearance_mm=clearance_mm,
        refill_zones=refill_zones,
        run_drc=run_drc,
        drc_output_path=drc_output_path,
        create_if_missing=create_if_missing,
        width_mm=width_mm,
        height_mm=height_mm,
        sch_path=sch_path,
        auto_place=auto_place,
    )


@mcp.tool()
def run_validations(
    target_path: str = "",
    validation_type: str = "drc",
    output_path: str | None = None,
    schematic_parity: bool = True,
    refill_zones: bool = True,
    save_board: bool = False,
    compact: bool = True,
    errors_only: bool = False,
    pcb_path: str = "",
) -> dict[str, Any]:
    """Run KiCad 10 validations & environment checks: `drc`, `erc`, `footprint`, `symbol`, `locks`, `version`, `backend_status` (Headless vs Live IPC)."""
    kind = validation_type.strip().lower()
    resolved_target = target_path.strip() or pcb_path.strip()
    if kind in ("backend_status", "backend", "ipc"):
        return {"status": "ok", **get_backend_status(resolved_target).model_dump()}
    cli = _get_cli()
    if kind == "version":
        return {"status": "ok", "kicad_version": cli.get_version()}
    if not resolved_target:
        return {"status": "error", "error": f"target_path (or pcb_path) is required for validation_type='{validation_type}'."}
    if kind == "drc":
        return cli.run_drc(
            pcb_path=resolved_target,
            output_path=output_path,
            schematic_parity=schematic_parity,
            refill_zones=refill_zones,
            save_board=save_board,
            compact=compact,
            errors_only=errors_only,
        )
    if kind == "erc":
        return cli.run_erc(sch_path=resolved_target, output_path=output_path, compact=compact, errors_only=errors_only)
    if kind == "footprint":
        return cli.validate_footprint(fp_path=resolved_target, output_dir=output_path)
    if kind == "symbol":
        return cli.validate_symbol(sym_path=resolved_target, output_dir=output_path)
    if kind in ("locks", "lock"):
        return pcb_inspector.check_kicad_lock_files(target_path=resolved_target)
    return {
        "status": "error",
        "error": f"Unsupported validation_type '{validation_type}'. Use: drc, erc, footprint, symbol, locks, version, backend_status.",
    }


@mcp.tool()
def export_project(
    target_path: str,
    output_path: str = "",
    export_type: str = "pcb_svg",
    layers: list[str] | None = None,
    width: int = 1600,
    height: int = 900,
    side: str = "top",
    quality: str = "basic",
    refill_zones: bool = True,
    ref: str = "",
    center_mm: list[float] | None = None,
    size_mm: float = 20.0,
    crop_format: str = "svg",
    grid_mm: float = 2.0,
    drc_markers: list[dict[str, Any]] | None = None,
    jobset_file: str = "",
) -> dict[str, Any]:
    """Export KiCad 10 fabrication, CAD, and Vision-in-the-Loop outputs: `gerbers`, `drill`, `pos`, `bom`, `jlcpcb_bom_cpl`, `ipc2581`, `odb`, `step`, `glb`, `dxf`, `pcb_svg`, `sch_svg`, `sch_pdf`, `3d`, `crop_region` (mm grid + DRC markers), `jobset`, `stats`."""
    kind = export_type.strip().lower()
    if kind not in ("stats", "jobset") and not str(output_path or "").strip():
        return {"status": "error", "error": f"output_path is required for export_type='{export_type}'."}
    if kind in ("jlcpcb_bom_cpl", "bom_cpl", "jlcpcb"):
        return manufacturing_export.export_jlcpcb_bom_cpl(pcb_path=target_path, output_dir=output_path)

    cli = _get_cli()
    if kind == "gerbers":
        return cli.export_gerbers(pcb_path=target_path, output_dir=output_path, layers=layers, refill_zones=refill_zones)
    if kind == "drill":
        return cli.export_drill(pcb_path=target_path, output_dir=output_path)
    if kind == "pos":
        return cli.export_pcb_pos(pcb_path=target_path, output_path=output_path, side=side if side in ("front", "back", "both") else "both")
    if kind == "bom":
        return cli.export_sch_bom(sch_path=target_path, output_path=output_path)
    if kind == "ipc2581":
        return cli.export_pcb_ipc2581(pcb_path=target_path, output_path=output_path, refill_zones=refill_zones)
    if kind == "odb":
        return cli.export_pcb_odb(pcb_path=target_path, output_path=output_path, refill_zones=refill_zones)
    if kind == "step":
        return cli.export_step(pcb_path=target_path, output_path=output_path, refill_zones=refill_zones)
    if kind == "glb":
        return cli.export_pcb_glb(pcb_path=target_path, output_path=output_path, refill_zones=refill_zones)
    if kind == "dxf":
        return cli.export_pcb_dxf(pcb_path=target_path, output_path=output_path, layers=layers, refill_zones=refill_zones)
    if kind in ("sch_pdf", "pdf"):
        return cli.export_sch_pdf(sch_path=target_path, output_path=output_path)
    if kind == "sch_svg":
        return cli.export_sch_svg(sch_path=target_path, output_dir=output_path)
    if kind in ("pcb_svg", "svg"):
        return cli.export_pcb_svg(pcb_path=target_path, output_path=output_path, layers=layers, refill_zones=refill_zones)
    if kind in ("3d", "render_3d", "png"):
        return cli.export_pcb_render(
            pcb_path=target_path,
            output_path=output_path,
            width=width,
            height=height,
            side=side,
            quality=quality,
            refill_zones=refill_zones,
        )
    if kind in ("crop_region", "crop"):
        return visual_crop.export_cropped_region(
            pcb_path=target_path,
            output_path=output_path,
            ref=ref,
            center_mm=center_mm,
            size_mm=size_mm,
            layers=layers,
            fmt=crop_format,
            side=side,
            grid_mm=grid_mm,
            drc_markers=drc_markers,
            cli=cli,
        )
    if kind == "jobset":
        if not jobset_file:
            return {"status": "error", "error": "export_type='jobset' requires 'jobset_file'."}
        return cli.run_jobset(project_path=target_path, jobset_file=jobset_file, output_name=output_path)
    if kind == "stats":
        return cli.export_pcb_stats(pcb_path=target_path, output_path=output_path)
    return {
        "status": "error",
        "error": f"Unsupported export_type '{export_type}'. Use: gerbers, drill, pos, bom, jlcpcb_bom_cpl, ipc2581, odb, step, glb, dxf, pcb_svg, sch_svg, sch_pdf, 3d, crop_region, jobset, stats.",
    }


def main() -> None:
    """Run the FastMCP stdio server entrypoint."""
    mcp.run()


if __name__ == "__main__":
    main()
