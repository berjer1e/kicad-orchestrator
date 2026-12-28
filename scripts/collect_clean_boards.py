"""Collect, validate, and annotate clean open-source KiCad boards with engineering features for SFT/RL datasets."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
_MCP_DIR = _REPO_ROOT / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import pcb_inspector  # noqa: E402
from cli_wrapper import KiCadCLI  # noqa: E402

DEFAULT_OPEN_HARDWARE_REPOS: tuple[str, ...] = (
    "https://github.com/OLIMEX/STM32-H405.git",
    "https://github.com/OLIMEX/ESP32-POE.git",
    "https://github.com/WeActStudio/WeActStudio.MiniSTM32H7xx.git",
    "https://github.com/WeActStudio/WeActStudio.BlackPill.git",
    "https://github.com/sparkfun/SparkFun_USB-C_Breakout.git",
    "https://github.com/sparkfun/Qwiic_KX13X_Accelerometer.git",
    "https://github.com/adafruit/Adafruit-PCM5102-I2S-DAC-Breakout-PCB.git",
    "https://github.com/UnexpectedMaker/esp32s3-tiny-s3.git",
    "https://github.com/electro-smith/DaisySeed.git",
    "https://github.com/r-pv/rSTM32F030C8T6_ProMiniPlus.git",
)


def _find_nearest_readme(start_dir: Path, stop_dir: Path) -> str:
    """Return the first 3000 chars of the nearest README file walking up to `stop_dir`."""
    cur = start_dir.resolve()
    stop = stop_dir.resolve()
    while True:
        for name in ("README.md", "readme.md", "README.txt", "README"):
            cand = cur / name
            if cand.is_file():
                text = cand.read_text(encoding="utf-8", errors="replace").strip()
                return re.sub(r"\s+", " ", text)[:3000]
        if cur == stop or cur.parent == cur:
            break
        cur = cur.parent
    return ""


def _extract_engineering_features(
    layout: dict[str, Any],
    unrouted: dict[str, Any],
    traces: dict[str, Any],
    mech: dict[str, Any],
) -> dict[str, Any]:
    """Extract structured PCB engineering features (stackup, power, protection, critical nets, 2.5D/edge)."""
    fps = layout.get("footprints") or []
    refs = [str(fp.get("reference", "")) for fp in fps]
    vals = [str(fp.get("value", "")) for fp in fps]
    blob = " ".join(refs + vals).upper()

    power_rails = [
        {
            "net": r.get("net"),
            "ipc_min_width_mm": r.get("ipc_min_width_mm"),
            "voltage_drop_v": r.get("voltage_drop_v"),
            "width_passed": r.get("width_passed", True),
            "voltage_drop_passed": r.get("voltage_drop_passed", True),
        }
        for r in (traces.get("power_net_analysis") or [])
    ]
    crit = traces.get("critical_nets") or {}
    mez = (mech.get("mezzanine_and_standoff_audit") or {}).get("mezzanine_25d") or {}
    edge_items = mech.get("edge_interface_orientation_audit") or []
    mt = layout.get("mounting_technology") or {}

    try:
        from core.rule_engine import audit_diff_pairs, audit_keepout_violations, audit_return_paths
        _, tree = pcb_inspector._parse_pcb_file(layout["pcb_path"])
        nmap = pcb_inspector._extract_net_map(tree)
        segs = pcb_inspector._extract_segments(tree, nmap)
        vias = pcb_inspector._extract_vias(tree, nmap)
        zones = pcb_inspector._extract_zones(tree, nmap)
        ko_info = audit_keepout_violations(tree, segs, vias)
        rp_info = audit_return_paths(tree, segs, zones)
        dp_info = audit_diff_pairs(segs)
    except Exception:
        ko_info, rp_info, dp_info = {}, {}, {}

    return {
        "layers": layout.get("layer_count", 2),
        "copper_layers": layout.get("copper_layers", ["F.Cu", "B.Cu"]),
        "board_size_mm": layout.get("board_size_mm"),
        "footprint_count": len(fps),
        "smd_count": mt.get("smd_count", 0),
        "tht_count": mt.get("tht_count", 0),
        "protected_analog_tht_refs": mt.get("protected_analog_tht_refs", []),
        "power_rails": power_rails,
        "has_usb": "USB" in blob or any("USB" in str(r.get("net", "")).upper() for r in power_rails),
        "has_protection_fuse_tvs": any(r.upper().startswith(("F", "TVS", "ESD")) for r in refs),
        "has_inductor_switching": any(r.upper().startswith("L") for r in refs),
        "has_crystal": bool(crit.get("crystal_nets")),
        "decoupling_cap_count": len(crit.get("decoupling_capacitors") or []),
        "i2c_or_clock_nets": len(crit.get("i2c_and_clock_nets") or []),
        "keepout_zone_count": int(ko_info.get("keepout_count", 0)),
        "diff_pair_count": int(dp_info.get("pair_count", 0)),
        "return_path_violations": int(rp_info.get("violation_count", 0)),
        "edge_interfaces": [
            {"reference": e.get("reference"), "edge": e.get("nearest_edge"), "passed": e.get("passed")}
            for e in edge_items
        ],
        "mezzanine_modules": mez.get("module_count", 0),
        "mounting_holes": len((mech.get("display_and_mounting_audit") or {}).get("mounting_holes") or []),
        "unrouted_pads": unrouted.get("completely_unrouted_count", 0),
        "courtyard_collisions": len(mech.get("courtyard_collisions") or []),
        "ratsnest_hpwl_mm": round(float(pcb_inspector.analyze_ratsnest(layout["pcb_path"]).get("total_hpwl_mm", 0.0)), 2),
    }


def _build_engineering_prompt(project_name: str, readme: str, feat: dict[str, Any]) -> str:
    """Build a concise, engineering-rich natural-language specification prompt for SFT/RL."""
    size = feat.get("board_size_mm") or {}
    size_str = f"{size.get('width', '?')}x{size.get('height', '?')} mm" if size else "custom size"
    rails = ", ".join(str(r["net"]) for r in (feat.get("power_rails") or []) if r.get("net")) or "GND/+3V3"
    edges = ", ".join(f"{e['reference']}@{e['edge']}" for e in (feat.get("edge_interfaces") or [])) or "none"
    lines = [
        f"Design a {feat['layers']}-layer KiCad 10 PCB '{project_name}' ({size_str}, {feat['footprint_count']} components: {feat['smd_count']} SMD, {feat['tht_count']} THT).",
        f"Power rails: {rails}. Decoupling capacitors: {feat['decoupling_cap_count']} (keep <= 8 mm from VDD).",
        f"Edge interfaces (facing outward): {edges}. Mounting holes: {feat['mounting_holes']}.",
    ]
    if feat.get("has_protection_fuse_tvs"):
        lines.append("Include input protection (fuse/TVS/ESD).")
    if feat.get("has_inductor_switching"):
        lines.append("Include switching regulator/inductor layout with tight high-di/dt loop.")
    if feat.get("mezzanine_modules"):
        lines.append(f"Support {feat['mezzanine_modules']} mezzanine module(s) with 2.5D F.Fab/Z-clearance and standoffs.")
    if readme:
        lines.append(f"Project context: {readme[:700]}")
    return " ".join(lines)


def inspect_and_collect_board(
    pcb_path: Path,
    root_dir: Path,
    *,
    run_drc: bool = False,
    cli: KiCadCLI | None = None,
    min_footprints: int = 5,
    max_unrouted: int = 0,
    max_drc_errors: int = 0,
) -> tuple[bool, dict[str, Any]]:
    """Validate one `.kicad_pcb` and return `(accepted, record_or_rejection)`."""
    sch_path = pcb_path.with_suffix(".kicad_sch")
    if not sch_path.is_file():
        return False, {"pcb_path": str(pcb_path), "reason": "missing_schematic"}

    layout = pcb_inspector.inspect_pcb_layout(str(pcb_path), compact=False)
    fp_count = len(layout.get("footprints") or [])
    if fp_count < min_footprints:
        return False, {"pcb_path": str(pcb_path), "reason": f"too_few_footprints ({fp_count})"}

    unrouted = pcb_inspector.find_unrouted_pads(str(pcb_path))
    if int(unrouted.get("completely_unrouted_count", 0)) > max_unrouted:
        return False, {
            "pcb_path": str(pcb_path),
            "reason": f"unrouted_pads={unrouted.get('completely_unrouted_count')}",
        }

    traces = pcb_inspector.analyze_pcb_traces(str(pcb_path))
    mech = pcb_inspector.check_mechanical_fit(str(pcb_path))
    drc_errors: int | None = None
    if run_drc and cli is not None:
        drc = cli.run_drc(str(pcb_path), schematic_parity=False)
        drc_errors = int((drc.get("counts") or {}).get("error", 0))
        if drc_errors > max_drc_errors:
            return False, {"pcb_path": str(pcb_path), "reason": f"drc_errors={drc_errors}"}

    feat = _extract_engineering_features(layout, unrouted, traces, mech)
    readme = _find_nearest_readme(pcb_path.parent, root_dir)
    prompt = _build_engineering_prompt(pcb_path.stem, readme, feat)

    return True, {
        "project_name": pcb_path.stem,
        "pcb_path": str(pcb_path),
        "sch_path": str(sch_path),
        "drc_errors": drc_errors,
        "prompt": prompt,
        "engineering_features": feat,
        "readme_excerpt": readme[:1000],
    }


def clone_repos(repos: list[str], dest_dir: Path) -> list[Path]:
    """Shallow-clone GitHub open-hardware repositories into `dest_dir`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    cloned: list[Path] = []
    for url in repos:
        name = Path(url.rstrip("/").removesuffix(".git")).name
        target = dest_dir / name
        if target.exists():
            cloned.append(target)
            continue
        res = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(target)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode == 0:
            cloned.append(target)
        else:
            print(f"[WARN] Failed to clone {url}: {res.stderr.strip()}", file=sys.stderr)
    return cloned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect and filter clean KiCad boards with engineering features.")
    parser.add_argument("--local-dir", help="Scan an existing directory of KiCad projects instead of cloning")
    parser.add_argument("--clone-dir", help="Directory to shallow-clone open-hardware repos into")
    parser.add_argument("--repos-file", help="Optional text file with one git repo URL per line")
    parser.add_argument("--output-jsonl", required=True, help="Destination JSONL dataset path")
    parser.add_argument("--run-drc", action="store_true", help="Run live kicad-cli DRC and reject boards with errors")
    parser.add_argument("--min-footprints", type=int, default=5)
    parser.add_argument("--max-unrouted", type=int, default=0)
    args = parser.parse_args(argv)

    scan_roots: list[Path] = []
    if args.local_dir:
        scan_roots.append(Path(args.local_dir).expanduser().resolve())
    if args.clone_dir:
        repos = list(DEFAULT_OPEN_HARDWARE_REPOS)
        if args.repos_file:
            repos = [
                ln.strip()
                for ln in Path(args.repos_file).read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
        scan_roots.extend(clone_repos(repos, Path(args.clone_dir).expanduser().resolve()))

    if not scan_roots:
        parser.error("Provide --local-dir and/or --clone-dir.")

    cli = KiCadCLI() if args.run_drc else None
    out_file = Path(args.output_jsonl).expanduser().resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    accepted = 0
    rejected = 0
    with out_file.open("w", encoding="utf-8") as f:
        for root in scan_roots:
            for pcb in sorted(root.rglob("*.kicad_pcb")):
                if any(part.startswith(".") or part == "_archive" for part in pcb.parts):
                    continue
                ok, rec = inspect_and_collect_board(
                    pcb,
                    root,
                    run_drc=args.run_drc,
                    cli=cli,
                    min_footprints=args.min_footprints,
                    max_unrouted=args.max_unrouted,
                )
                if ok:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    accepted += 1
                else:
                    rejected += 1

    print(json.dumps({"status": "ok", "accepted": accepted, "rejected": rejected, "output_jsonl": str(out_file)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
