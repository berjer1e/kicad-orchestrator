# KiCad Orchestrator Roadmap

## Completed (`v0.7` – `v0.8` local)
- 10 consolidated CRUD/workflow MCP tools (`project`, `module`, `schematic`, `pcb_layout`, `pcb_nets`, `pcb_traces`, `pcb_audit`, `run_electrical_pipeline`, `run_validations`, `export_project`).
- Pure-Python Specctra `.dsn`/`.ses` bridge + Freerouting + 4-layer `auto_fanout` + pad-entry neck-down.
- Library-first component workflow: `module(action="lookup_part" | "search" | "verify" | "install" | "generate_custom")` with JLCPCB/LCSC catalog lookup, `${KIPRJMOD}` `fp-lib-table`/`sym-lib-table` registration, IPC-7351 parametric generation (including QFN thermal pad & module overhang courtyard).
- Real KiCad `.kicad_sym` symbol embedding in `schematic_generator.py` + `pcb_nets(action="sync_from_schematic")` (`kicad-cli sch export netlist`).
- Safe Placement Solver (`snap_edges`, `optimize_orientations` with collision guard, `resolve_collisions`, `auto_place`) protecting `H*`, locked parts, and `protected_analog_tht_refs`.
- Fab presets (`jlcpcb_2layer`, `jlcpcb_4layer`, `pcbway_2layer`, `pcbway_4layer`) + `export_project(export_type="jlcpcb_bom_cpl")`.
- Opt-in RL/SFT JSONL trajectory logger (`--record-trajectory` / `KICAD_MCP_TRAJECTORY_LOG=1`) for future Qwen fine-tuning.
- Headless **`ngspice`** simulation (`schematic(action="simulate")` & `run_validations(validation_type="spice")`) using KiCad 10's bundled `ngspice.dll`/`libngspice` in an isolated subprocess (`.op` DC operating point + expected voltage assertions, `.ac` frequency sweep + `-3 dB` cutoff, `.tran` Vpp/RMS stats, plus `.kicad_sch` passive netlist conversion).

---

## Planned Next (Backlog)

### 1. Multi-Board Stacking & Cross-Board Keepout Audit
- Extend `mezzanine_modules` in `pcb_audit(check="mechanical")` with `no_copper_zones` (RF antenna / DC-DC inductor projections) and bottom-side (`B.Cu`) component Z-clearance checks across stacked boards.

### 3. Open-Source KiCad Trajectory Dataset & Qwen LoRA Fine-Tuning
- Collect verified trajectories (`state_before -> tool_call -> state_after -> reward_delta`) from open-source KiCad boards (MIT/CERN-OHL) using `--record-trajectory` to train a compact tool-calling & layout-fixing LoRA for Qwen.
