# KiCad Orchestrator Agent Contract (v2.0.0)

This repository has two layers:

- `mcp_server/` is the client-independent KiCad 10 runtime (15 focused MCP tools, Dual Headless + Live IPC backend, RL trajectory logger).
- `plugin/skills/` is the prompt/orchestration layer for hosts that support Skills or Swarm.

## Zero-Python & Engineering Rules

1. **Zero ad-hoc S-expr Python scripts:** Never write custom Python regex/S-expr scripts to patch `.kicad_sch` or `.kicad_pcb`. Use the 15 MCP tools (`schematic(action="edit"|"append"|"remove")`, `pcb_layout(outline_spec=..., mouse_bites=...)`, `pcb_placement`, `pcb_zones`, `pcb_nets`, `pcb_traces(..., options={...})`) or `mcp_server/run_tool.py`.
2. **Compact context & spatial vision:** Use `pcb_audit(check="all", compact=True)` and `pcb_audit(check="spatial")` (2D ASCII/vector digest) + `export_project(export_type="crop_region", grid_mm=2.0, drc_markers=...)` instead of dumping full JSON reports.
3. **Iterative `Place ↔ Route` loop (`<= 5` iterations):** `project(action="snapshot")` → `pcb_placement` → `pcb_traces(action="autoroute")` (route-first on 4+L) → `run_validations(validation_type="drc")` + `pcb_audit(check="all", compact=True)` → fix or `project(action="rollback")`.
4. **Locks & RL trajectories:** `~*.kicad_pro.lck` does not block headless `.kicad_pcb`/`.kicad_sch` writes. Set `KICAD_MCP_TRAJECTORY_LOG=1` (or `--record-trajectory`) to log `(state_before -> tool_call -> state_after -> reward_delta)` JSONL with real DRC error counts (`KICAD_MCP_TRAJECTORY_DRC=1`).

## Host modes

1. **Single-board deterministic workflow (default):** call the 15 MCP tools directly (`plugin/skills/shared/WORKFLOW.md`). Never spawn a multi-agent swarm over one shared `.kicad_pcb`.
2. **Multi-board native swarm:** load `plugin/skills/swarm/SKILL.md` only when sharding across multiple independent boards.
3. **Validation:** run `python mcp_server/doctor.py --json` before diagnosing tool failures.
