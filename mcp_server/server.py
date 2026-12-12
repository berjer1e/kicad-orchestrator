"""FastMCP server exposing 10 unified CRUD/workflow tools for KiCad 10 hardware design."""

import importlib
import json
import sys
from pathlib import Path
from typing import Any, Callable

from mcp.server.fastmcp import FastMCP

_PACKAGE_DIR = Path(__file__).resolve().parent
if str(_PACKAGE_DIR) not in sys.path:
    sys.path.insert(0, str(_PACKAGE_DIR))

from cli_wrapper import KiCadCLI
import electrical_editor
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


def _call_generator(func_name: str, *args: Any, **kwargs: Any) -> Any:
    """Import `generators.<func_name>` on demand and invoke it with clear error reporting."""
    try:
        generators_mod = importlib.import_module("generators")
    except ModuleNotFoundError as exc:
        return {
            "status": "error",
            "error": f"The 'generators' package is not available yet: {exc}",
        }
    except Exception as exc:
        return {
            "status": "error",
            "error": f"Failed to import 'generators': {exc}",
        }

    func: Callable[..., Any] | None = getattr(generators_mod, func_name, None)
    if func is None or not callable(func):
        return {
            "status": "error",
            "error": f"Generator function 'generators.{func_name}' is not implemented yet.",
        }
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
        assert isinstance(params, dict) and params is not None, (
            f"Tool '{tool.name}' generated null or invalid parameters schema: {params!r}"
        )
        assert params.get("type") == "object", (
            f"Tool '{tool.name}' parameters schema must have type='object', got {params.get('type')!r}"
        )
        payload = {
            "name": tool.name,
            "description": tool.description,
            "parameters": params,
        }
        schema_file = target_dir / f"{tool.name}.json"
        schema_file.write_text(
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
    overwrite: bool = False,
    source: str = "",
    decision_action: str = "check",
    decisions: dict[str, Any] | None = None,
    bom_or_pcb_path: str | None = None,
) -> Any:
    """Manage KiCad project lifecycle: `create` (`layers=2|4`), `parse_bom` spec, or `decisions` (`check`/`load`/`save`)."""
    act = action.strip().lower()
    if act == "create":
        return project_generator.create_kicad_project(
            project_dir=project_dir,
            project_name=project_name,
            width_mm=width_mm,
            height_mm=height_mm,
            board_thickness_mm=board_thickness_mm,
            layers=layers,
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
    return {
        "status": "error",
        "error": f"Unsupported project action '{action}'. Use: create, parse_bom, decisions.",
    }


@mcp.tool()
def module(
    action: str = "list",
    module_name: str = "",
    output_dir: str = "",
    kind: str = "both",
    overrides: dict[str, Any] | None = None,
    query: str = "",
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
    """Manage KiCad libraries, parts & datasheets: `lookup_part`, `search`, `install`, `verify`, `generate_custom`, `list`, `generate`."""
    act = action.strip().lower()
    cli = None
    if use_cli:
        try:
            cli = _get_cli()
        except Exception:
            cli = None

    if act in ("lookup_part", "lookup", "datasheet"):
        return part_lookup.lookup_part(
            query=query or module_name,
            project_dir=project_dir,
            extra_dirs=extra_dirs,
            online=online,
            limit=min(limit, 20),
            datasheet_path=datasheet_path,
        )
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
            return {
                "status": "ok" if ok else "error",
                "module_name": module_name,
                "footprint": fp_res,
                "symbol": sym_res,
            }
        return {
            "status": "error",
            "error": f"Unsupported kind '{kind}'. Use one of: footprint, symbol, both.",
        }
    return {
        "status": "error",
        "error": f"Unsupported module action '{action}'. Use: search, install, verify, generate_custom, list, generate.",
    }


@mcp.tool()
def schematic(
    action: str = "create",
    output_path: str = "",
    project_name: str = "",
    components: list[dict[str, Any]] | None = None,
    nets: list[dict[str, Any]] | None = None,
    title: str = "",
    remove_references: list[str] | None = None,
    netlist_text: str = "",
    analysis: str = "op",
    sources: list[str] | None = None,
    expected_voltages: dict[str, dict[str, float]] | None = None,
    probe_node: str = "",
) -> dict[str, Any]:
    """CRUD & SPICE simulation for KiCad 10 `.kicad_sch`: `create`, `append`, `remove`, or `simulate` (headless ngspice `.op`/`.ac`/`.tran`)."""
    act = action.strip().lower()
    if act in ("simulate", "spice", "sim"):
        cli = None
        try:
            cli = _get_cli()
        except Exception:
            cli = None
        return spice_simulator.run_spice_simulation(
            netlist_text=netlist_text,
            target_path=output_path,
            analysis=analysis,
            sources=sources,
            expected_voltages=expected_voltages,
            probe_node=probe_node,
            cli=cli,
        )
    if act == "create":
        return schematic_generator.create_schematic(
            output_path=output_path,
            project_name=project_name,
            components=components or [],
            nets=nets or [],
            title=title,
            append=False,
        )
    if act in ("append", "add", "update"):
        return schematic_generator.create_schematic(
            output_path=output_path,
            project_name=project_name,
            components=components or [],
            nets=nets or [],
            title=title,
            append=True,
            remove_references=remove_references,
        )
    if act == "remove":
        return schematic_generator.create_schematic(
            output_path=output_path,
            project_name=project_name,
            components=components or [],
            nets=nets or [],
            title=title,
            append=True,
            remove_references=remove_references,
        )
    return {"status": "error", "error": f"Unsupported schematic action '{action}'. Use: create, append, remove."}


@mcp.tool()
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
    pinned_refs: list[str] | None = None,
    target_refs: list[str] | None = None,
    edge_margin_mm: float = 0.2,
    min_clearance_mm: float = 0.5,
    respect_protected_tht: bool = True,
    drill_mm: float = 2.2,
    keepout_dia_mm: float = 4.8,
    positions: list[dict[str, float]] | None = None,
) -> dict[str, Any]:
    """CRUD & safe 2.5D placement solver for `.kicad_pcb` (`read`, `footprint_info`, `add`, `update`, `remove`, `snap_edges`, `resolve_collisions`, `optimize_orientations`, `auto_place`, `add_standoffs`)."""
    act = action.strip().lower()
    if act in ("footprint_info", "inspect_footprints", "footprints_info"):
        return pcb_inspector.inspect_footprint_files(fp_paths=fp_paths or [])
    if act in ("read", "inspect", "get"):
        return pcb_inspector.inspect_pcb_layout(pcb_path=pcb_path, compact=compact)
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
    if act == "add":
        return pcb_editor.add_footprints_to_pcb(
            pcb_path=pcb_path,
            footprints=footprints or [],
            output_path=output_path,
            dry_run=dry_run,
        )
    if act in ("update", "edit", "remove", "clean"):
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
        "error": f"Unsupported pcb_layout action '{action}'. Use: read, footprint_info, add, update, remove, snap_edges, resolve_collisions, optimize_orientations, auto_place.",
    }


