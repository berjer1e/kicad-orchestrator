"""Opt-in JSONL trajectory logger (`state_before -> tool_call -> state_after -> reward_delta`) for RL/SFT."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import pcb_inspector
except ImportError:
    from . import pcb_inspector


def is_trajectory_recording_enabled(explicit_flag: bool = False) -> bool:
    """Return True when trajectory logging is explicitly enabled via flag or `KICAD_MCP_TRAJECTORY_LOG=1`."""
    if explicit_flag:
        return True
    return os.environ.get("KICAD_MCP_TRAJECTORY_LOG", "").strip().lower() in ("1", "true", "yes", "on")


def collect_compact_pcb_metrics(pcb_path: str) -> dict[str, Any] | None:
    """Collect a small deterministic scalar metric vector for a `.kicad_pcb` file."""
    p = Path(pcb_path).expanduser()
    if not p.is_file() or p.suffix != ".kicad_pcb":
        return None
    try:
        mech = pcb_inspector.check_mechanical_fit(str(p))
        unrouted = pcb_inspector.find_unrouted_pads(str(p))
        ratsnest = pcb_inspector.analyze_ratsnest(str(p))
    except Exception:
        return None

    edge_items = mech.get("edge_interface_orientation_audit") or []
    return {
        "unrouted_pads": int(unrouted.get("completely_unrouted_count", 0)),
        "zone_only_pads": int(unrouted.get("zone_only_count", 0)),
        "courtyard_collisions": len(mech.get("courtyard_collisions") or []),
        "edge_interfaces_failed": sum(1 for item in edge_items if not item.get("passed", True)),
        "ratsnest_hpwl_mm": round(float(ratsnest.get("total_hpwl_mm", 0.0)), 2),
    }


def compute_reward_delta(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> float:
    """Compute a deterministic scalar reward delta from before/after PCB metrics (positive = improvement)."""
    if not before or not after:
        return 0.0
    delta = 0.0
    delta += 5.0 * (before.get("courtyard_collisions", 0) - after.get("courtyard_collisions", 0))
    delta += 4.0 * (before.get("edge_interfaces_failed", 0) - after.get("edge_interfaces_failed", 0))
    delta += 3.0 * (before.get("unrouted_pads", 0) - after.get("unrouted_pads", 0))
    delta += 1.0 * (before.get("zone_only_pads", 0) - after.get("zone_only_pads", 0))
    delta += 0.02 * (before.get("ratsnest_hpwl_mm", 0.0) - after.get("ratsnest_hpwl_mm", 0.0))
    return round(delta, 4)


def append_trajectory_record(
    project_dir: str | Path,
    tool_name: str,
    args: dict[str, Any],
    result: Any,
    metrics_before: dict[str, Any] | None,
    metrics_after: dict[str, Any] | None,
    session_id: str = "default",
) -> Path:
    """Append a single compact JSONL step record under `<project_dir>/output/trajectories/<session_id>.jsonl`."""
    traj_dir = Path(project_dir).expanduser().resolve() / "output" / "trajectories"
    traj_dir.mkdir(parents=True, exist_ok=True)
    log_path = traj_dir / f"{session_id}.jsonl"

    status = result.get("status", "ok") if isinstance(result, dict) else "ok"
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tool": tool_name,
        "args": args,
        "status": status,
        "metrics_before": metrics_before,
        "metrics_after": metrics_after,
        "reward_delta": compute_reward_delta(metrics_before, metrics_after),
    }
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return log_path
