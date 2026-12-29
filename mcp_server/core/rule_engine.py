"""Pluggable engineering RuleEngine unifying `pcb_audit` checks, `next_actions`, and RL/GRPO rewards."""

from __future__ import annotations

from collections import defaultdict
import math
import re
from pathlib import Path
from typing import Any, Protocol

from .models import (
    AuditFinding,
    AuditSeverity,
    CompactPCBMetrics,
    NextAction,
    Point2D,
    RuleEngineReport,
)

_HIGH_SPEED_TOKENS = ("CLK", "SCK", "SCLK", "MCLK", "BCLK", "USB", "D+", "D-", "DP", "DM", "ETH", "QSPI", "MIPI", "XTAL", "SWD", "CAN")
_DIFF_SUFFIX_PAIRS = (
    ("_P", "_N"),
    ("+", "-"),
    ("_DP", "_DM"),
    ("DP", "DM"),
    ("_HOT", "_COLD"),
    ("_H", "_C"),
    ("H", "L"),
)


def _point_in_polygon(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon test."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _segment_intersects_poly(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    poly: list[tuple[float, float]],
) -> bool:
    """Return True if segment endpoints or sampled interior points fall inside `poly`."""
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        px = x1 + (x2 - x1) * t
        py = y1 + (y2 - y1) * t
        if _point_in_polygon(px, py, poly):
            return True
    return False


def _extract_keepout_zones(tree: list[Any]) -> list[dict[str, Any]]:
    """Extract `(zone ... (keepout ...))` rule areas from a parsed `.kicad_pcb` tree."""
    from .sexpr import child_nodes, first_child

    keepouts: list[dict[str, Any]] = []
    for z in child_nodes(tree, "zone"):
        ko = first_child(z, "keepout")
        if ko is None:
            continue
        layers_list: list[str] = []
        lnode = first_child(z, "layer")
        if lnode and len(lnode) >= 2:
            layers_list.append(str(lnode[1]))
        lsnode = first_child(z, "layers")
        if lsnode:
            layers_list.extend(str(tok) for tok in lsnode[1:])

        flags: dict[str, bool] = {}
        for rule_key in ("tracks", "vias", "pads", "copperpour", "footprints"):
            sub = first_child(ko, rule_key)
            flags[rule_key] = bool(sub and len(sub) >= 2 and str(sub[1]).lower() == "not_allowed")

        poly_pts: list[tuple[float, float]] = []
        poly_node = first_child(z, "polygon")
        pts_node = first_child(poly_node, "pts") if poly_node else None
        if pts_node:
            for xy in child_nodes(pts_node, "xy"):
                if len(xy) >= 3:
                    poly_pts.append((float(xy[1]), float(xy[2])))
        name_node = first_child(z, "name")
        if poly_pts:
            keepouts.append({
                "name": str(name_node[1]) if (name_node and len(name_node) >= 2) else "Keepout",
                "layers": layers_list or ["F.Cu", "B.Cu"],
                "flags": flags,
                "polygon": poly_pts,
            })
    return keepouts


def _layer_matches(layer: str, zone_layers: list[str]) -> bool:
    """Check whether `layer` matches a zone's layer list (handling wildcards like `*.Cu`)."""
    for zl in zone_layers:
        if zl == layer:
            return True
        if zl in ("*.Cu", "F&B.Cu") and layer.endswith(".Cu"):
            if zl == "F&B.Cu" and layer not in ("F.Cu", "B.Cu"):
                continue
            return True
    return False


