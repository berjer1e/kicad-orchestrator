# KiCad Orchestrator — Cross-Platform KiCad 9/10 MCP Server & Hardware Design Suite

![CI](https://github.com/berjer1e/kicad-orchestrator/actions/workflows/ci.yml/badge.svg)
![KiCad 9/10](https://img.shields.io/badge/KiCad-9%20%7C%2010-314cb0?style=for-the-badge)
![MCP Tools](https://img.shields.io/badge/MCP%20Tools-15-059669?style=for-the-badge)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab?style=for-the-badge)
![License: AGPL v3](https://img.shields.io/badge/License-AGPLv3-blue?style=for-the-badge)

> [!IMPORTANT]
> **100% AI-Generated Hardware Design & Verification Suite.** Always review exported Gerbers, drill maps, 3D renders, and KiCad ERC/DRC reports before sending boards to fabrication.

## Key Capabilities (v2.0.0)

- **15 AI-First MCP Tools** (`mcp_server/server.py`) — slim, LLM-friendly JSON schemas (`mcp_server/schemas/*.json`, including 14-param `pcb_traces` with `options={...}`), Dual Headless + Live KiCad 10 IPC (`kicad-python`) backend, and lock-safe staging (`~*.kicad_pro.lck` never blocks headless edits).
- **Zero-Python Brownfield Schematic & PCB CRUD** — `schematic(action="read"|"edit"|"append"|"remove")` (recursive subsheets, clean wire/label removal, `append` to existing pins, `update_properties`/`relabel_pins`/`prefix_rename`), native `mouse_bites` break-away panels & `board_only` footprints, and cross-layer THT 2.5D collision checking.
- **Full-Geometry Pure-Python Specctra `.dsn`/`.ses` Bridge** (`mcp_server/specctra_bridge.py`) — exports non-rectangular outlines, internal cutouts, rule-area keepouts, `.kicad_dru` HV clearances, and 1-pin obstacle nets to single-threaded `Freerouting` (`-mt 1 -da`), with 4L route-first autorouting + local A* escape fallback.
- **2D Vector Spatial Vision & Visual Verification** (`mcp_server/spatial_index.py`, `visual_crop.py`) — `< 1 MB` vector spatial index, on-the-fly 2-level coarse/fine rasterization, `pcb_audit(check="spatial")` ASCII/obstacle digest, and `export_project(export_type="crop_region", grid_mm=2.0, drc_markers=...)`.
- **RuleEngine Audits, SPICE, Manufacturing & RL/SFT Telemetry** — `pcb_audit(check="all", compact=True)` (IPC-2221, `ΔU ≤ 0.1 V`, solid-plane return paths, audio/USB diff pairs), JLCPCB BOM+CPL with package/bottom-side rotation correction, and automatic server-level `(state_before -> tool_call -> state_after -> reward_delta)` JSONL logging with real DRC error counts.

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

## 15 Focused MCP Tools

| Tool | Actions / Modes | Purpose |
| :--- | :--- | :--- |
| `project` | `create` (`layers=2\|4`), `parse_bom`, `decisions`, `snapshot`, `rollback`, `list_snapshots` | Create 2/4-layer KiCad projects, parse BOM specs, persist Design QA Gate answers, and manage git-like board snapshots. |
| `module` | `list`, `lookup_part`, `search`, `verify`, `install`, `generate_custom`, `preflight_bom` | Search/install JLCPCB/LCSC & EasyEDA parts, generate parametric IPC-7351/mezzanine footprints, and run supply-chain preflight. |
| `schematic` | `read`, `create`, `edit`, `append`, `remove`, `add_power`, `add_no_connect`, `add_subsheet` | Full brownfield KiCad 10 `.kicad_sch` CRUD (recursive subsheets, clean wire/label removal, in-place property/pin edits). |
| `circuit_block` | `list`, `instantiate` | Stamp verified reusable subcircuit blocks (LDO, buck, USB-C CC, crystal, op-amp, audio IO) with auto-ref prefixing. |
| `calc_engineering` | `impedance`, `trace_width`, `voltage_drop`, `thermal_vias`, `creepage`, `decoupling` | Deterministic hardware calculators (microstrip/stripline, IPC-2221, ΔU, thermal vias, IPC-2221B HV creepage). |
| `spice_sim` | `op`, `dc`, `ac`, `tran` | Headless `ngspice` analog/filter/regulator simulation with structured metrics. |
| `pcb_layout` | `read`, `footprint_info`, `add`, `update`, `remove` | Inspect `.kicad_mod` geometry, place with `anchor="center"` & `board_only`, edit outlines + `mouse_bites`, mirror bottom silkscreen, clean overlaps. |
| `pcb_placement` | `auto_place`, `place_relative`, `place_cluster`, `snap_edges`, `resolve_collisions`, `optimize_orientations`, `add_standoffs` | Pin-anchored placement, functional clustering, cross-layer THT 2.5D & cutout/keepout collision resolution. |
| `pcb_zones` | `add_zone`, `add_keepout`, `list_zones`, `remove_zone` | Manage solid copper planes, cutout-aware keepout rule areas, and priority pours. |
| `pcb_nets` | `create_manifest`, `declare`, `assign`, `apply`, `sync_from_schematic`, `set_netclasses` | Headless F8 schematic-to-PCB sync, slash-safe NetClass presets (`jlcpcb_2layer/4layer`, `pcbway_2layer/4layer`, `DiffPair_90/100`, `RF_50`), `.kicad_dru` rules. |
| `pcb_traces` | `edit`, `fanout`, `widen`, `autoroute`, `diff_pair`, `via_stitch`, `refill_zones` | Slim 14-param routing API: 4L route-first single-threaded Freerouting + A* escape, IPC-2221 `widen(nets=[...])`, length-matched diff pairs, DRU-safe via stitching. |
| `pcb_audit` | `all`, `spatial`, `ratsnest`, `unrouted`, `traces`, `mechanical`, `return_paths`, `diff_pairs` | Compact RuleEngine audits (`compact=True`), 2D ASCII/vector spatial digest (`spatial`), IPC-2221/ΔU, solid-plane return paths, and mechanical/edge checks. |
| `run_electrical_pipeline` | deterministic single-call pipeline | Run lock check → netlist → GND zone → routing → inspection → optional DRC in one call. |
| `run_validations` | `drc`, `erc`, `spice`, `footprint`, `symbol`, `locks`, `backend_status`, `version` | Run native `kicad-cli` ERC/DRC (with `compact=True` / `errors_only=True`), Live IPC status, and `.lck` detection. |
| `export_project` | `gerbers`, `drill`, `jlcpcb_bom_cpl`, `step`, `sch_pdf`, `pcb_svg`, `3d`, `crop_region` | Export fabrication packages (JLCPCB rotation-corrected CPL), 3D renders, and mm-grid + DRC-marker `crop_region` PNG/SVG. |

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
- **KiCad Integration QA:** real `kicad-cli` ERC/DRC/export checks on the official `kicad/kicad:10.0` container
- **Package Build Check:** PEP 517 `sdist` + `wheel` verification

---

## Host Adapters & Skills

Client-specific instructions live in [`AGENTS.md`](./AGENTS.md), [`plugin/`](./plugin/), and [`adapters/`](./adapters/) (`antigravity`, `claude-code`, `codex`, `opencode`).

## License

- **`mcp_server/` (MCP Engine & Tools):** Licensed under the [GNU AGPLv3](./LICENSE) (commercial licensing available upon request).
- **`plugin/` & `adapters/` (Agent Skills & Prompts):** Available under the [MIT License](./plugin/LICENSE).
- Last full-repository MIT snapshot is tagged as `v0.6.0-mit` — Copyright (c) 2026 berjer1e.
