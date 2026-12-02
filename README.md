# KiCad Orchestrator — Cross-Platform KiCad 9/10 MCP Server & Hardware Design Suite

![CI](https://github.com/berjer1e/kicad-orchestrator/actions/workflows/ci.yml/badge.svg)
![KiCad 9/10](https://img.shields.io/badge/KiCad-9%20%7C%2010-314cb0?style=for-the-badge)
![MCP Tools](https://img.shields.io/badge/MCP%20Tools-10-059669?style=for-the-badge)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab?style=for-the-badge)
![License: AGPL v3](https://img.shields.io/badge/License-AGPLv3-blue?style=for-the-badge)

> [!IMPORTANT]
> **100% AI-Generated Hardware Design & Verification Suite.** Always review exported Gerbers, drill maps, 3D renders, and KiCad ERC/DRC reports before sending boards to fabrication.

## Key Capabilities

- **10 Unified CRUD/Workflow MCP Tools** (`mcp_server/server.py`) — compact JSON schemas (`mcp_server/schemas/*.json`), zero `pcbnew` SWIG/wxWidgets hangs, and lock-safe staging when KiCad GUI holds `~*.lck`.
- **Pure-Python Specctra `.dsn`/`.ses` Bridge** (`mcp_server/specctra_bridge.py`) — drives `Freerouting` headlessly across Windows, macOS, and Linux, caps pad-entry widths inside `2.54 mm` headers / fine-pitch footprints, and widens open-board power trunks with neighbor-clearance protection (plus built-in A* fallback).
- **2-Layer & 4-Layer PCB Stackups** — `project(action="create", layers=2|4)`, `jlcpcb_4layer` netclass preset, custom `.kicad_dru` rules, and `pcb_traces(action="fanout")` for SMD plane escape vias.
- **Pre-Placement Geometry & Ratsnest Quality** — `pcb_layout(action="footprint_info")` exposes courtyard+pad bounding boxes, `center_offset`, `min_pad_gap_mm`, and `"PCB edge"` direction; `anchor="center"` places parts by true center; `pcb_audit(check="ratsnest")` measures HPWL and airwire crossings before routing.
- **Hardware-Aware Audits** — IPC-2221 trace widths, voltage drop (`ΔU = I·R`), explicit `GND` routing, edge-connector orientation (`facing_sideways` / `facing_inward`), mezzanine Z-clearance, and global neighbor-aware silkscreen cleanup.

---

## Quick Start (Windows / macOS / Linux)

### 1. Prerequisites
- **Python 3.11+**
- **KiCad 9.0 or 10.0+** (`kicad-cli` on `PATH` or auto-discovered)
- *(Optional)* **Java 17+ & `freerouting.jar`** (set `FREEROUTING_JAR` or place in `mcp_server/tools/freerouting.jar`) for headless Specctra autorouting; otherwise built-in Python A* is used automatically.

### 2. Install in One Command

```bash
git clone https://github.com/berjer1e/kicad-orchestrator.git
cd kicad-orchestrator
python -m venv .venv
```

Activate the virtual environment and install:

```bash
# Linux / macOS
source .venv/bin/activate
pip install -e .

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
pip install -e .
```

### 3. Verify Environment & Generate Client Config

```bash
# Diagnose Python, MCP, schemas, kicad-cli, and Freerouting
kicad-mcp-doctor --json

# Print a ready-to-paste MCP config for your client
kicad-mcp-setup --client generic      # generic | antigravity | claude | cursor | codex | opencode
```

To sync MCP tool schemas or invoke any tool directly from the terminal without an MCP host:

```bash
kicad-mcp-tool --sync-schemas
kicad-mcp-tool pcb_layout --args '{"action":"read","pcb_path":"examples/calculator/Calculator.kicad_pcb"}'
kicad-mcp-tool --save-state-summary examples/calculator/Calculator.kicad_pcb examples/calculator/output/state_summary.json
```

---

## 10 Consolidated MCP Tools

| Tool | Actions / Modes | Purpose |
| :--- | :--- | :--- |
| `project` | `create` (`layers=2\|4`), `parse_bom`, `decisions` (`check`/`load`/`save`) | Create 2/4-layer KiCad projects, parse BOM specs, and persist Design QA Gate answers. |
| `module` | `list`, `generate` (`footprint`/`symbol`/`both`) | Generate parametric KiCad `.kicad_mod` / `.kicad_sym` modules (`Mini360`, `Mini560`, `MT3608`, `TP4056_HW373`). |
| `schematic` | `create`, `append`, `remove` | Generate embedded-symbol `.kicad_sch` files on a `2.54 mm` grid with auto-tiling (`A4`/`A3`) and outward stubs. |
| `pcb_layout` | `read`, `footprint_info`, `add`, `update`, `remove` | Inspect `.kicad_mod` geometry, place with `anchor="center"`, edit outlines/zones/graphics, and run global silkscreen cleanup. |
| `pcb_nets` | `create_manifest`, `declare`, `assign`, `apply`, `set_netclasses` | Manage netlists, pad net assignments, NetClass presets (`standard_2layer`, `dense_smd`, `high_current`, `jlcpcb_4layer`), and `.kicad_dru` custom rules. |
| `pcb_traces` | `edit`, `fanout`, `widen`, `autoroute`, `refill_zones` | Edit segments/vias/buses, fan out 4-layer power vias, widen trunks safely, run pure-Python Freerouting / A*, and refill zones. |
| `pcb_audit` | `all`, `ratsnest`, `unrouted`, `traces`, `mechanical` | Run pre-routing HPWL/crossing audits, unrouted pad checks, IPC-2221 trace/ΔU analysis, and mechanical/edge-connector fit audits. |
| `run_electrical_pipeline` | deterministic single-call pipeline | Run lock check → netlist → GND zone → routing → inspection → optional DRC in one call. |
| `run_validations` | `drc`, `erc`, `footprint`, `symbol`, `locks`, `version` | Run native `kicad-cli` ERC/DRC (with `compact=True` / `errors_only=True`), SVG checks, and `.lck` detection. |
| `export_project` | `gerbers`, `drill`, `step`, `sch_pdf`, `pcb_svg`, `3d` | Export fabrication and visual review packages with automatic lock-safe zone refill. |

---

## Showcase: Calculator Reference Project (`examples/calculator/`)

| 3D Top View (`calculator_top.png`) | Multi-Layer SVG Preview (`calculator_preview.svg`) |
| :---: | :---: |
| ![Calculator 3D Top Render](./examples/calculator/output/calculator_top.png) | ![Calculator PCB SVG Preview](./examples/calculator/output/calculator_preview.svg) |

---

## Capabilities vs External Requirements (Honest Matrix)

| Workflow | Pure-Python Offline (No KiCad) | Requires `kicad-cli` (9/10) | Optional Java + `freerouting.jar` |
| :--- | :---: | :---: | :---: |
| Project / schematic / footprint / symbol generation | ✅ | — | — |
| `footprint_info`, `anchor="center"`, layout/trace edits (`dry_run` diff + `.bak` atomic write) | ✅ | — | — |
| `ratsnest`, `unrouted`, IPC-2221 `traces`, `mechanical` & silkscreen audits, `state_summary.json` (`v1.0.0`) | ✅ | — | — |
| Built-in A* autorouter & 4-layer `fanout` | ✅ | — | — |
| Specctra `.dsn`/`.ses` Freerouting autorouting | — | — | ✅ *(auto-falls back to A\*)* |
| Native ERC, schematic-parity DRC, copper zone refill, Gerber/Drill/STEP/SVG/PDF/3D exports | — | ✅ | — |

---

## Testing & Cross-OS CI

Run the full unit and edge-case test suite with Python's built-in `unittest` (zero external test dependencies required):

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

GitHub Actions (`.github/workflows/ci.yml`) continuously validates:
- **OS Matrix:** `ubuntu-latest`, `windows-latest`, `macos-latest` × **Python `3.11`, `3.12`, `3.13`**
- **KiCad Integration Matrix:** real `kicad-cli` ERC/DRC/export checks on official `kicad/kicad:9.0` and `kicad/kicad:10.0` containers
- **Package Build Check:** PEP 517 `sdist` + `wheel` verification

---

## Host Adapters & Skills

Client-specific instructions live in [`AGENTS.md`](./AGENTS.md), [`plugin/`](./plugin/), and [`adapters/`](./adapters/) (`antigravity`, `claude-code`, `codex`, `opencode`).

## License

- **`mcp_server/` (MCP Engine & Tools):** Licensed under the [GNU AGPLv3](./LICENSE) (commercial licensing available upon request).
- **`plugin/` & `adapters/` (Agent Skills & Prompts):** Available under the [MIT License](./plugin/LICENSE).
- Last full-repository MIT snapshot is tagged as `v0.6.0-mit` — Copyright (c) 2026 berjer1e.
