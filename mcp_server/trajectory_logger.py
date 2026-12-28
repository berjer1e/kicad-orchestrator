"""Opt-in JSONL trajectory logger (`state_before -> tool_call -> state_after -> reward_delta`) backed by RuleEngine."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from core.rule_engine import collect_compact_metrics, compute_reward_delta as _rule_reward_delta
except ImportError:
    from .core.rule_engine import collect_compact_metrics, compute_reward_delta as _rule_reward_delta


def is_trajectory_recording_enabled(explicit_flag: bool = False) -> bool:
    """Return True when trajectory logging is explicitly enabled via flag or `KICAD_MCP_TRAJECTORY_LOG=1`."""
    if explicit_flag:
        return True
    return os.environ.get("KICAD_MCP_TRAJECTORY_LOG", "").strip().lower() in ("1", "true", "yes", "on")


def collect_compact_pcb_metrics(
    pcb_path: str,
    include_drc: bool = False,
    cli: Any | None = None,
) -> dict[str, Any] | None:
    """Collect a unified scalar metric vector (including power, critical nets, keepouts, return paths, and optional DRC)."""
    metrics = collect_compact_metrics(pcb_path, include_drc=include_drc, cli=cli)
    return metrics.model_dump() if metrics is not None else None


def compute_reward_delta(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> float:
    """Compute anti-reward-hacking scalar RL reward delta (positive = genuine engineering improvement)."""
    return _rule_reward_delta(before, after)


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
