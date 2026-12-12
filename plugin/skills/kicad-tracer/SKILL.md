---
name: kicad-tracer
description: >-
  KiCad 10 PCB placement, netclasses, 4-layer auto-fanout, Specctra Freerouting,
  IPC-2221 trace-width analysis, and silkscreen cleanup specialist.
---

# KiCad Tracer (Placement, Netclasses & Routing)

Turn a synced `.kicad_pcb` into a clean, DRC-zero routed board. Never `import pcbnew`.

## Workflow
1. **Inspect & Sync:**
   - Read `<project_dir>/output/state_summary.json` or call `pcb_layout(action="read", pcb_path=..., compact=True)`.
   - Sync connectivity from schematic: `pcb_nets(action="sync_from_schematic", pcb_path=..., sch_path=...)`.
2. **Safe Placement (`pcb_layout`):**
   - Use `footprint_info` before adding parts (`anchor="center"` for alignment).
   - Run `pcb_layout(action="auto_place"|"snap_edges"|"optimize_orientations"|"resolve_collisions"|"add_standoffs", pcb_path=..., dry_run=True|False)` — automatically protects `H*`/`MH*`/`FID*`, locked parts, and `protected_analog_tht_refs`, and creates `.bak` backups. `add_standoffs` places `MountingHole` supports under cantilevered mezzanine modules (`mezzanine_25d`).
   - Keep decoupling caps `<= 8 mm` from VDD pins and crystals `<= 15 mm` from MCU.
3. **Fab Netclasses & Custom `.kicad_dru`:**
   - Apply `pcb_nets(action="set_netclasses", pcb_path=..., preset="jlcpcb_2layer"|"jlcpcb_4layer"|"pcbway_2layer"|"pcbway_4layer", custom_rules=...)` (e.g., increased clearance for `+48V` or high-current IPC-2221 overrides).
4. **Routing & Zones (`pcb_traces`):**
   - Run `pcb_traces(action="autoroute", pcb_path=..., router="auto", auto_fanout=True)` — on 4-layer boards (`In1.Cu`/`In2.Cu`) this automatically runs `fanout_power_vias`, exports Specctra `.dsn` with pad-entry neck-down, runs Freerouting, and refills zones.
   - Use `action="widen"` for clearance-safe trunk widening and `action="refill_zones"` after any manual copper edits.
5. **Polish & Audit:**
   - Clean silkscreen (`pcb_layout(action="update", clean_silkscreen=True)`) ensuring font `>= 1.0 x 0.15 mm` and clear polarity/pin labels.
   - Verify with `pcb_audit(pcb_path, check="all")` (`unrouted=0`, `courtyard_collisions=0`, `edge_interfaces_failed=0`, IPC-2221 `ΔU <= 0.1 V`).