def audit_keepout_violations(tree: list[Any], segments: list[dict[str, Any]], vias: list[dict[str, Any]]) -> dict[str, Any]:
    """Check copper tracks and vias against `(zone ... (keepout ...))` rule areas."""
    keepouts = _extract_keepout_zones(tree)
    violations: list[dict[str, Any]] = []
    for ko in keepouts:
        poly = ko["polygon"]
        layers = ko["layers"]
        flags = ko["flags"]
        if flags.get("tracks"):
            for seg in segments:
                if _layer_matches(str(seg["layer"]), layers) and _segment_intersects_poly(
                    float(seg["x1"]), float(seg["y1"]), float(seg["x2"]), float(seg["y2"]), poly
                ):
                    violations.append({
                        "kind": "track_in_keepout",
                        "keepout": ko["name"],
                        "net": seg.get("net", ""),
                        "layer": seg["layer"],
                        "at": {"x": round((float(seg["x1"]) + float(seg["x2"])) * 0.5, 3), "y": round((float(seg["y1"]) + float(seg["y2"])) * 0.5, 3)},
                    })
        if flags.get("vias"):
            for via in vias:
                vx, vy = float(via["x"]), float(via["y"])
                if _point_in_polygon(vx, vy, poly):
                    violations.append({
                        "kind": "via_in_keepout",
                        "keepout": ko["name"],
                        "net": via.get("net", ""),
                        "at": {"x": round(vx, 3), "y": round(vy, 3)},
                    })
    return {
        "keepout_count": len(keepouts),
        "violation_count": len(violations),
        "violations": violations[:30],
        "passed": len(violations) == 0,
    }


def audit_return_paths(
    tree: list[Any],
    segments: list[dict[str, Any]],
    zones: list[dict[str, Any]],
) -> dict[str, Any]:
    """Check high-speed/clock tracks for crossings over keepouts or missing reference planes."""
    keepouts = _extract_keepout_zones(tree)
    layers_node = next((n for n in tree[1:] if isinstance(n, list) and n and n[0] == "layers"), [])
    copper_layers = [
        str(item[1])
        for item in layers_node[1:]
        if isinstance(item, list) and len(item) >= 3 and str(item[1]).endswith(".Cu")
    ]
    ref_plane_tokens = ("GND", "VSS", "+3V3", "+3.3V", "+5V", "VCC", "VDD", "P_GND", "P_5V")
    ref_zone_layers: set[str] = set()
    for z in zones:
        if any(tok in str(z.get("net", "")).upper() for tok in ref_plane_tokens):
            z_layers = z.get("layers") or [l.strip() for l in str(z.get("layer", "")).split(",") if l.strip()]
            ref_zone_layers.update(str(l) for l in z_layers)
    adjacent_ref = {
        "F.Cu": (copper_layers[1] if len(copper_layers) >= 4 else "B.Cu"),
        "B.Cu": (copper_layers[-2] if len(copper_layers) >= 4 else "F.Cu"),
    }

    issues: list[dict[str, Any]] = []
    checked_nets: set[str] = set()
    for seg in segments:
        net = str(seg.get("net", ""))
        upper = net.upper()
        if not net or not any(tok in upper for tok in _HIGH_SPEED_TOKENS):
            continue
        checked_nets.add(net)
        lyr = str(seg.get("layer", ""))
        ref_lyr = adjacent_ref.get(lyr)
        if ref_lyr and ref_lyr not in ref_zone_layers and len(copper_layers) >= 4:
            issues.append({
                "kind": "missing_adjacent_ref_plane",
                "net": net,
                "layer": lyr,
                "expected_ref_layer": ref_lyr,
                "at": {"x": round(float(seg["x1"]), 3), "y": round(float(seg["y1"]), 3)},
            })
        for ko in keepouts:
            if ko["flags"].get("copperpour") and ref_lyr and _layer_matches(ref_lyr, ko["layers"]):
                if _segment_intersects_poly(float(seg["x1"]), float(seg["y1"]), float(seg["x2"]), float(seg["y2"]), ko["polygon"]):
                    issues.append({
                        "kind": "signal_crosses_plane_keepout",
                        "net": net,
                        "layer": lyr,
                        "keepout": ko["name"],
                        "at": {"x": round((float(seg["x1"]) + float(seg["x2"])) * 0.5, 3), "y": round((float(seg["y1"]) + float(seg["y2"])) * 0.5, 3)},
                    })
    # Deduplicate per (kind, net) to keep response compact
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for iss in issues:
        key = (iss["kind"], iss["net"], str(iss.get("keepout", iss.get("expected_ref_layer", ""))))
        if key not in seen:
            seen.add(key)
            deduped.append(iss)
    return {
        "checked_high_speed_nets": sorted(checked_nets),
        "violation_count": len(deduped),
        "violations": deduped[:25],
        "passed": len(deduped) == 0,
    }


