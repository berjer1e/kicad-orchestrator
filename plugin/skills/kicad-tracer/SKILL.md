---
name: kicad-tracer
description: >-
  KiCad 10 PCB geometry, break-away mouse-bites, cross-layer THT 2.5D placement, keepouts/zones,
  single-threaded route-first Freerouting + A* fanout, diff pairs, via stitching, and silkscreen polish.
---

# KiCad Tracer v2.0 (Iterative Place ↔ Route, Keepouts & Routing)

Turn a synced `.kicad_pcb` into a DRC-zero, RuleEngine-verified board using ONLY MCP tools.

1. **Snapshot, Outline, Mouse-Bites & Keepouts:**
   - `project(action="snapshot", pcb_path=..., label="pre_place")` before layout experiments.
   - `pcb_layout(action="set_outline", board_outline={..., "cutouts": [...], "mouse_bites": {...}})` for polygons, slots, and break-away panels; `pcb_layout(action="add", footprints=[{..., "board_only": True}])` for mechanical holes; `pcb_layout(action="graphics")` auto-mirrors `B.SilkS`.
   - `pcb_zones(action="add_keepout")` under RF antennas, inductors, and HV gaps; `add_copper` with `priority` and `connect_pads: "solid"|"thermal"`.
2. **Pin ~15% Fixed Parts + Cross-Layer THT-Safe Placement (`pcb_placement`):**
   - Pin edge connectors, `H*` holes, and panel controls via `pinned_refs`.
   - Use `place_cluster` (keepout/cutout/THT-safe), `place_relative`, `snap_edges`, `optimize_orientations`, `resolve_collisions` (enforces THT clearance across both `F.Cu` & `B.Cu`), and `add_standoffs`.
3. **Rules & Closed-Loop Routing (`≤ 5` iterations):**
   - `pcb_nets(action="set_netclasses", preset="jlcpcb_4layer"|"pcbway_4layer", custom_rules=[...])` (slash-safe power patterns + `DiffPair_90/100` + `RF_50` + `.kicad_dru`).
   - Route diff pairs via `pcb_traces(action="route_diff_pair", options={"net_p": ..., "net_n": ..., "waypoints": ..., "match_length_mm": ...})`.
   - Autoroute via `pcb_traces(action="autoroute", router="auto", options={"route_first": True, "route_layers": ["F.Cu", "B.Cu"]})` (single-threaded `-mt 1` Freerouting with full polygon/cutout/keepout/DRU/1-pin `__OBS_*` export + post-route local A* `fanout`).
   - Widen trunks via `pcb_traces(action="widen", nets=[...])`, add cutout/DRU-safe GND/thermal stitching via `pcb_traces(action="via_stitch", nets=["/GND"], options={"stitch_mode": "grid"|"perimeter"|"thermal_pad", "spacing_mm": 6.0})`, and `pcb_zones(action="refill")`.
4. **Spatial Debug & Polish:**
   - On any routing bottleneck, call `pcb_audit(check="spatial", ref=...|center_mm=...)` + `export_project(export_type="crop_region", grid_mm=2.0, drc_markers=[...])`, nudge flexible parts, `snapshot` on improvement or `rollback` on regression, and finish with `pcb_layout(action="clean_silkscreen")`.
