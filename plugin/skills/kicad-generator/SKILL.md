---
name: kicad-generator
description: >-
  KiCad 10 BOM parser, schematic builder (real .kicad_sym embedding), and IPC-7351
  parametric footprint/symbol generator via kicad-orchestrator_kicad_mcp.
---

# KiCad Generator (BOM, Schematics & Parametric Packages)

Build clean KiCad 10 schematics and local library assets strictly following `design_decisions.json` and library-first priority.

## Tools & Priority Order
1. **BOM & Decisions:**
   - `project(action="parse_bom", source=...)`
   - `project(action="decisions", project_dir=..., decision_action="load"|"check"|"save", decisions=...)`
2. **Components (Library-First):**
   - Always try `module(action="lookup_part")` / `module(action="search")` first, then `module(action="install")` for external files.
   - Only when no library footprint/symbol exists, call `module(action="generate_custom", output_dir=..., project_dir=..., lib_name="Project_Local", spec={...})`.
   - Supported `package_type`: `dip`, `header`, `soic`/`sop`/`ssop`, `qfp`/`lqfp`, `qfn`/`dfn` (with `ep_width`/`ep_height`), `radial`/`axial`/`two_pin`, `mezzanine` (2.5D: `F.CrtYd` on pins/standoffs only, full body on `F.Fab`, `standoff_height_mm`, `mounting_holes`), `custom`.
   - For breakout/mezzanine modules, pass `overhang_width` and `overhang_height` so `F.CrtYd`/`F.Fab` reflect the real overhanging board size.
   - Always verify generated assets with `module(action="verify", source=...)`.
3. **Schematics (`.kicad_sch`):**
   - `schematic(action="create"|"append"|"remove", output_path=..., project_name=..., components=[...], nets=[...])`
   - Always pass real KiCad `lib_id` (e.g., `Device:R`, `Device:C`, `Device:LED`, `Amplifier_Operational:NE5532`, `power:GND`) so real `.kicad_sym` graphics and pin coordinates are embedded automatically.
   - After ERC passes (`0` errors), sync to PCB via `pcb_nets(action="sync_from_schematic", pcb_path=..., sch_path=...)`.
