---
name: kicad-tester-converter
description: >-
  KiCad 10 verification, RuleEngine audits, SPICE, compact ERC/DRC, BOM preflight,
  Vision-in-the-Loop region crops, and complete KiCad 10 manufacturing exports.
---

# KiCad Tester & Converter (QA, Vision Crops & Manufacturing)

1. **Locks & Backend:**
   - `run_validations(target_path, validation_type="locks")` and `validation_type="backend_status"`.
2. **Schematic, SPICE & Assets:**
   - `run_validations(sch_path, validation_type="erc", compact=True, errors_only=True)` -> require `0` errors.
   - `spice_sim(analysis="op"|"ac"|"tran", ...)` for critical analog/power/filter circuits.
   - `module(action="verify", source=...)` for custom footprints/symbols.
3. **RuleEngine Audit & DRC:**
   - `pcb_zones(action="refill", pcb_path=...)` after copper edits.
   - `run_validations(pcb_path, validation_type="drc", schematic_parity=True, compact=True, errors_only=True)` -> require `0` errors.
   - `pcb_audit(pcb_path, check="all")` -> confirm `passed: true` (unrouted, IPC-2221, ΔU, decoupling, keepouts, return path, diff-pair skew, mechanical/2.5D).
   - `module(action="preflight_bom", source=pcb_path)` -> verify stock and Basic/Extended fee impact.
4. **Production & Vision-in-the-Loop Exports (`export_project`):**
   - Fabrication: `gerbers`, `drill`, `pos`, `bom`, `jlcpcb_bom_cpl`, `ipc2581`, `odb`, `step`, `glb`, `dxf`, `jobset`, `stats`.
   - Visual QA: `pcb_svg`, `sch_svg`, `sch_pdf`, `3d` (`top`/`bottom`), and zoomed **`crop_region`** (`ref="U1"` or `center_mm=[x, y]`, `size_mm=20`) around critical nodes or DRC sites.
