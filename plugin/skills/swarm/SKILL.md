---
name: swarm
description: >-
  Host-agnostic KiCad workflow coordinator. Uses native subagents when available
  and falls back to deterministic MCP pipeline calls when they are unavailable.
---

# KiCad Swarm Coordinator

Read [`../shared/WORKFLOW.md`](../shared/WORKFLOW.md) and the repository `AGENTS.md` first.
The MCP server supplies tools; the host supplies workers. Never assume that MCP can create
subagents.

## Native mode

**Single-board rule:** Never spawn a Swarm for a single `.kicad_pcb` project (stages are strictly sequential and share one mutable PCB file). Only use parallel workers when sharded across *multiple independent boards*; for a single board, use the single-agent **Fallback mode** below.

When the host exposes subagent/swarm APIs for multi-board work, delegate bounded roles:

- `searcher`: verify external module dimensions, pinout, variants, and footprint candidates.
- `generator`: create schematic, symbols, footprints, and the netlist manifest.
- `tracer`: apply the netlist, place/route PCB copper, and add explicit GND connectivity.
- `tester-converter`: run ERC, DRC with schematic parity, mechanical checks, and exports.

Pass only artifact paths and compact failure summaries between workers. The coordinator owns
the final gate and must stop on unresolved design decisions or missing pad assignments.

## Fallback mode

If workers are unavailable, quota-limited, or denied (and ALWAYS for any single-board project), run the deterministic MCP tools directly:

1. `project(action="create"|"parse_bom")` + `schematic(action="create"|"read"|"edit"|"append"|"remove")` / `circuit_block`
2. `pcb_nets(action="sync_from_schematic", place_missing_footprints=True)` + `pcb_nets(action="set_netclasses")`
3. `pcb_layout` (`outline_spec`, `mouse_bites`, `board_only`) + `pcb_placement` + `pcb_zones`
4. `pcb_traces(action="autoroute"|"fanout"|"widen"|"diff_pair"|"via_stitch", options={...})` (or `run_electrical_pipeline`)
5. `run_validations(validation_type="erc"|"drc"|"locks")` + `pcb_audit(check="all", compact=True)` + `pcb_audit(check="spatial")` + `export_project`

Return `PASS`, `PASS WITH WARNINGS`, or `BLOCKED` with exact artifact paths and tool results.
Never report a clean electrical design without actual ERC/DRC output.