def audit_diff_pairs(segments: list[dict[str, Any]], max_skew_mm: float = 0.5) -> dict[str, Any]:
    """Auto-detect differential net pairs and check intra-pair trace length skew."""
    net_len: dict[str, float] = defaultdict(float)
    for seg in segments:
        net = str(seg.get("net", "")).strip()
        if net:
            net_len[net] += float(seg.get("length_mm", 0.0))

    pairs_found: list[dict[str, Any]] = []
    seen_bases: set[tuple[str, str]] = set()
    net_names = sorted(net_len)
    net_set = set(net_names)

    for net in net_names:
        upper = net.upper()
        for pos_suf, neg_suf in _DIFF_SUFFIX_PAIRS:
            if upper.endswith(pos_suf) and len(net) > len(pos_suf):
                base = net[: -len(pos_suf)]
                mate_candidates = [base + neg_suf, base + neg_suf.lower()]
                mate = next((c for c in mate_candidates if c in net_set and c != net), None)
                if mate:
                    key = (min(net, mate), max(net, mate))
                    if key in seen_bases:
                        continue
                    seen_bases.add(key)
                    lp, ln = round(net_len[net], 3), round(net_len[mate], 3)
                    skew = round(abs(lp - ln), 3)
                    pairs_found.append({
                        "net_p": net,
                        "net_n": mate,
                        "length_p_mm": lp,
                        "length_n_mm": ln,
                        "skew_mm": skew,
                        "max_skew_mm": max_skew_mm,
                        "passed": skew <= max_skew_mm,
                    })
                    break
    failed = [p for p in pairs_found if not p["passed"]]
    return {
        "pair_count": len(pairs_found),
        "failed_count": len(failed),
        "pairs": pairs_found,
        "passed": len(failed) == 0,
    }


class AuditRule(Protocol):
    """Pluggable PCB audit rule interface."""

    rule_id: str

    def evaluate(self, ctx: dict[str, Any]) -> tuple[list[AuditFinding], list[NextAction]]: ...


