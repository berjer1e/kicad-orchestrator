---
name: kicad-tester-converter
description: >-
  KiCad 10 verification, compact RuleEngine audits, 2D vector spatial digest, SPICE, ERC/DRC,
  BOM preflight, mm-grid/DRC region crops, and JLCPCB-ready manufacturing exports.
---

# KiCad Tester & Converter v2.0 (DRC + RuleEngine, Spatial QA & Manufacturing)

1. **Locks & Backend:**
   - `run_validations(target_path, validation_type="locks")` (`~*.kicad_pro.lck` alone is non-blocking) and `validation_type="backend_status"`.
2. **Schematic, SPICE & Assets:**
   - `run_validations(sch_path, validation_type="erc", compact=True, errors_only=True)` → require `0` errors.
   - `spice_sim(analysis="op"|"ac"|"tran", ...)` and `module(action="verify", source=...)`.
3. **Mandatory `DRC + RuleEngine` Verification:**
   - `pcb_zones(action="refill", pcb_path=...)` after copper edits.
   - `run_validations(pcb_path, validation_type="drc", schematic_parity=True, refill_zones=True, compact=True, errors_only=True)` → require `0` errors, `0` unconnected, `0` parity.
   - `pcb_audit(pcb_path, check="all", compact=True)` → confirm `passed: true` (unrouted, IPC-2221, ΔU, decoupling, keepouts, return path, diff-pair skew incl. `_HOT/_COLD`, mechanical/2.5D).
   - For any issue site, inspect `pcb_audit(pcb_path, check="spatial", ref=...|center_mm=...)` + `export_project(export_type="crop_region", grid_mm=2.0, drc_markers=[...])`.
   - `module(action="preflight_bom", source=pcb_path)` → verify stock and Basic/Extended fee impact.
4. **Manufacturing Exports (`export_project`):**
   - `gerbers`, `drill`, `pos`, `bom`, `jlcpcb_bom_cpl` (applies standard KiCad→JLCPCB rotation heuristics & Bottom mirror formula — **always remind user to visually confirm orientations in JLCPCB's Assembly viewer** because KiCad 10 vs EasyEDA footprint 0° origins vary), `ipc2581`, `odb`, `step`, `glb`, `dxf`, `pcb_svg`, `sch_svg`, `sch_pdf`, `3d`, `crop_region`, `jobset`, `stats`.
