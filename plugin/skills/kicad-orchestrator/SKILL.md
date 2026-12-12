---
name: kicad-orchestrator
description: >-
  Master coordinator for KiCad 10 hardware design workflows via kicad-orchestrator_kicad_mcp.
  Activate whenever the user submits a hardware BOM/spec or existing KiCad project
  (.kicad_sch, .kicad_pcb) to design, fix, audit, route, validate, or export a PCB end-to-end.
---

# KiCad Orchestrator (5-Stage Pipeline)

Coordinate KiCad 10 board design using the **10 unified MCP tools** (`kicad-orchestrator_kicad_mcp` or `mcp_server/run_tool.py`). Never call `list_resources` (tool-only server) and never `import pcbnew`.

## Core Rules
- **Single-Board No-Swarm:** Handle single-board workflows sequentially in one context; reuse `<project_dir>/output/state_summary.json` instead of re-dumping full reports.
- **Lock Safety:** Run `run_validations(target_path, validation_type="locks")` before edits. Respect `.lck` files (`ok_staged`) and `dry_run=True` previews.
- **Protected Analog THT:** Never replace `protected_analog_tht_refs` with SMD unless the user explicitly approves.
- **Library-First:** Always prefer native/project KiCad libraries over generating new footprints/symbols.

## 5-Stage Pipeline
1. **Parts & Libraries (`kicad-searcher`, `kicad-generator`)**
   - `project(action="parse_bom")` & `project(action="decisions", decision_action="check"|"load")`
   - `module(action="lookup_part", query=..., project_dir=...)` -> `module(action="search")` -> `module(action="install")` (`${KIPRJMOD}`) -> only if missing, `module(action="generate_custom")`.
2. **Schematic & Sync**
   - `schematic(action="create"|"append"|"remove")` using real KiCad `lib_id` (e.g., `Device:R`, `Amplifier_Operational:NE5532`, `power:GND`).
   - `run_validations(sch_path, validation_type="erc", compact=True)` -> must reach `0` errors.
   - `pcb_nets(action="sync_from_schematic", pcb_path=..., sch_path=...)`.
3. **Safe Placement (`kicad-tracer`)**
   - `pcb_layout(action="auto_place"|"snap_edges"|"optimize_orientations"|"resolve_collisions", pcb_path=..., dry_run=True|False)` (auto-protects `H*`, locked parts, and `protected_analog_tht_refs`).
4. **Fab Rules & Routing**
   - `pcb_nets(action="set_netclasses", preset="jlcpcb_2layer"|"jlcpcb_4layer"|"pcbway_2layer"|"pcbway_4layer", custom_rules=...)`.
   - `pcb_traces(action="autoroute", router="auto", auto_fanout=True)` (4-layer auto-fanout + Specctra Freerouting + zone refill).
5. **Audit, DRC & Manufacturing (`kicad-tester-converter`)**
   - `pcb_audit(pcb_path, check="all")` + `run_validations(pcb_path, validation_type="drc", schematic_parity=True, compact=True, errors_only=True)`.
   - `export_project`: `gerbers`, `drill`, `jlcpcb_bom_cpl`, `step`, `pcb_svg`, `3d`. Visually inspect `3d`/`pcb_svg` before sign-off.
   - Optional RL/SFT logging: pass `--record-trajectory` to `run_tool.py` (or `KICAD_MCP_TRAJECTORY_LOG=1`).

## Engineering References (Read On Demand — Zero Idle Token Cost)
Load only the relevant JSON file from `references/` when designing that subsystem:
- `references/power_topologies.json` — 11 switching topologies (Buck, Boost, Buck-Boost, Flyback, Forward, 2-Transistor Forward, Push-Pull, Half/Full-Bridge, SEPIC, Cuk) + LDO.
- `references/protection_and_components.json` — Spark gap, make-first/break-last, PPTC/fuses, TVS/Zener, P-MOSFET reverse polarity, component taxonomy.
- `references/pcb_dfm_and_reliability.json` — Tombstoning/thermal reliefs, MLCC flex orientation, neck-down/teardrops, pad & via types.
- `references/emc_rf_and_subcircuits.json` — Eddy currents/no-fill keepouts, PCB antennas, impedance/3W/return path, pull-ups, debounce, crystals, MOSFET drive, audio caps.
