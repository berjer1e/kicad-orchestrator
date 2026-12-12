---
name: kicad-searcher
description: >-
  Hardware component, datasheet, and KiCad 10 library researcher. Use when verifying
  MPN/LCSC parts, pinouts, mechanical dimensions, connector pitch/keying, 3D Z-heights,
  or finding/installing existing .kicad_mod and .kicad_sym assets.
---

# KiCad Searcher (Parts, Datasheets & Libraries)

Verify exact electrical and mechanical specs before generating schematics or layouts. Never guess pinouts, pitches, or dimensions.

## Workflow
1. **Part & Library Lookup First:**
   - Call `module(action="lookup_part", query="<MPN_or_part>", project_dir="<dir>", online=True, datasheet_path="<optional_pdf>")` to query JLCPCB/LCSC (`lcsc`, `mpn`, `package`, `datasheet_url`, `stock`) and local KiCad libraries in one call.
   - Call `module(action="search", query=..., kind="both", project_dir=...)` to locate exact `Lib:Item` IDs on disk.
2. **Import & Register External Assets:**
   - If a verified `.kicad_mod` or `.kicad_sym` is downloaded or local, install it via `module(action="install", source="<file_or_url>", project_dir="<dir>", lib_name="Project_Local")` — this verifies via `kicad-cli` and registers `${KIPRJMOD}` in `fp-lib-table`/`sym-lib-table`.
3. **Mechanical & Electrical Checklist (return compact table):**
   - **Electrical:** `Vdd`, `Imax`, required decoupling (`100 nF`), pull-ups (`I2C`), ESD/protection.
   - **Connectors (`J*`):** `vertical` vs `right_angle`, `THT` vs `SMD`, `pitch_mm`, keying/polarization, current rating.
   - **Modules / Stacking:** full overhanging board `width x height` (not just `PinSocket` width), `estimated_height_mm` (3D Z-height), standoff keepouts (`M2.5 >= 5.5 mm`, `M3 >= 6.5 mm`), RF/inductor no-copper zones.
