# Client adapters

The KiCad MCP runtime (**v2.0.0, 15 AI-first tools, Zero-Python brownfield CRUD, 2D Vector Spatial Vision, Dual Headless + Live KiCad 10 IPC backend, RL trajectory logging**) is shared. These small files teach different hosts how to load the same repository contract without duplicating tool logic:

- `adapters/antigravity/` — install or reference the plugin Skills, including `swarm`.
- `adapters/opencode/AGENTS.md` — copy or symlink to the workspace root (compatible with Qwen/OpenCode MCP slim 14-param `pcb_traces` schema).
- `adapters/claude-code/CLAUDE.md` — include from the project instructions.
- `adapters/codex/AGENTS.md` — copy or symlink to the workspace root.

If a host does not support native workers (or for any single-board project), use the deterministic workflow in `AGENTS.md` and `plugin/skills/shared/WORKFLOW.md`.
Run `kicad-mcp-setup --client <name>` to generate portable MCP config snippets.
