# KiCad Orchestrator Roadmap

## Completed (`v1.0.0`)
- **Clean Typed Core Architecture (`mcp_server/core/`):** Pydantic v2 models (`models.py`), unified lossless S-expr AST & `.kicad_sym` merger (`sexpr.py`), Dual Backend `PCBBackend` Protocol (`HeadlessFileBackend` + session-pinned live `KiCadIPCBackend` via `kipy`), `TransactionManager` (`snapshot`/`rollback`/`compare`), and pluggable `RuleEngine` unifying `pcb_audit` and anti-reward-hacking RL rewards.
- **15 Focused AI-First MCP Tools:** `project`, `module`, `schematic`, `circuit_block`, `spice_sim`, `pcb_layout`, `pcb_placement`, `pcb_zones`, `pcb_nets`, `pcb_traces`, `calc_engineering`, `pcb_audit`, `run_electrical_pipeline`, `run_validations`, `export_project`.
- **Full End-to-End Hardware Engineering:**
  - 2/4/6-layer projects with real fab stackups (`jlcpcb_4layer_7628`, `jlcpcb_4layer_3313`, `jlcpcb_6layer`, `pcbway_4layer`).
  - `schematic` CRUD (`read`, `power`/`PWR_FLAG`, `no_connect`, multi-`unit`, `LCSC`/`MPN`, hierarchical `add_subsheet`).
  - True headless F8 `pcb_nets(action="sync_from_schematic", place_missing_footprints=True)` + `LCSC`/`MPN` propagation + `DiffPair_90`/`DiffPair_100`/`RF_50` netclasses.
  - 7 verified parametric `circuit_block` macros (`usb_c_power_esd`, `buck_dcdc`, `ldo_reg`, `mcu_min_system`, `i2c_pullups`, `rs485_transceiver`, `reverse_polarity_pmos`).
  - Deterministic `calc_engineering` (Hammerstad-Jensen impedance, IPC-2221 current/ΔU, thermal via arrays, IEC 62368 HV creepage, decoupling PDN).
  - Polygon board outlines & internal cutouts/slots, `keepout` rule areas, copper zone `priority`/`solid`/`island_removal`, `place_relative` & `place_cluster`, `via_stitch` (GND grid/perimeter + QFN thermal vias), `route_diff_pair`, power-plane-safe Specctra Freerouting.
  - Pure-Python EasyEDA/LCSC importer (`install_lcsc`) + JLCPCB `preflight_bom` (Basic vs Extended fee audit).
  - Complete KiCad 10.0.8 CLI export suite (`gerbers`, `drill`, `pos`, `bom`, `jlcpcb_bom_cpl`, `ipc2581`, `odb`, `step`, `glb`, `dxf`, `pcb_svg`, `sch_svg`, `sch_pdf`, `3d`, `crop_region`, `jobset`, `stats`).
- **Audited Bug Fixes:** symbol library merge in `library_manager.py`, unified `RuleEngine` keys in `server.py`/`collect_clean_boards.py`, `+3V3`/`1V8`/`VDDA` decoupling & `critical_violations` in `pcb_inspector.py`, `power` planes in `specctra_bridge.py`, `saved_path` in `electrical_editor.py`, angle/text mirroring in `_flip_footprint_block`.

---

## Next Focus
- Collect verified open-source KiCad trajectories (`collect_clean_boards.py` + `trajectory_logger.py`) and fine-tune Qwen3/Qwen4 LoRA (SFT + GRPO) on the frozen v1.0.0 15-tool schema.
- When KiCad 11 ships Schematic IPC API (`kipy.schematic_types`), extend `KiCadIPCBackend` with live schematic sync.
