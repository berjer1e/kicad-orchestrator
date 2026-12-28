---
name: kicad-generator
description: >-
  KiCad 10 BOM parser, schematic CRUD (read/power/no_connect/subsheets), verified circuit blocks,
  SPICE simulation, and IPC-7351 parametric component generator via kicad-orchestrator_kicad_mcp.
---

# KiCad Generator (Schematics, Circuit Blocks & Parametric Packages)

1. **Project & Calculations:**
   - `project(action="create", layers=2|4|6, stackup_preset="jlcpcb_4layer_7628"|"jlcpcb_4layer_3313"|...)`
   - `calc_engineering(calc_type="impedance"|"trace_current"|"thermal_vias"|"creepage"|"decoupling", params={...})`
2. **Components (Library-First → LCSC → Parametric):**
   - `module(action="lookup_part"|"search")` → `module(action="install_lcsc", lcsc_id="C...", project_dir=...)` or `module(action="install")` (auto-merges `.kicad_sym` without clobbering existing symbols).
   - Only if missing: `module(action="generate_custom", spec={...})` — supports heterogeneous per-pin `pad_w`/`pad_h`/`drill`/`slot_w`/`slot_h`/`pad_type`, QFN `ep_width`/`ep_height`, `mezzanine` 2.5D, and `model_3d`.
3. **Verified Subcircuits & Schematic CRUD:**
   - Insert standard blocks in 1 call via `circuit_block(action="insert", block_name=..., sch_path=...)`.
   - Inspect/edit schematics via `schematic(action="read"|"create"|"append"|"remove"|"add_power"|"add_no_connect"|"add_subsheet")` with `LCSC`/`MPN` properties and multi-`unit` support.
   - Simulate analog/power subcircuits via `spice_sim(analysis="op"|"ac"|"tran")`.
   - After `run_validations(sch_path, validation_type="erc")` hits `0` errors, run `pcb_nets(action="sync_from_schematic", place_missing_footprints=True)`.
