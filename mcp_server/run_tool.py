"""Direct CLI runner for KiCad MCP tools, schema sync, and disk-cached state summaries."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

_MCP_ROOT = Path(__file__).resolve().parent
if str(_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(_MCP_ROOT))

from doctor import diagnose

try:
    import server
    _SERVER_IMPORT_ERROR: str | None = None
except ModuleNotFoundError as exc:
    server = None
    _SERVER_IMPORT_ERROR = str(exc)

_PCB_TRACES_TOP_KEYS = {
    "action", "pcb_path", "output_path", "nets", "trace_width_mm", "clearance_mm",
    "via_size_mm", "via_drill_mm", "layer", "net_widths", "router", "dry_run", "backend", "options",
}


def _call_pcb_traces_compat(default_action: str | None = None, **kw: Any) -> Any:
    """Route flat legacy kwargs into `server.pcb_traces(..., options={...})` for backward compatibility."""
    top: dict[str, Any] = {}
    opts: dict[str, Any] = dict(kw.pop("options", None) or {})
    if default_action is not None and "action" not in kw:
        top["action"] = default_action
    for k, v in kw.items():
        if k in _PCB_TRACES_TOP_KEYS:
            top[k] = v
        else:
            opts[k] = v
    if opts:
        top["options"] = opts
    return server.pcb_traces(**top)


_TOOLS: dict[str, Any] = {}
if server is not None:
    _TOOLS = {
        "project": server.project,
        "module": server.module,
        "schematic": server.schematic,
        "circuit_block": server.circuit_block,
        "spice_sim": server.spice_sim,
        "pcb_layout": server.pcb_layout,
        "pcb_placement": server.pcb_placement,
        "pcb_zones": server.pcb_zones,
        "pcb_nets": server.pcb_nets,
        "pcb_traces": lambda **kw: _call_pcb_traces_compat(None, **kw),
        "calc_engineering": server.calc_engineering,
        "pcb_audit": server.pcb_audit,
        "run_electrical_pipeline": server.run_electrical_pipeline,
        "run_validations": server.run_validations,
        "export_project": server.export_project,
        "create_kicad_project": lambda **kw: server.project(action="create", **kw),
        "parse_bom": lambda **kw: server.project(action="parse_bom", **kw),
        "manage_design_decisions": lambda **kw: server.project(
            action="decisions",
            project_dir=kw.get("project_dir", ""),
            decision_action=kw.get("action", "check"),
            decisions=kw.get("decisions"),
            bom_or_pcb_path=kw.get("bom_or_pcb_path"),
        ),
        "list_modules": lambda **kw: server.module(action="list", **kw),
        "generate_module": lambda **kw: server.module(action="generate", **kw),
        "create_schematic": lambda **kw: server.schematic(
            action=("append" if kw.get("append") else "create"),
            output_path=kw.get("output_path", ""),
            project_name=kw.get("project_name", ""),
            components=kw.get("components"),
            nets=kw.get("nets"),
            title=kw.get("title", ""),
            remove_references=kw.get("remove_references"),
        ),
        "inspect_pcb_layout": lambda **kw: server.pcb_layout(action="read", **kw),
        "inspect_footprint_files": lambda **kw: server.pcb_layout(action="footprint_info", **kw),
        "add_footprints_to_pcb": lambda **kw: server.pcb_layout(action="add", **kw),
        "edit_pcb_layout": lambda **kw: server.pcb_layout(action="update", **kw),
        "create_netlist_from_bom": lambda **kw: server.pcb_nets(action="create_manifest", **kw),
        "add_nets_to_pcb": lambda **kw: server.pcb_nets(action="declare", **kw),
        "assign_pad_nets": lambda **kw: server.pcb_nets(action="assign", **kw),
        "apply_netlist_to_pcb": lambda **kw: server.pcb_nets(action="apply", **kw),
        "set_netclasses": lambda **kw: server.pcb_nets(action="set_netclasses", **kw),
        "edit_pcb_traces": lambda **kw: _call_pcb_traces_compat("edit", **kw),
        "fanout_power_vias": lambda **kw: _call_pcb_traces_compat("fanout", **kw),
        "autoroute_pcb_nets": lambda **kw: _call_pcb_traces_compat("autoroute", **kw),
        "refill_pcb_zones": lambda **kw: server.pcb_zones(action="refill", **kw),
        "analyze_ratsnest": lambda **kw: server.pcb_audit(check="ratsnest", **kw),
        "find_unrouted_pads": lambda **kw: server.pcb_audit(check="unrouted", **kw),
        "analyze_pcb_traces": lambda **kw: server.pcb_audit(check="traces", **kw),
        "check_mechanical_fit": lambda **kw: server.pcb_audit(check="mechanical", **kw),
    }


def run_tool(tool_name: str, args: dict[str, Any] | None = None) -> Any:
    """Invoke a consolidated KiCad MCP tool by name with keyword arguments.

    Args:
        tool_name: Registered tool key in `_TOOLS`.
        args: Optional dictionary of keyword arguments.

    Returns:
        JSON-serializable dictionary returned by the target tool.
    """
    func = _TOOLS.get(tool_name)
    if func is None:
        return {
            "status": "error",
            "error": (
                f"MCP server dependencies are unavailable: {_SERVER_IMPORT_ERROR}"
                if _SERVER_IMPORT_ERROR
                else f"Unknown tool '{tool_name}'. Available tools: {', '.join(sorted(_TOOLS))}."
            ),
        }
    kwargs = args or {}
    return func(**kwargs)


STATE_SUMMARY_SCHEMA_VERSION = "2.0.0"

TOOL_CALL_CHEATSHEET: dict[str, str] = {
    "schematic_read": "schematic(action='read', sch_path=..., compact=True)",
    "circuit_block": "circuit_block(action='insert', block_name='buck_dcdc'|'usb_c_power_esd'|'mcu_min_system', sch_path=..., project_name=...)",
    "pcb_nets_sync": "pcb_nets(action='sync_from_schematic', pcb_path=..., sch_path=..., place_missing_footprints=True)",
    "pcb_placement_rel": "pcb_placement(action='place_relative', pcb_path=..., ref='C1', anchor_ref='U1', anchor_pad='1', distance_mm=1.5)",
    "pcb_zones_keepout": "pcb_zones(action='add_keepout', pcb_path=..., keepout_zones=[{'name':'RF_ANT','min_x':0,'min_y':0,'max_x':15,'max_y':10,'layers':['*.Cu']}])",
    "pcb_traces_stitch": "pcb_traces(action='via_stitch', pcb_path=..., nets=['GND'], options={'stitch_mode':'grid'|'perimeter'|'thermal_pad', 'spacing_mm':3.0})",
    "pcb_traces_autoroute": "pcb_traces(action='autoroute', pcb_path=..., router='auto', clearance_mm=0.2, options={'route_first':True, 'auto_fanout':True})",
    "calc_engineering": "calc_engineering(calc_type='impedance'|'trace_current'|'thermal_vias'|'creepage'|'decoupling', params={...})",
    "run_validations_drc": "run_validations(target_path=..., validation_type='drc', schematic_parity=True, refill_zones=True, compact=True)",
    "export_crop": "export_project(target_path=..., output_path=..., export_type='crop_region', ref='U1', size_mm=20.0)",
}


def _build_stage_report(
    layout: dict[str, Any],
    ratsnest: dict[str, Any],
    unrouted: dict[str, Any],
    traces: dict[str, Any],
    fit: dict[str, Any],
) -> dict[str, Any]:
    """Build a compact stage-by-stage pass/fail report with exact MCP parameter hints."""
    silk = layout.get("silkscreen_audit", {})
    silk_ok = silk.get("undersized_text_count", 0) == 0 and silk.get("pad_overlap_warnings_count", 0) == 0
    unrouted_ok = bool(unrouted.get("passed", False))
    traces_ok = bool(traces.get("passed", False))
    fit_ok = bool(fit.get("passed", False))
    protected_tht = layout.get("mounting_technology", {}).get("protected_analog_tht_refs", [])

    next_actions: list[str] = []
    if not fit_ok:
        tht_hint = f" (preserve analog THT parts {protected_tht[:8]} — relocate coordinates, do not replace with SMD)" if protected_tht else ""
        next_actions.append(
            f"Fix collisions/sideways edge connectors via pcb_layout(action='update', footprint_placements={{'REF': {{'x': ..., 'y': ..., 'rotation': ..., 'anchor': 'center'}}}}){tht_hint}."
        )
    if not unrouted_ok:
        next_actions.append(
            "Route remaining unrouted/outer-zone-only pads via pcb_traces(action='fanout', nets=[...]) and pcb_traces(action='autoroute', router='auto')."
        )
    if not traces_ok:
        next_actions.append(
            "Widen undersized power trunks via pcb_traces(action='widen', net_widths={'NET': width_mm}, options={'auto_neckdown': True})."
        )
    if not silk_ok:
        next_actions.append(
            "Clean overlapping or undersized silkscreen labels via pcb_layout(action='update', clean_silkscreen=True)."
        )
    if not next_actions:
        next_actions.append(
            "Run run_validations(target_path=..., validation_type='drc', schematic_parity=True) and export_project."
        )

    stages = [
        {
            "stage": "layout_and_silkscreen",
            "status": "pass" if silk_ok else "warn",
            "footprint_count": layout.get("footprint_count", 0),
            "silkscreen_issues": silk.get("undersized_text_count", 0) + silk.get("pad_overlap_warnings_count", 0),
        },
        {
            "stage": "ratsnest",
            "status": "pass",
            "total_hpwl_mm": ratsnest.get("total_hpwl_mm", 0.0),
            "airwire_crossing_count": ratsnest.get("airwire_crossing_count", 0),
        },
        {
            "stage": "connectivity",
            "status": "pass" if unrouted_ok else "fail",
            "completely_unrouted": unrouted.get("counts", {}).get("completely_unrouted_count", 0),
            "zone_only": unrouted.get("counts", {}).get("zone_only_count", 0),
        },
        {
            "stage": "ipc2221_traces",
            "status": "pass" if traces_ok else "fail",
        },
        {
            "stage": "mechanical_fit",
            "status": "pass" if fit_ok else "fail",
            "edge_interfaces_failed": fit.get("summary", {}).get("edge_interfaces_failed", 0),
        },
    ]
    return {
        "schema_version": STATE_SUMMARY_SCHEMA_VERSION,
        "passed_all": bool(unrouted_ok and traces_ok and fit_ok and silk_ok),
        "stages": stages,
        "next_actions": next_actions,
    }


def save_state_summary(pcb_path: str, output_json: str) -> dict[str, Any]:
    """Run all core PCB inspections once and cache a versioned compact state JSON file on disk."""
    resolved_pcb = Path(pcb_path).expanduser().resolve()
    out_file = Path(output_json).expanduser().resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    layout = server.pcb_layout(action="read", pcb_path=str(resolved_pcb), compact=True)
    audit = server.pcb_audit(pcb_path=str(resolved_pcb), check="all", compact=False)
    ratsnest = audit.get("ratsnest", {})
    unrouted = audit["unrouted_pads"]
    traces = audit["traces"]
    fit = audit["mechanical_fit"]
    stage_report = _build_stage_report(layout, ratsnest, unrouted, traces, fit)

    payload = {
        "schema_version": STATE_SUMMARY_SCHEMA_VERSION,
        "pcb_path": str(resolved_pcb),
        "tool_call_cheatsheet": TOOL_CALL_CHEATSHEET,
        "stage_report": stage_report,
        "inspect_pcb_layout": layout,
        "analyze_ratsnest": ratsnest,
        "find_unrouted_pads": unrouted,
        "analyze_pcb_traces": traces,
        "check_mechanical_fit": fit,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    out_file.write_text(serialized, encoding="utf-8")

    return {
        "status": "ok",
        "schema_version": STATE_SUMMARY_SCHEMA_VERSION,
        "pcb_path": str(resolved_pcb),
        "output_json": str(out_file),
        "bytes": len(serialized.encode("utf-8")),
        "stage_report": stage_report,
        "passed": {
            "unrouted_pads": bool(unrouted.get("passed", False)),
            "traces": bool(traces.get("passed", False)),
            "mechanical_fit": bool(fit.get("passed", False)),
        },
        "locked": bool(layout.get("locked", False)),
    }


def _configure_utf8_stdout() -> None:
    """Configure UTF-8 console output on Windows when supported."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for invoking KiCad MCP tools, syncing schemas, or saving state summaries.

    Args:
        argv: Optional argument list overriding `sys.argv[1:]`.

    Returns:
        Process exit code (`0` on success, non-zero on error).
    """
    _configure_utf8_stdout()
    parser = argparse.ArgumentParser(description="Run a KiCad MCP tool directly.")
    parser.add_argument(
        "tool_name",
        nargs="?",
        choices=sorted([*list(_TOOLS), "doctor"]),
        help="Tool name from server.py",
    )
    parser.add_argument(
        "--args",
        default="{}",
        help="JSON object of keyword arguments for the tool",
    )
    parser.add_argument(
        "--args-file",
        help="Path to a UTF-8 JSON file containing keyword arguments (avoids Windows 32 KB CLI limits)",
    )
    parser.add_argument(
        "--sync-schemas",
        action="store_true",
        help="Write and validate JSON schema files for all MCP tools, then exit",
    )
    parser.add_argument(
        "--save-state-summary",
        nargs=2,
        metavar=("PCB_PATH", "OUTPUT_JSON"),
        help="Run layout/unrouted/trace/fit inspections once and write state JSON to disk",
    )
    parser.add_argument(
        "--record-trajectory",
        action="store_true",
        help="Append compact before/after PCB metrics and reward_delta to output/trajectories/<session>.jsonl",
    )
    parser.add_argument(
        "--session-id",
        default="default",
        help="Trajectory session identifier when --record-trajectory or KICAD_MCP_TRAJECTORY_LOG=1 is active",
    )
    parsed = parser.parse_args(argv)

    if parsed.sync_schemas:
        if server is None:
            print(json.dumps({"status": "error", "error": _SERVER_IMPORT_ERROR}))
            return 1
        result = server.sync_mcp_schemas()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "ok" else 1

    if parsed.tool_name == "doctor":
        result = diagnose()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "ok" else 1

    if parsed.save_state_summary:
        if server is None:
            print(json.dumps({"status": "error", "error": _SERVER_IMPORT_ERROR}))
            return 1
        pcb_path, output_json = parsed.save_state_summary
        result = save_state_summary(pcb_path=pcb_path, output_json=output_json)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "ok" else 1

    if not parsed.tool_name:
        parser.error("Provide a tool_name, --sync-schemas, or --save-state-summary.")

    try:
        if parsed.args_file:
            args_path = Path(parsed.args_file).expanduser().resolve()
            if not args_path.is_file():
                print(json.dumps({"status": "error", "error": f"--args-file not found: {args_path}"}))
                return 1
            tool_args = json.loads(args_path.read_text(encoding="utf-8-sig"))
        else:
            tool_args = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"status": "error", "error": f"Invalid arguments JSON: {exc}"}))
        return 1

    if not isinstance(tool_args, dict):
        print(json.dumps({"status": "error", "error": "Tool arguments must decode to a JSON object."}))
        return 1

    import os
    import trajectory_logger

    _SERVER_TRACKED = {
        "schematic", "circuit_block", "pcb_layout", "pcb_placement",
        "pcb_zones", "pcb_nets", "pcb_traces", "run_electrical_pipeline",
    }
    record_traj = trajectory_logger.is_trajectory_recording_enabled(parsed.record_trajectory)
    is_server_tracked = parsed.tool_name in _SERVER_TRACKED

    old_env_log = os.environ.get("KICAD_MCP_TRAJECTORY_LOG")
    old_env_sess = os.environ.get("KICAD_MCP_TRAJECTORY_SESSION")
    pcb_candidate = str(tool_args.get("pcb_path") or tool_args.get("target_path") or "")
    metrics_before = (
        trajectory_logger.collect_compact_pcb_metrics(pcb_candidate)
        if (record_traj and not is_server_tracked and pcb_candidate)
        else None
    )

    if record_traj and is_server_tracked:
        os.environ["KICAD_MCP_TRAJECTORY_LOG"] = "1"
        if parsed.session_id and parsed.session_id != "default":
            os.environ["KICAD_MCP_TRAJECTORY_SESSION"] = parsed.session_id
    try:
        result = run_tool(parsed.tool_name, tool_args)
    finally:
        if record_traj and is_server_tracked:
            if old_env_log is None:
                os.environ.pop("KICAD_MCP_TRAJECTORY_LOG", None)
            else:
                os.environ["KICAD_MCP_TRAJECTORY_LOG"] = old_env_log
            if old_env_sess is None:
                os.environ.pop("KICAD_MCP_TRAJECTORY_SESSION", None)
            else:
                os.environ["KICAD_MCP_TRAJECTORY_SESSION"] = old_env_sess

    if record_traj and not is_server_tracked:
        after_pcb = str(
            (result.get("saved_path") or result.get("pcb_path") or result.get("output_path") if isinstance(result, dict) else None)
            or pcb_candidate
        )
        metrics_after = trajectory_logger.collect_compact_pcb_metrics(after_pcb) if after_pcb else None
        proj_dir = (
            Path(str(tool_args["project_dir"]))
            if tool_args.get("project_dir")
            else (Path(after_pcb).expanduser().resolve().parent if after_pcb else Path.cwd())
        )
        trajectory_logger.append_trajectory_record(
            project_dir=proj_dir,
            tool_name=parsed.tool_name,
            args=tool_args,
            result=result,
            metrics_before=metrics_before,
            metrics_after=metrics_after,
            session_id=parsed.session_id,
        )

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not (isinstance(result, dict) and result.get("status") == "error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
