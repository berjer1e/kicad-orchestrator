"""Pydantic v2 domain models, fab stackup presets, and typed audit/RL contracts."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Point2D(BaseModel):
    """2D board coordinate in millimeters."""

    x: float
    y: float


class BBox(BaseModel):
    """Axis-aligned 2D bounding box in millimeters."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width(self) -> float:
        return max(0.0, self.max_x - self.min_x)

    @property
    def height(self) -> float:
        return max(0.0, self.max_y - self.min_y)

    @property
    def center(self) -> Point2D:
        return Point2D(x=(self.min_x + self.max_x) * 0.5, y=(self.min_y + self.max_y) * 0.5)


class StackupLayer(BaseModel):
    """Single copper or dielectric layer inside a fab PCB stackup."""

    name: str
    layer_type: str
    thickness_mm: float
    material: str = "FR4"
    epsilon_r: float = 4.5
    loss_tangent: float = 0.02


class StackupSpec(BaseModel):
    """Fabrication stackup specification used for KiCad project setup and impedance calculations."""

    name: str
    layers: int
    board_thickness_mm: float = 1.6
    outer_copper_mm: float = 0.035
    inner_copper_mm: float = 0.0175
    prepreg_thickness_mm: float = 0.2104
    prepreg_er: float = 4.05
    core_thickness_mm: float = 1.065
    core_er: float = 4.6
    loss_tangent: float = 0.02
    dielectric_constraints: bool = True
    copper_finish: str = "ENIG"


STACKUP_PRESETS: dict[str, StackupSpec] = {
    "jlcpcb_2layer": StackupSpec(
        name="jlcpcb_2layer",
        layers=2,
        board_thickness_mm=1.6,
        outer_copper_mm=0.035,
        inner_copper_mm=0.0,
        prepreg_thickness_mm=1.51,
        prepreg_er=4.5,
        core_thickness_mm=1.51,
        core_er=4.5,
        dielectric_constraints=False,
        copper_finish="HASL lead free",
    ),
    "jlcpcb_4layer_7628": StackupSpec(
        name="jlcpcb_4layer_7628",
        layers=4,
        board_thickness_mm=1.6,
        outer_copper_mm=0.035,
        inner_copper_mm=0.0175,
        prepreg_thickness_mm=0.2104,
        prepreg_er=4.4,
        core_thickness_mm=1.065,
        core_er=4.6,
        dielectric_constraints=True,
        copper_finish="ENIG",
    ),
    "jlcpcb_4layer_3313": StackupSpec(
        name="jlcpcb_4layer_3313",
        layers=4,
        board_thickness_mm=1.6,
        outer_copper_mm=0.035,
        inner_copper_mm=0.0175,
        prepreg_thickness_mm=0.0994,
        prepreg_er=4.05,
        core_thickness_mm=1.265,
        core_er=4.6,
        dielectric_constraints=True,
        copper_finish="ENIG",
    ),
    "jlcpcb_6layer": StackupSpec(
        name="jlcpcb_6layer",
        layers=6,
        board_thickness_mm=1.6,
        outer_copper_mm=0.035,
        inner_copper_mm=0.0175,
        prepreg_thickness_mm=0.108,
        prepreg_er=4.05,
        core_thickness_mm=0.55,
        core_er=4.6,
        dielectric_constraints=True,
        copper_finish="ENIG",
    ),
    "pcbway_2layer": StackupSpec(
        name="pcbway_2layer",
        layers=2,
        board_thickness_mm=1.6,
        outer_copper_mm=0.035,
        inner_copper_mm=0.0,
        prepreg_thickness_mm=1.51,
        prepreg_er=4.5,
        core_thickness_mm=1.51,
        core_er=4.5,
        dielectric_constraints=False,
        copper_finish="HASL lead free",
    ),
    "pcbway_4layer": StackupSpec(
        name="pcbway_4layer",
        layers=4,
        board_thickness_mm=1.6,
        outer_copper_mm=0.035,
        inner_copper_mm=0.0175,
        prepreg_thickness_mm=0.20,
        prepreg_er=4.2,
        core_thickness_mm=1.08,
        core_er=4.5,
        dielectric_constraints=True,
        copper_finish="ENIG",
    ),
}


class AuditSeverity(str, Enum):
    """Severity level for engineering audit findings."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class NextAction(BaseModel):
    """Actionable tool invocation suggested by the rule engine."""

    tool: str
    action: str
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str


class AuditFinding(BaseModel):
    """Single structured finding produced by an engineering audit rule."""

    rule_id: str
    severity: AuditSeverity = AuditSeverity.ERROR
    message: str
    net: str | None = None
    reference: str | None = None
    location: Point2D | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    suggested_action: NextAction | None = None


class PowerNetAudit(BaseModel):
    """Canonical IPC-2221 power rail audit schema shared across inspector, server, and dataset collectors."""

    net: str
    current_a: float
    ipc_min_width_mm: float
    allowed_neckdown_width_mm: float
    total_length_mm: float
    estimated_path_resistance_ohm: float
    voltage_drop_v: float
    power_loss_mw: float
    has_copper_zone: bool
    undersized_count: int
    voltage_drop_exceeded: bool

    @property
    def width_passed(self) -> bool:
        return self.undersized_count == 0

    @property
    def voltage_drop_passed(self) -> bool:
        return not self.voltage_drop_exceeded


class CompactPCBMetrics(BaseModel):
    """Unified scalar metric vector for transaction comparisons and RL/GRPO rewards."""

    unrouted_pads: int = 0
    zone_only_pads: int = 0
    courtyard_collisions: int = 0
    edge_interfaces_failed: int = 0
    undersized_segments: int = 0
    voltage_drop_violations: int = 0
    critical_net_violations: int = 0
    keepout_violations: int = 0
    return_path_violations: int = 0
    diff_pair_skew_violations: int = 0
    drc_errors: int | None = None
    erc_errors: int | None = None
    ratsnest_hpwl_mm: float = 0.0


class RuleEngineReport(BaseModel):
    """Structured output returned by `RuleEngine.evaluate`."""

    status: str = "ok"
    passed: bool
    findings: list[AuditFinding] = Field(default_factory=list)
    next_actions: list[NextAction] = Field(default_factory=list)
    metrics: CompactPCBMetrics = Field(default_factory=CompactPCBMetrics)
    summary: dict[str, Any] = Field(default_factory=dict)


class BackendStatus(BaseModel):
    """Runtime status of the dual Headless / Live KiCad 10 IPC backend."""

    requested_mode: str = "auto"
    active_backend: str = "headless"
    kipy_installed: bool = False
    gui_connected: bool = False
    session_pinned_ipc: bool = False
    open_documents: list[str] = Field(default_factory=list)
    kicad_ipc_version: str | None = None
    note: str = ""


class SnapshotMeta(BaseModel):
    """Metadata stored for each transactional snapshot."""

    snapshot_id: str
    label: str = ""
    timestamp: str
    pcb_path: str
    files: list[str] = Field(default_factory=list)
    metrics: CompactPCBMetrics | None = None