class RuleEngine:
    """Unified PCB audit rule engine driving `pcb_audit` and `trajectory_logger` rewards."""

    @staticmethod
    def evaluate(
        pcb_path: str,
        *,
        net_filter: str | None = None,
        tolerance_mm: float = 0.05,
        net_currents_a: dict[str, float] | None = None,
        copper_oz: float = 1.0,
        max_temp_rise_c: float = 10.0,
        max_voltage_drop_v: float = 0.1,
        neckdown_max_length_mm: float = 3.0,
        min_clearance_mm: float = 0.5,
        connector_clearance_mm: float = 2.0,
        standoff_keepout_dia_mm: float = 6.5,
        standoff_height_mm: float = 10.0,
        mezzanine_modules: list[dict[str, Any]] | None = None,
        max_diff_skew_mm: float = 0.5,
        compact: bool = True,
    ) -> dict[str, Any]:
        """Run all engineering rules once and return unified findings, next_actions, metrics, and sub-reports."""
        try:
            import pcb_inspector
        except ImportError:
            from .. import pcb_inspector

        resolved, tree = pcb_inspector._parse_pcb_file(pcb_path)
        net_map = pcb_inspector._extract_net_map(tree)
        segments = pcb_inspector._extract_segments(tree, net_map)
        vias = pcb_inspector._extract_vias(tree, net_map)
        zones = pcb_inspector._extract_zones(tree, net_map)

        ratsnest = pcb_inspector.analyze_ratsnest(pcb_path=str(resolved))
        unrouted = pcb_inspector.find_unrouted_pads(
            pcb_path=str(resolved),
            net_filter=net_filter,
            tolerance_mm=tolerance_mm,
        )
        traces = pcb_inspector.analyze_pcb_traces(
            pcb_path=str(resolved),
            net_currents_a=net_currents_a,
            copper_oz=copper_oz,
            max_temp_rise_c=max_temp_rise_c,
            max_voltage_drop_v=max_voltage_drop_v,
            neckdown_max_length_mm=neckdown_max_length_mm,
        )
        mech = pcb_inspector.check_mechanical_fit(
            pcb_path=str(resolved),
            min_clearance_mm=min_clearance_mm,
            connector_clearance_mm=connector_clearance_mm,
            standoff_keepout_dia_mm=standoff_keepout_dia_mm,
            standoff_height_mm=standoff_height_mm,
            mezzanine_modules=mezzanine_modules,
        )
        keepouts = audit_keepout_violations(tree, segments, vias)
        return_paths = audit_return_paths(tree, segments, zones)
        diff_pairs = audit_diff_pairs(segments, max_skew_mm=max_diff_skew_mm)

        findings: list[AuditFinding] = []
        next_actions: list[NextAction] = []

        unrouted_counts = unrouted.get("counts") or {}
        unrouted_cnt = int(unrouted_counts.get("completely_unrouted_count", unrouted.get("completely_unrouted_count", 0)))
        zone_only_cnt = int(unrouted_counts.get("zone_only_count", unrouted.get("zone_only_count", 0)))

        if unrouted_cnt > 0:
            act = NextAction(
                tool="pcb_traces",
                action="autoroute",
                args={"router": "auto", "auto_fanout": True},
                reason=f"{unrouted_cnt} completely unrouted pad(s).",
            )
            next_actions.append(act)
            findings.append(AuditFinding(rule_id="unrouted_pads", severity=AuditSeverity.ERROR, message=act.reason, suggested_action=act))

        if zone_only_cnt > 0:
            act = NextAction(
                tool="pcb_zones",
                action="refill",
                reason=f"{zone_only_cnt} zone-only pad(s) need copper pour refill.",
            )
            next_actions.append(act)
            findings.append(AuditFinding(rule_id="zone_only_pads", severity=AuditSeverity.WARNING, message=act.reason, suggested_action=act))

        # Fixed key lookup using canonical analyze_pcb_traces fields
        widen_nets: set[str] = set()
        widen_widths: dict[str, float] = {}
        for row in traces.get("power_net_analysis") or []:
            net = str(row.get("net") or "")
            if not net:
                continue
            seg_cls = row.get("segment_classification") or {}
            undersized = int(seg_cls.get("undersized_count", 0))
            vdrop_bad = bool(row.get("voltage_drop_exceeded", False))
            if undersized > 0 or vdrop_bad:
                widen_nets.add(net)
                req_w = float(row.get("ipc_min_width_mm") or 0.5)
                if vdrop_bad:
                    req_w = max(req_w, round(req_w * 1.4, 3))
                widen_widths[net] = round(max(0.3, req_w), 3)
                findings.append(
                    AuditFinding(
                        rule_id="ipc2221_power",
                        severity=AuditSeverity.ERROR,
                        net=net,
                        message=(
                            f"Net '{net}' failed IPC-2221: undersized_segments={undersized}, "
                            f"voltage_drop={row.get('voltage_drop_v')} V (required width >= {row.get('ipc_min_width_mm')} mm)."
                        ),
                        metrics={"undersized": undersized, "voltage_drop_v": row.get("voltage_drop_v"), "ipc_min_width_mm": row.get("ipc_min_width_mm")},
                    )
                )
        if widen_nets:
            next_actions.append(
                NextAction(
                    tool="pcb_traces",
                    action="widen",
                    args={"nets": sorted(widen_nets), "net_widths": widen_widths},
                    reason=f"Trace width or voltage-drop violation on net(s): {', '.join(sorted(widen_nets))}.",
                )
            )

        crit = traces.get("critical_nets") or {}
        for dcap in crit.get("decoupling_capacitors") or []:
            if not dcap.get("passed", True):
                findings.append(
                    AuditFinding(
                        rule_id="decoupling_proximity",
                        severity=AuditSeverity.WARNING,
                        reference=str(dcap.get("capacitor", "")),
                        message=str(dcap.get("warning") or "Decoupling capacitor too far from IC power pin."),
                        suggested_action=NextAction(
                            tool="pcb_placement",
                            action="place_relative",
                            args={"ref": dcap.get("capacitor")},
                            reason=f"Move decoupling cap {dcap.get('capacitor')} closer to {dcap.get('nearest_ic_pad')}.",
                        ),
                    )
                )
        for xtal in crit.get("crystal_nets") or []:
            if not xtal.get("passed", True):
                findings.append(
                    AuditFinding(
                        rule_id="crystal_length",
                        severity=AuditSeverity.WARNING,
                        net=str(xtal.get("net", "")),
                        message=str(xtal.get("warning") or "Crystal net exceeds 15 mm."),
                    )
                )

        if mech.get("courtyard_collisions"):
            act = NextAction(
                tool="pcb_placement",
                action="resolve_collisions",
                reason=f"{len(mech['courtyard_collisions'])} courtyard collision(s).",
            )
            next_actions.append(act)
            findings.append(AuditFinding(rule_id="courtyard_collisions", severity=AuditSeverity.ERROR, message=act.reason, suggested_action=act))

        edge_failed = [e.get("reference") for e in (mech.get("edge_interface_orientation_audit") or []) if not e.get("passed", True)]
        if edge_failed:
            act = NextAction(
                tool="pcb_placement",
                action="snap_edges",
                args={"target_refs": edge_failed},
                reason=f"Edge interface orientation failed for: {', '.join(str(r) for r in edge_failed)}.",
            )
            next_actions.append(act)
            findings.append(AuditFinding(rule_id="edge_orientation", severity=AuditSeverity.ERROR, message=act.reason, suggested_action=act))

        mez_25d = (mech.get("mezzanine_and_standoff_audit") or {}).get("mezzanine_25d") or {}
        cantilever = [m.get("module") for m in (mez_25d.get("standoff_support") or []) if m.get("needs_standoff")]
        if cantilever:
            act = NextAction(
                tool="pcb_placement",
                action="add_standoffs",
                args={"target_refs": cantilever},
                reason=f"Add M2.5/M3 mounting holes/standoffs under cantilevered module(s): {', '.join(str(r) for r in cantilever)}.",
            )
            next_actions.append(act)
            findings.append(AuditFinding(rule_id="mezzanine_standoff", severity=AuditSeverity.WARNING, message=act.reason, suggested_action=act))

        for kv in keepouts.get("violations") or []:
            loc = kv.get("at") or {}
            findings.append(
                AuditFinding(
                    rule_id="keepout_violation",
                    severity=AuditSeverity.ERROR,
                    net=kv.get("net") or None,
                    location=Point2D(x=loc["x"], y=loc["y"]) if "x" in loc and "y" in loc else None,
                    message=f"{kv['kind']} inside keepout '{kv['keepout']}' (net={kv.get('net')}).",
                )
            )

        for rv in return_paths.get("violations") or []:
            findings.append(
                AuditFinding(
                    rule_id="return_path",
                    severity=AuditSeverity.WARNING,
                    net=rv.get("net") or None,
                    message=f"Return path issue ({rv['kind']}) on high-speed net '{rv['net']}' ({rv.get('layer')}).",
                )
            )

        for dp in diff_pairs.get("pairs") or []:
            if not dp.get("passed", True):
                findings.append(
                    AuditFinding(
                        rule_id="diff_pair_skew",
                        severity=AuditSeverity.WARNING,
                        net=f"{dp['net_p']}/{dp['net_n']}",
                        message=f"Differential pair {dp['net_p']}/{dp['net_n']} skew {dp['skew_mm']} mm > {dp['max_skew_mm']} mm.",
                    )
                )

        trace_sum = traces.get("summary") or {}
        metrics = CompactPCBMetrics(
            unrouted_pads=unrouted_cnt,
            zone_only_pads=zone_only_cnt,
            courtyard_collisions=len(mech.get("courtyard_collisions") or []),
            edge_interfaces_failed=len(edge_failed),
            undersized_segments=int(trace_sum.get("undersized_segment_count", 0)),
            voltage_drop_violations=int(trace_sum.get("voltage_drop_violations", 0)),
            critical_net_violations=int(trace_sum.get("critical_net_violations", 0)),
            keepout_violations=int(keepouts.get("violation_count", 0)),
            return_path_violations=int(return_paths.get("violation_count", 0)),
            diff_pair_skew_violations=int(diff_pairs.get("failed_count", 0)),
            ratsnest_hpwl_mm=round(float(ratsnest.get("total_hpwl_mm", 0.0)), 2),
        )

        passed = bool(
            unrouted.get("passed")
            and traces.get("passed")
            and mech.get("passed")
            and keepouts.get("passed")
            and diff_pairs.get("passed")
        )

        # Keep flat backward-compatible dicts inside next_actions as well
        next_action_dicts = [
            {"tool": a.tool, "action": a.action, **a.args, "reason": a.reason}
            for a in next_actions
        ]

        out: dict[str, Any] = {
            "status": "ok",
            "compact": compact,
            "passed": passed,
            "next_actions": next_action_dicts,
            "findings": [f.model_dump(exclude_none=True) for f in (findings[:25] if compact else findings)],
            "total_findings": len(findings),
            "metrics": metrics.model_dump(),
        }
        if compact:
            out["traces"] = {
                "passed": traces.get("passed"),
                "summary": traces.get("summary"),
                "critical_nets": traces.get("critical_nets"),
            }
            out["keepouts"] = {
                "passed": keepouts.get("passed"),
                "keepout_count": keepouts.get("keepout_count"),
                "violation_count": keepouts.get("violation_count"),
            }
            out["return_path"] = {
                "passed": return_paths.get("passed"),
                "violation_count": return_paths.get("violation_count"),
                "violations": (return_paths.get("violations") or [])[:10],
            }
            out["diff_pairs"] = {
                "passed": diff_pairs.get("passed"),
                "pair_count": diff_pairs.get("pair_count"),
                "failed_count": diff_pairs.get("failed_count"),
            }
        else:
            out.update({
                "ratsnest": ratsnest,
                "unrouted_pads": unrouted,
                "traces": traces,
                "mechanical_fit": mech,
                "keepouts": keepouts,
                "return_path": return_paths,
                "diff_pairs": diff_pairs,
            })
        return out


