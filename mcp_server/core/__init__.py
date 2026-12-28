"""Core typed architecture for KiCad Orchestrator: models, S-expr AST, backends, transactions, and rules."""

from __future__ import annotations

from .models import (
    AuditFinding,
    AuditSeverity,
    BackendStatus,
    BBox,
    CompactPCBMetrics,
    NextAction,
    Point2D,
    PowerNetAudit,
    RuleEngineReport,
    SnapshotMeta,
    STACKUP_PRESETS,
    StackupLayer,
    StackupSpec,
)
from .sexpr import (
    QuotedStr,
    check_sexpr_balance,
    child_nodes,
    extract_top_level_blocks,
    first_child,
    merge_kicad_symbol_lib,
    parse_sexpr,
)

__all__ = [
    "AuditFinding",
    "AuditSeverity",
    "BBox",
    "BackendStatus",
    "CompactPCBMetrics",
    "NextAction",
    "Point2D",
    "PowerNetAudit",
    "QuotedStr",
    "RuleEngineReport",
    "STACKUP_PRESETS",
    "SnapshotMeta",
    "StackupLayer",
    "StackupSpec",
    "check_sexpr_balance",
    "child_nodes",
    "extract_top_level_blocks",
    "first_child",
    "merge_kicad_symbol_lib",
    "parse_sexpr",
]
