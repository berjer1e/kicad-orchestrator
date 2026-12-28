---
name: kicad-tracer
description: >-
  KiCad 10 PCB geometry, 2.5D placement solver (place_relative/clusters), keepouts/zones,
  diff pairs, via stitching, 4/6-layer power-plane-safe Freerouting, and silkscreen polish specialist.
---

# KiCad Tracer (Placement, Keepouts, Zones & Routing)

Turn a synced `.kicad_pcb` into a clean, DRC-zero, SI/PI-verified board. Never `import pcbnew`.

1. **Snapshot & Sync:**
   - Save a rollback point: `project(action="snapshot", pcb_path=..., label="pre_place")`.
   - Sync schematic (places missing footprints + propagates `LCSC`/`MPN`): `pcb_nets(action="sync_from_schematic", pcb_path=..., sch_path=..., place_missing_footprints=True)`.
2. **Board Outline & Keepouts:**
   - `pcb_layout(action="set_outline", board_outline={...})` supporting rectangles, rounded corners, custom `points` polygons, and internal `cutouts`/`slots`.
   - `pcb_zones(action="add_keepout", keepout_zones=[...])` under Wi-Fi/BLE antennas, inductors, and HV gaps; `add_copper` with `priority` and `connect_pads: "solid"|"thermal"`.
3. **Placement (`pcb_placement`):**
   - Use `place_cluster` for functional blocks (Power / MCU / Analog / RF) and `place_relative` to pin decoupling caps (`<= 3 mm` from VDD) and crystals (`<= 10 mm` from XTAL).
   - Polish with `auto_place` (`snap_edges` → `optimize_orientations` → `resolve_collisions`) and `add_standoffs` for cantilevered mezzanines.
4. **Rules, Routing & Stitching:**
   - Compute exact widths with `calc_engineering(calc_type="impedance"|"trace_current"|"thermal_vias")`.
   - Apply `pcb_nets(action="set_netclasses", preset="jlcpcb_4layer", ...)` (includes `DiffPair_90`, `DiffPair_100`, `RF_50`).
   - Route diff pairs via `pcb_traces(action="route_diff_pair")`, autoroute remaining nets via `pcb_traces(action="autoroute", router="auto", auto_fanout=True)` (4/6-layer power planes stay uncut!), widen trunks (`action="widen"`), add GND/thermal vias (`action="via_stitch"`), and `pcb_zones(action="refill")`.
5. **Polish & Audit:**
   - `pcb_layout(action="clean_silkscreen")` and `pcb_audit(pcb_path, check="all")`.
