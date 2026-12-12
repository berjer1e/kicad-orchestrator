---
name: kicad-tester-converter
description: >-
  KiCad 10 verification, compact ERC/DRC, mechanical & trace auditing, lock safety,
  and production export specialist (Gerbers, Drill, JLCPCB BOM/CPL, STEP, SVG, 3D PNG).
---

# KiCad Tester & Converter (QA & Manufacturing Exports)

Verify electrical, mechanical, and manufacturing readiness before sign-off.

## Verification Checklist
1. **Lock & State Check:**
   - `run_validations(target_path, validation_type="locks")` before any write or export.
2. **Schematic, SPICE & Footprint/Symbol Validation:**
   - `run_validations(sch_path, validation_type="erc", compact=True, errors_only=True)` -> require `0` errors.
   - For analog/power/filter subcircuits, run `run_validations(target_path=sch_or_cir, validation_type="spice", analysis="op"|"ac"|"tran", expected_voltages=...)` (uses KiCad 10's bundled `ngspice`).
   - `module(action="verify", source=...)` or `run_validations(fp_or_sym, validation_type="footprint"|"symbol")` for custom assets.
3. **PCB DRC & Engineering Audit:**
   - `pcb_traces(action="refill_zones", pcb_path=...)` if zones changed.
   - `run_validations(pcb_path, validation_type="drc", schematic_parity=True, compact=True, errors_only=True)` -> require `0` errors, `0` unconnected, `0` parity mismatches.
   - `pcb_audit(pcb_path, check="all")` -> confirm `courtyard_collisions: 0`, `edge_interfaces_failed: 0`, `completely_unrouted_count: 0`, IPC-2221 trace widths & `ΔU <= 0.1 V`, and intact `protected_analog_tht_refs`.
4. **Production & Visual Exports (`export_project`):**
   - Manufacturing: `gerbers`, `drill`, `jlcpcb_bom_cpl` (`bom_jlcpcb.csv` + `cpl_jlcpcb.csv`), `step`.
   - Visual QA: `pcb_svg`, `3d` (`side="top"` and `"bottom"`), `sch_pdf`. Visually inspect renders for silkscreen overlaps, edge overhangs, and module clearances before final sign-off.
