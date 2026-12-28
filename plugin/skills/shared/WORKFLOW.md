# Shared KiCad v1.0.0 workflow contract (15 AI-first MCP tools)

- Prefer the 15 focused MCP tools or `mcp_server/run_tool.py`; do not hand-craft KiCad S-expressions in chat.
- Take `project(action="snapshot")` before risky placement/routing edits and `project(action="rollback")` if metrics degrade.
- Check `run_validations(validation_type="locks")` and `backend_status` before writes (auto-uses Live KiCad 10 IPC when pinned to an open GUI board; otherwise lock-safe Headless staging).
- Use `calc_engineering` instead of mental math for impedance, IPC-2221 widths/ΔU, thermal vias, and HV creepage.
- Use `circuit_block` for standard subcircuits, `schematic(action="read")` before editing existing schematics, and `pcb_nets(action="sync_from_schematic", place_missing_footprints=True)` for headless F8 sync.
- Use `pcb_placement(action="place_relative")` for pin-anchored decoupling/crystals and `pcb_zones(action="add_keepout")` for RF/inductor/HV exclusions.
- Verify with `pcb_audit(check="all")` (RuleEngine), `run_validations(validation_type="drc"|"erc")`, `module(action="preflight_bom")`, and `export_project(export_type="crop_region")` before sign-off.