def collect_compact_metrics(
    pcb_path: str,
    *,
    include_drc: bool = False,
    cli: Any | None = None,
) -> CompactPCBMetrics | None:
    """Collect a compact, unified scalar metric vector for snapshots and RL trajectory logging."""
    p = Path(pcb_path).expanduser()
    if not p.is_file() or p.suffix.lower() != ".kicad_pcb":
        return None
    try:
        report = RuleEngine.evaluate(str(p), compact=True)
        metrics = CompactPCBMetrics(**report["metrics"])
    except Exception:
        return None
    if include_drc:
        try:
            if cli is None:
                try:
                    from cli_wrapper import KiCadCLI
                except ImportError:
                    from ..cli_wrapper import KiCadCLI
                cli = KiCadCLI()
            drc = cli.run_drc(str(p), schematic_parity=False, compact=True)
            sev_counts = drc.get("severity_counts") or {}
            err_cnt = int(
                drc.get(
                    "error_count",
                    sev_counts.get("error", (drc.get("counts") or {}).get("error", 0)),
                )
            )
            unconn_cnt = int(drc.get("unconnected_count", 0))
            metrics.drc_errors = err_cnt + unconn_cnt
        except Exception:
            pass
    return metrics


def compute_reward_delta(
    before: CompactPCBMetrics | dict[str, Any] | None,
    after: CompactPCBMetrics | dict[str, Any] | None,
) -> float:
    """Compute anti-reward-hacking scalar RL reward delta (positive = genuine engineering improvement)."""
    if not before or not after:
        return 0.0
    b = before.model_dump() if isinstance(before, CompactPCBMetrics) else before
    a = after.model_dump() if isinstance(after, CompactPCBMetrics) else after

    delta = 0.0
    weights: tuple[tuple[str, float], ...] = (
        ("drc_errors", 6.0),
        ("erc_errors", 6.0),
        ("courtyard_collisions", 5.0),
        ("keepout_violations", 5.0),
        ("edge_interfaces_failed", 4.0),
        ("unrouted_pads", 3.0),
        ("voltage_drop_violations", 3.0),
        ("undersized_segments", 2.0),
        ("critical_net_violations", 2.0),
        ("return_path_violations", 1.5),
        ("diff_pair_skew_violations", 1.5),
        ("zone_only_pads", 1.0),
        ("ratsnest_hpwl_mm", 0.02),
    )
    for key, w in weights:
        bv, av = b.get(key), a.get(key)
        if bv is not None and av is not None:
            delta += w * (float(bv) - float(av))
    return round(delta, 4)
