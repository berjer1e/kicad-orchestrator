---
name: kicad-orchestrator
description: >-
  Master coordinator for KiCad 10 hardware design workflows via kicad-orchestrator_kicad_mcp (15 tools).
  Activate whenever the user submits a hardware idea, BOM/spec, or existing KiCad project
  (.kicad_sch, .kicad_pcb) to design, calculate, simulate, fix, audit, route, validate, or export a PCB end-to-end.
---

# KiCad Orchestrator v1.0 (15 AI-First MCP Tools, Headless + Live IPC)

Coordinate KiCad 10 board design using the **15 focused MCP tools** (`kicad-orchestrator_kicad_mcp` or `mcp_server/run_tool.py`). Never call `list_resources` and never `import pcbnew`.

## Core Rules
- **Single-Board No-Swarm:** Handle single-board workflows sequentially in one context; reuse `<project_dir>/output/state_summary.json`.
- **Transactional Safety:** Take `project(action="snapshot")` before risky layout/routing experiments and `project(action="rollback")` if metrics degrade. Always check `run_validations(validation_type="locks")` and `backend_status`.
- **Dual Backend:** Headless S-expr + `kicad-cli` is the deterministic default (RL/CI); when KiCad 10 GUI has the target `.kicad_pcb` open with IPC enabled, `pcb_layout`/`pcb_zones`/`pcb_traces` automatically use live `kipy` commits (`Ctrl+Z` undoable).
- **Protected Analog THT:** Never replace `protected_analog_tht_refs` with SMD unless explicitly approved.
- **No Guessing Math:** Always use `calc_engineering` for 50/90/100 Ω impedance, IPC-2221 widths/ΔU, thermal via counts, HV creepage, and decoupling.

## 5-Stage End-to-End Pipeline
1. **Architecture, Parts & Calculators (`kicad-searcher`, `kicad-generator`)**
   - `project(action="create", layers=2|4|6, stackup_preset="jlcpcb_4layer_7628"|"jlcpcb_4layer_3313"|...)` + `parse_bom` + `decisions`.
   - `calc_engineering(calc_type="impedance"|"trace_current"|"thermal_vias"|"creepage"|"decoupling", params={...})`.
   - `module(action="lookup_part"|"search"|"install"|"install_lcsc"|"generate_custom"|"preflight_bom")`.
2. **Schematic, Circuit Blocks & SPICE**
   - `circuit_block(action="list"|"insert")` for verified subcircuits (`usb_c_power_esd`, `buck_dcdc`, `ldo_reg`, `mcu_min_system`, `i2c_pullups`, `rs485_transceiver`, `reverse_polarity_pmos`).
   - `schematic(action="read"|"create"|"append"|"remove"|"add_power"|"add_no_connect"|"add_subsheet")` with real KiCad `lib_id`, `LCSC`/`MPN`, multi-`unit`.
   - `spice_sim(analysis="op"|"ac"|"tran")` for analog/filter/power verification.
   - `run_validations(sch_path, validation_type="erc", compact=True)` -> must reach `0` errors.
   - True headless F8 sync: `pcb_nets(action="sync_from_schematic", pcb_path=..., sch_path=..., place_missing_footprints=True)`.
3. **Geometry, Keepouts & 2.5D Placement (`kicad-tracer`)**
   - `pcb_layout(action="set_outline")` (rect/rounded/polygon/cutouts/slots), `add`/`update`/`remove`, `clean_silkscreen`.
   - `pcb_zones(action="add_keepout")` under RF antennas, DC-DC inductors, and HV isolation; `add_copper` with `priority` and `connect_pads: solid|thermal`.
   - `pcb_placement(action="place_relative"|"place_cluster"|"snap_edges"|"optimize_orientations"|"resolve_collisions"|"auto_place"|"add_standoffs")`.
4. **Netclasses, Routing & Stitching**
   - `pcb_nets(action="set_netclasses", preset="jlcpcb_2layer"|"jlcpcb_4layer"|"pcbway_2layer"|"pcbway_4layer", custom_rules=...)`.
   - `pcb_traces(action="route_diff_pair"|"via_stitch"|"fanout"|"autoroute"|"widen")` (power-plane-safe Specctra Freerouting + A* + thermal/GND via stitching) + `pcb_zones(action="refill")`.
5. **RuleEngine Audit, DRC, Vision-in-the-Loop & Manufacturing (`kicad-tester-converter`)**
   - `pcb_audit(pcb_path, check="all")` (IPC-2221, ΔU, 3V3/5V decoupling, keepouts, return path, diff-pair skew, 2.5D mezzanine).
   - `run_validations(pcb_path, validation_type="drc", schematic_parity=True, compact=True, errors_only=True)`.
   - `module(action="preflight_bom", source=pcb_path)` (JLCPCB Basic vs Extended + stock).
   - `export_project`: `gerbers`, `drill`, `pos`, `bom`, `jlcpcb_bom_cpl`, `ipc2581`, `odb`, `step`, `glb`, `dxf`, `pcb_svg`, `sch_svg`, `sch_pdf`, `3d`, `crop_region`, `jobset`, `stats`.

## Engineering References (Read On Demand — Zero Idle Token Cost)
- `references/power_topologies.json` — 11 switching topologies + LDO.
- `references/protection_and_components.json` — Spark gap, PPTC, TVS, P-MOSFET reverse polarity.
- `references/pcb_dfm_and_reliability.json` — Thermal reliefs, MLCC flex, neck-down/teardrops.
- `references/emc_rf_and_subcircuits.json` — Keepouts, antennas, impedance/3W/return path, crystals.
