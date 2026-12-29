---
name: kicad-generator
description: >-
  KiCad 10 BOM parser, brownfield schematic CRUD (read/edit/append/remove/power/no_connect/subsheets),
  verified circuit blocks, SPICE simulation, and IPC-7351 parametric generator via kicad-orchestrator_kicad_mcp.
---

# KiCad Generator v2.0 (Schematics, Brownfield CRUD & Parametric Packages)

1. **Project & Calculations:**
   - `project(action="create", layers=2|4|6, stackup_preset="jlcpcb_4layer_7628"|"jlcpcb_4layer_3313"|...)`
   - `calc_engineering(calc_type="impedance"|"trace_current"|"thermal_vias"|"creepage"|"decoupling", params={...})`
2. **Components (Library-First → LCSC → Parametric):**
   - `module(action="lookup_part"|"search")` → `module(action="install_lcsc", lcsc_id="C...", project_dir=...)` or `module(action="install")`.
   - Only if missing: `module(action="generate_custom", spec={...})` (heterogeneous pads, QFN EP, `mezzanine` 2.5D, NPTH-safe VRML).
3. **Brownfield Schematic CRUD (Zero External Python):**
   - `circuit_block(action="insert", block_name=..., sch_path=...)` for standard verified subcircuits.
   - `schematic(action="read", compact=True)` recursively reads subsheets.
   - `schematic(action="edit", edits={"update_properties": ..., "relabel_pins": ..., "prefix_rename": ..., "add_pins_connections": ...})` surgically rewires existing symbols or isolates break-away panel nets (`P_*`).
   - `schematic(action="append", ...)` wires new parts directly to existing symbols; `schematic(action="remove", ...)` cleanly strips attached dangling wires/labels/no_connects; `add_power`/`add_subsheet` auto-offset Y without collisions.
   - Verify `run_validations(sch_path, validation_type="erc", compact=True)` hits `0` errors → `pcb_nets(action="sync_from_schematic", place_missing_footprints=True)`.