@mcp.tool()
def pcb_nets(
    action: str = "apply",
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
    dry_run: bool = False,
) -> dict[str, Any]:
    """Manage PCB nets & netclasses: `create_manifest`, `declare`, `assign`, `apply`, `sync_from_schematic`, or `set_netclasses` (`standard_2layer`|`dense_smd`|`high_current`|`jlcpcb_2layer`|`jlcpcb_4layer`|`pcbway_2layer`|`pcbway_4layer`)."""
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
        return electrical_editor.add_nets_to_pcb(
            pcb_path=pcb_path,
            nets=nets or [],
            output_path=output_path,
        )
    if act == "assign":
        return electrical_editor.assign_pad_nets(
            pcb_path=pcb_path,
            assignments=assignments or [],
            output_path=output_path,
            strict=strict,
        )
    if act == "apply":
        return electrical_editor.apply_netlist_to_pcb(
            pcb_path=pcb_path,
            netlist_path=netlist_path,
            output_path=output_path,
            gnd_zone=gnd_zone,
        )
    return {"status": "error", "error": f"Unsupported pcb_nets action '{action}'. Use: create_manifest, declare, assign, apply, set_netclasses."}


@mcp.tool()
def pcb_traces(
    action: str = "edit",
    pcb_path: str = "",
    output_path: str | None = None,
    add_segments: list[dict[str, Any]] | None = None,
    add_vias: list[dict[str, Any]] | None = None,
    buses: list[dict[str, Any]] | None = None,
    clear_nets: list[str | int] | None = None,
    clear_bbox: dict[str, Any] | None = None,
    clear_all: bool = False,
    nets: list[str] | None = None,
    grid_step_mm: float = 0.5,
    trace_width_mm: float = 0.3,
    clearance_mm: float = 0.25,
    allow_vias: bool = True,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    stub_length_mm: float = 1.0,
    net_widths: dict[str, float] | None = None,
    auto_neckdown: bool = True,
    min_width_mm: float = 0.2,
    neckdown_radius_mm: float = 2.5,
    router: str = "auto",
    freerouting_jar: str | None = None,
    freerouting_timeout_s: int = 120,
    cleanup_with_astar: bool = False,
    auto_fanout: bool = True,
    force_when_locked: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Manage copper routing: `edit` (segments/vias/buses/clear with `dry_run` diff & atomic backup), `fanout` (4-layer SMD plane escape stubs+vias), `widen` (clearance-safe trunk widening), `autoroute` (pure-Python Specctra Freerouting + A* fallback), or `refill_zones`."""
    act = action.strip().lower()
    if dry_run and act not in ("edit", "add", "clear", "buses"):
        return {
            "status": "error",
            "error": f"dry_run is only supported for pcb_traces edit actions, not '{action}'.",
        }
    if act in ("edit", "add", "clear", "buses"):
        return pcb_editor.edit_pcb_traces(
            pcb_path=pcb_path,
            add_segments=add_segments,
            add_vias=add_vias,
            clear_nets=clear_nets,
            clear_bbox=clear_bbox,
            output_path=output_path,
            buses=buses,
            clear_all=clear_all or (act == "clear" and not clear_nets and not clear_bbox),
            dry_run=dry_run,
        )
    if act in ("fanout", "fanout_vias"):
        return pcb_editor.fanout_power_vias(
            pcb_path=pcb_path,
            nets=nets,
            stub_length_mm=stub_length_mm,
            trace_width_mm=trace_width_mm,
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            clearance_mm=clearance_mm,
            output_path=output_path,
        )
    if act in ("widen", "widen_nets", "update_widths"):
        return pcb_editor.update_trace_widths(
            pcb_path=pcb_path,
            net_widths=net_widths,
            min_width_mm=min_width_mm,
            adaptive_neckdown=auto_neckdown,
            neckdown_radius_mm=neckdown_radius_mm,
            clearance_mm=clearance_mm,
            output_path=output_path,
        )
    if act == "autoroute":
        return pcb_editor.autoroute_pcb_nets(
            pcb_path=pcb_path,
            nets=nets,
            grid_step_mm=grid_step_mm,
            trace_width_mm=trace_width_mm,
            clearance_mm=clearance_mm,
            allow_vias=allow_vias,
            via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm,
            output_path=output_path,
            net_widths=net_widths,
            auto_neckdown=auto_neckdown,
            router=router,
            freerouting_jar=freerouting_jar,
            freerouting_timeout_s=freerouting_timeout_s,
            min_track_width_mm=min_width_mm,
            cleanup_with_astar=cleanup_with_astar,
            auto_fanout=auto_fanout,
        )
    if act in ("refill_zones", "refill"):
        return _get_cli().refill_pcb_zones(
            pcb_path=pcb_path,
            output_path=output_path,
            force_when_locked=force_when_locked,
        )
    return {"status": "error", "error": f"Unsupported pcb_traces action '{action}'. Use: edit, fanout, widen, autoroute, refill_zones."}


@mcp.tool()
def pcb_audit(
    pcb_path: str,
    check: str = "all",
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
) -> dict[str, Any]:
    """Run PCB inspections: `ratsnest` (pre-routing HPWL & crossings), `unrouted` pads, IPC-2221 `traces`, `mechanical` fit (+ edge interface orientation), or `all`."""
    kind = check.strip().lower()
    if kind == "ratsnest":
        return pcb_inspector.analyze_ratsnest(pcb_path=pcb_path)
    if kind == "unrouted":
        return pcb_inspector.find_unrouted_pads(
            pcb_path=pcb_path,
            net_filter=net_filter,
            tolerance_mm=tolerance_mm,
        )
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
    if kind == "all":
        ratsnest = pcb_inspector.analyze_ratsnest(pcb_path=pcb_path)
        unrouted = pcb_inspector.find_unrouted_pads(
            pcb_path=pcb_path,
            net_filter=net_filter,
            tolerance_mm=tolerance_mm,
        )
        traces = pcb_inspector.analyze_pcb_traces(
            pcb_path=pcb_path,
            net_currents_a=net_currents_a,
            copper_oz=copper_oz,
            max_temp_rise_c=max_temp_rise_c,
            max_voltage_drop_v=max_voltage_drop_v,
            neckdown_max_length_mm=neckdown_max_length_mm,
        )
        mech = pcb_inspector.check_mechanical_fit(
            pcb_path=pcb_path,
            min_clearance_mm=min_clearance_mm,
            connector_clearance_mm=connector_clearance_mm,
            standoff_keepout_dia_mm=standoff_keepout_dia_mm,
            standoff_height_mm=standoff_height_mm,
            mezzanine_modules=mezzanine_modules,
        )
        next_actions: list[dict[str, Any]] = []
        if unrouted.get("completely_unrouted_count", 0) > 0:
            next_actions.append({
                "tool": "pcb_traces",
                "action": "autoroute",
                "router": "auto",
                "auto_fanout": True,
                "reason": f"{unrouted['completely_unrouted_count']} completely unrouted pad(s).",
            })
        if unrouted.get("zone_only_count", 0) > 0:
            next_actions.append({
                "tool": "pcb_traces",
                "action": "refill_zones",
                "reason": f"{unrouted['zone_only_count']} zone-only pad(s) need copper pour refill.",
            })
        vdrop_nets = sorted({
            str(r.get("net"))
            for r in (traces.get("power_net_analysis") or [])
            if r.get("net") and not r.get("voltage_drop_passed", True)
        })
        under_nets = sorted({
            str(r.get("net"))
            for r in (traces.get("power_net_analysis") or [])
            if r.get("net") and not r.get("width_passed", True)
        })
        widen_nets = sorted(set(vdrop_nets) | set(under_nets))
        if widen_nets:
            next_actions.append({
                "tool": "pcb_traces",
                "action": "widen",
                "nets": widen_nets,
                "reason": f"Trace width or voltage-drop violation on net(s): {', '.join(widen_nets)}.",
            })
        if mech.get("courtyard_collisions"):
            next_actions.append({
                "tool": "pcb_layout",
                "action": "resolve_collisions",
                "reason": f"{len(mech['courtyard_collisions'])} courtyard collision(s).",
            })
        edge_failed = [e.get("reference") for e in (mech.get("edge_interface_orientation_audit") or []) if not e.get("passed", True)]
        if edge_failed:
            next_actions.append({
                "tool": "pcb_layout",
                "action": "snap_edges",
                "target_refs": edge_failed,
                "reason": f"Edge interface orientation failed for: {', '.join(str(r) for r in edge_failed)}.",
            })
        mez_25d = (mech.get("mezzanine_and_standoff_audit") or {}).get("mezzanine_25d") or {}
        cantilever = [
            m.get("module")
            for m in (mez_25d.get("standoff_support") or [])
            if m.get("needs_standoff")
        ]
        if cantilever:
            next_actions.append({
                "tool": "pcb_layout",
                "action": "add_standoffs",
                "target_refs": cantilever,
                "reason": f"Add M2.5/M3 mounting holes/standoffs under cantilevered module(s): {', '.join(str(r) for r in cantilever)}.",
            })
        return {
            "status": "ok",
            "passed": bool(unrouted.get("passed") and traces.get("passed") and mech.get("passed")),
            "next_actions": next_actions,
            "ratsnest": ratsnest,
            "unrouted_pads": unrouted,
            "traces": traces,
            "mechanical_fit": mech,
        }
    return {"status": "error", "error": f"Unsupported pcb_audit check '{check}'. Use: all, ratsnest, unrouted, traces, mechanical."}


@mcp.tool()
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
) -> dict[str, Any]:
    """Run the deterministic electrical PCB pipeline (init, netlist, routing, inspection, DRC) in one call."""
    return pipeline.run_electrical_pipeline(
        pcb_path,
        netlist_path,
        output_path,
        gnd_zone,
        route,
        nets,
        grid_step_mm,
        trace_width_mm,
        clearance_mm,
        refill_zones,
        run_drc,
        drc_output_path,
        create_if_missing,
        width_mm,
        height_mm,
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
    netlist_text: str = "",
    analysis: str = "op",
    sources: list[str] | None = None,
    expected_voltages: dict[str, dict[str, float]] | None = None,
    probe_node: str = "",
) -> dict[str, Any]:
    """Run KiCad DRC, ERC, headless SPICE (`spice`), footprint/symbol SVG validation, lock check, or CLI version lookup."""
    kind = validation_type.strip().lower()
    resolved_target = target_path.strip() or pcb_path.strip()
    if kind in ("spice", "sim", "simulate"):
        cli_opt = None
        try:
            cli_opt = _get_cli()
        except Exception:
            cli_opt = None
        return spice_simulator.run_spice_simulation(
            netlist_text=netlist_text,
            target_path=resolved_target,
            analysis=analysis,
            sources=sources,
            expected_voltages=expected_voltages,
            probe_node=probe_node,
            cli=cli_opt,
        )
    cli = _get_cli()
    if kind == "version":
        return {"status": "ok", "kicad_version": cli.get_version()}
    if not resolved_target:
        return {
            "status": "error",
            "error": f"target_path (or pcb_path) is required for validation_type='{validation_type}'.",
        }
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
        return cli.run_erc(
            sch_path=resolved_target,
            output_path=output_path,
            compact=compact,
            errors_only=errors_only,
        )
    if kind == "footprint":
        return cli.validate_footprint(fp_path=resolved_target, output_dir=output_path)
    if kind == "symbol":
        return cli.validate_symbol(sym_path=resolved_target, output_dir=output_path)
    if kind in ("locks", "lock"):
        return pcb_inspector.check_kicad_lock_files(target_path=resolved_target)
    return {
        "status": "error",
        "error": f"Unsupported validation_type '{validation_type}'. Use one of: drc, erc, footprint, symbol, locks, version.",
    }


@mcp.tool()
def export_project(
    target_path: str,
    output_path: str,
    export_type: str = "pcb_svg",
    layers: list[str] | None = None,
    width: int = 1600,
    height: int = 900,
    side: str = "top",
    quality: str = "basic",
    refill_zones: bool = True,
) -> dict[str, Any]:
    """Export KiCad project outputs (gerbers, drill, step, sch_pdf, pcb_svg, or 3d render) to output_path."""
    cli = _get_cli()
    kind = export_type.strip().lower()
    if kind == "gerbers":
        return cli.export_gerbers(
            pcb_path=target_path,
            output_dir=output_path,
            layers=layers,
            refill_zones=refill_zones,
        )
    if kind == "drill":
        return cli.export_drill(pcb_path=target_path, output_dir=output_path)
    if kind == "step":
        return cli.export_step(
            pcb_path=target_path,
            output_path=output_path,
            refill_zones=refill_zones,
        )
    if kind in ("sch_pdf", "pdf"):
        return cli.export_sch_pdf(sch_path=target_path, output_path=output_path)
    if kind in ("pcb_svg", "svg"):
        return cli.export_pcb_svg(
            pcb_path=target_path,
            output_path=output_path,
            layers=layers,
            refill_zones=refill_zones,
        )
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
    if kind in ("jlcpcb_bom_cpl", "bom_cpl", "jlcpcb"):
        return manufacturing_export.export_jlcpcb_bom_cpl(
            pcb_path=target_path,
            output_dir=output_path,
        )
    return {
        "status": "error",
        "error": f"Unsupported export_type '{export_type}'. Use one of: gerbers, drill, step, sch_pdf, pcb_svg, 3d, jlcpcb_bom_cpl.",
    }


def main() -> None:
    """Run the FastMCP stdio server entrypoint."""
    mcp.run()


if __name__ == "__main__":
    main()
