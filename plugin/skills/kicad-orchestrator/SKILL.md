---
name: kicad-orchestrator
description: >-
  Master coordinator for KiCad 10 hardware design workflows via kicad-orchestrator_kicad_mcp (15 tools).
  Activate whenever the user submits a hardware idea, BOM/spec, or existing KiCad project
  (.kicad_sch, .kicad_pcb) to design, calculate, simulate, fix, audit, route, validate, or export a PCB end-to-end.
---

# KiCad Orchestrator v2.0 (15 AI-First MCP Tools — Zero-Python Brownfield & RL Ready)

Coordinate KiCad 10 greenfield & brownfield PCB design using **ONLY the 15 MCP tools** (`kicad-orchestrator_kicad_mcp` or `mcp_server/run_tool.py`). Never write ad-hoc Python PCB/schematic scripts, never call `list_resources`, and never `import pcbnew`.

## Core Engineering Principles
- **AI = Tech Lead, Algorithm = Draftsman:** Set constraints, keepouts, `.kicad_dru` HV rules, netclasses, and pinned connectors; let deterministic solvers draw `45°` `(segment)` traces with turn penalty + pull-tight (optional `fillet (arc)` for RF, no spline/polynomial tracks).
- **Zero-Python Brownfield CRUD:** Use `schematic(action="edit"|"remove"|"append")`, `pcb_layout(action="set_outline", board_outline={..., "mouse_bites": ...})`, `pcb_layout(action="add", footprints=[{..., "board_only": True}])`, and `pcb_traces(options={...})` directly.
- **Mandatory `DRC + RuleEngine` Pairing:** DRC alone is insufficient — ALWAYS pair `run_validations(validation_type="drc", schematic_parity=True, refill_zones=True)` with `pcb_audit(check="all", compact=True)` (IPC-2221, ΔU, decoupling, keepouts, return path, diff-pair skew).
- **Physical Spatial Vision (Zero Context Bloat):** Inspect congested or DRC-failing regions with `pcb_audit(check="spatial", ref=...|center_mm=...)` (exact vector 2D ASCII map + obstacle clearances) and `export_project(export_type="crop_region", grid_mm=2.0, drc_markers=[...])` instead of reading raw `.kicad_pcb` text.
- **Dual Backend & Transactional Safety:** Take `project(action="snapshot")` before risky layout/routing steps and `project(action="rollback")` if metrics degrade. Live KiCad 10 IPC (`kipy`) auto-engages when the target `.kicad_pcb` is open in GUI; `~*.kicad_pro.lck` alone never blocks headless edits.
- **Protected Analog THT & No Guessing Math:** Never replace `protected_analog_tht_refs` with SMD without approval; always compute impedance, trace current/ΔU, thermal vias, HV creepage, and decoupling via `calc_engineering`.

## Iterative `Place ↔ Route` Workflow (≤ 5 Iterations)
1. **Architecture, Schematic CRUD & SPICE (`kicad-generator`, `kicad-searcher`)**
   - `project(action="create", layers=2|4|6, stackup_preset="jlcpcb_4layer_7628"|"jlcpcb_4layer_3313"|...)`, `calc_engineering`, `module(action="lookup_part"|"install_lcsc"|"generate_custom")`.
   - `circuit_block(action="insert")` + `schematic(action="read"|"create"|"append"|"edit"|"remove"|"add_power"|"add_no_connect"|"add_subsheet")`.
   - `run_validations(sch_path, validation_type="erc", compact=True)` → must reach `0` errors → `pcb_nets(action="sync_from_schematic", place_missing_footprints=True)`.
2. **Pin Constraints (~15% `pinned_refs`), Outline, Keepouts & Rules (`kicad-tracer`)**
   - `pcb_layout(action="set_outline")` (polygon / cutouts / slots / `mouse_bites`), `pcb_layout(action="add", board_only=True)` for mounting holes, `pcb_zones(action="add_keepout"|"add_copper")`.
   - `pcb_nets(action="set_netclasses", preset="jlcpcb_4layer"|"pcbway_4layer"|..., custom_rules=[...])` (slash-safe `*+12V*`/`*GND*` + `DiffPair_90/100` + `RF_50` + `.kicad_dru`).
3. **Closed-Loop `Place ↔ Route` (≤ 5 Iterations):**
   - `project(action="snapshot")` → `pcb_placement(action="place_cluster"|"place_relative"|"resolve_collisions"|"optimize_orientations", pinned_refs=[...])` (THT cross-layer collision-safe) → `pcb_traces(action="autoroute", router="auto", options={"route_first": True, "route_layers": ["F.Cu", "B.Cu"]})` (single-threaded `-mt 1` Freerouting + 1-pin `__OBS_*` plane/NC obstacles + post-route A* fanout) → `pcb_traces(action="widen"|"via_stitch")` → `pcb_zones(action="refill")`.
   - Verify with `run_validations("drc", schematic_parity=True)` + `pcb_audit(check="all", compact=True)`. If metrics improve → `snapshot`; if worse → `rollback` and inspect bottleneck via `pcb_audit(check="spatial")` + `crop_region`.
4. **QA & Manufacturing (`kicad-tester-converter`)**
   - `pcb_layout(action="clean_silkscreen")`, `module(action="preflight_bom")`, `export_project` (`gerbers`, `drill`, `jlcpcb_bom_cpl` with JLCPCB rotation offsets, `step`, `sch_pdf`, `pcb_svg`, `3d`, `crop_region`).

## Engineering References (Read On Demand)
- `references/power_topologies.json` — 11 switching topologies + LDO.
- `references/protection_and_components.json` — Spark gap, PPTC, TVS, P-MOSFET reverse polarity.
- `references/pcb_dfm_and_reliability.json` — Thermal reliefs, MLCC flex, neck-down/teardrops.
- `references/emc_rf_and_subcircuits.json` — Keepouts, antennas, impedance/3W/return path, crystals.
