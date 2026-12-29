# OpenCode adapter (v2.0.0)

Read the repository root `AGENTS.md` and `plugin/skills/shared/WORKFLOW.md`.
Use the 15 MCP tools directly (never write ad-hoc Python S-expr scripts):
- Brownfield schematic edits: `schematic(action="read", recursive=True)` → `schematic(action="edit"|"append"|"remove")`.
- Compact verification & vision: `pcb_audit(check="all", compact=True)`, `pcb_audit(check="spatial")`, and `run_validations(validation_type="drc"|"erc")`.
- Slim routing API: `pcb_traces(action="autoroute"|"fanout"|"widen"|"diff_pair"|"via_stitch", pcb_path=..., options={...})`.
- CLI fallback: `python mcp_server/run_tool.py <tool_name> --args '{...}'` (add `--record-trajectory` for RL JSONL logging).
Do not claim ERC/DRC success without actual `kicad-cli` output.
