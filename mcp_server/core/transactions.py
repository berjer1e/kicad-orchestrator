"""Transactional snapshot, rollback, and What-If metrics comparison for KiCad projects."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Any
import uuid

from .models import CompactPCBMetrics, SnapshotMeta

_PROJECT_EXTENSIONS = (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_dru")


class TransactionManager:
    """Manage atomic project snapshots and rollbacks under `<project_dir>/.kicad_snapshots/`."""

    def __init__(self, project_dir: str | Path) -> None:
        self.project_dir = Path(project_dir).expanduser().resolve()
        self.snap_root = self.project_dir / ".kicad_snapshots"

    def _collect_project_files(self, pcb_path: str | Path) -> list[Path]:
        pcb = Path(pcb_path).expanduser().resolve()
        stem = pcb.stem
        files: list[Path] = []
        for ext in _PROJECT_EXTENSIONS:
            cand = pcb.with_suffix(ext)
            if cand.is_file():
                files.append(cand)
        if not files and pcb.is_file():
            files.append(pcb)
        return files

    def snapshot(
        self,
        pcb_path: str | Path,
        label: str = "",
        metrics: CompactPCBMetrics | None = None,
    ) -> dict[str, Any]:
        """Save a named snapshot of the PCB and companion project files plus optional metrics."""
        pcb = Path(pcb_path).expanduser().resolve()
        if not pcb.is_file():
            return {"status": "error", "error": f"PCB file not found: {pcb}"}

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_lbl = "".join(c if c.isalnum() or c in "-_" else "_" for c in label.strip())[:32]
        snap_id = f"{ts}_{safe_lbl}_{uuid.uuid4().hex[:6]}" if safe_lbl else f"{ts}_{uuid.uuid4().hex[:6]}"
        snap_dir = self.snap_root / snap_id
        snap_dir.mkdir(parents=True, exist_ok=True)

        copied: list[str] = []
        for src in self._collect_project_files(pcb):
            shutil.copy2(src, snap_dir / src.name)
            copied.append(src.name)

        meta = SnapshotMeta(
            snapshot_id=snap_id,
            label=label.strip(),
            timestamp=datetime.now(timezone.utc).isoformat(),
            pcb_path=str(pcb),
            files=copied,
            metrics=metrics,
        )
        (snap_dir / "meta.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")
        return {
            "status": "ok",
            "snapshot_id": snap_id,
            "snapshot_dir": str(snap_dir),
            "files": copied,
            "metrics": metrics.model_dump() if metrics else None,
        }

    def list_snapshots(self) -> dict[str, Any]:
        """List available project snapshots ordered newest-first."""
        if not self.snap_root.is_dir():
            return {"status": "ok", "count": 0, "snapshots": []}
        items: list[dict[str, Any]] = []
        for entry in sorted(self.snap_root.iterdir(), reverse=True):
            meta_file = entry / "meta.json"
            if entry.is_dir() and meta_file.is_file():
                try:
                    items.append(json.loads(meta_file.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError):
                    continue
        return {"status": "ok", "count": len(items), "snapshots": items}

    def rollback(self, pcb_path: str | Path, snapshot_id: str = "") -> dict[str, Any]:
        """Restore project files from `snapshot_id` (or the latest snapshot when omitted)."""
        listing = self.list_snapshots()
        snaps = listing.get("snapshots") or []
        if not snaps:
            return {"status": "error", "error": "No snapshots found to rollback."}

        target_meta: dict[str, Any] | None = None
        if snapshot_id.strip():
            for item in snaps:
                if item.get("snapshot_id") == snapshot_id.strip():
                    target_meta = item
                    break
            if target_meta is None:
                return {"status": "error", "error": f"Snapshot '{snapshot_id}' not found."}
        else:
            target_meta = snaps[0]

        sid = str(target_meta["snapshot_id"])
        snap_dir = self.snap_root / sid
        pcb = Path(pcb_path).expanduser().resolve()
        dest_dir = pcb.parent
        restored: list[str] = []
        for fname in target_meta.get("files") or []:
            src = snap_dir / fname
            if src.is_file():
                shutil.copy2(src, dest_dir / fname)
                restored.append(fname)

        return {
            "status": "ok",
            "snapshot_id": sid,
            "restored_files": restored,
            "pcb_path": str(pcb),
        }

    @staticmethod
    def compare_metrics(before: CompactPCBMetrics, after: CompactPCBMetrics) -> dict[str, Any]:
        """Compute per-field metric delta between two snapshots (`after - before`; negative errors = improvement)."""
        b_dict = before.model_dump()
        a_dict = after.model_dump()
        deltas: dict[str, float | int | None] = {}
        for key, bval in b_dict.items():
            aval = a_dict.get(key)
            if isinstance(bval, (int, float)) and isinstance(aval, (int, float)):
                deltas[key] = round(aval - bval, 4) if isinstance(bval, float) else (aval - bval)
            else:
                deltas[key] = None
        return {"before": b_dict, "after": a_dict, "delta": deltas}
