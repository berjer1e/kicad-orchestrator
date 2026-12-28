"""Deterministic electrical, SI/PI, thermal, and HV clearance engineering calculators for KiCad 10."""

from __future__ import annotations

import math
from typing import Any

try:
    from core.models import STACKUP_PRESETS
except ImportError:
    from .core.models import STACKUP_PRESETS


def _microstrip_z0(w_mm: float, h_mm: float, t_mm: float, er: float) -> float:
    """Compute single-ended microstrip characteristic impedance (Ohms) via Hammerstad-Jensen."""
    u = max(w_mm, 1e-4) / max(h_mm, 1e-4)
    # Effective width accounting for copper thickness
    dt = (t_mm / math.pi) * math.log(1.0 + (4.0 * math.e) / ((t_mm / h_mm) * (1.0 / math.tanh(math.sqrt(6.517 * u))) ** 2))
    u_eff = u + dt / h_mm
    a = 1.0 + (1.0 / 49.0) * math.log((u_eff ** 4 + (u_eff / 52.0) ** 2) / (u_eff ** 4 + 0.432)) + (1.0 / 18.7) * math.log(1.0 + (u_eff / 18.1) ** 3)
    b = 0.564 * ((er - 0.9) / (er + 3.0)) ** 0.053
    e_eff = (er + 1.0) / 2.0 + ((er - 1.0) / 2.0) * (1.0 + 10.0 / u_eff) ** (-a * b)
    f1 = 6.0 + (2.0 * math.pi - 6.0) * math.exp(-((30.666 / u_eff) ** 0.7528))
    return (60.0 / math.sqrt(e_eff)) * math.log(f1 / u_eff + math.sqrt(1.0 + (2.0 / u_eff) ** 2))


def _stripline_z0(w_mm: float, b_mm: float, t_mm: float, er: float) -> float:
    """Compute symmetric stripline impedance (Ohms) via IPC-2141."""
    denom = max(0.67 * math.pi * (0.8 * w_mm + t_mm), 1e-5)
    return (60.0 / math.sqrt(er)) * math.log((1.9 * b_mm) / denom)


def _solve_width_for_z0(target_z0: float, h_mm: float, t_mm: float, er: float, topology: str) -> float:
    """Binary-search trace width (mm) matching `target_z0`."""
    lo, hi = 0.05, 6.0
    for _ in range(48):
        mid = (lo + hi) * 0.5
        z = _stripline_z0(mid, 2.0 * h_mm + t_mm, t_mm, er) if topology == "stripline" else _microstrip_z0(mid, h_mm, t_mm, er)
        if z > target_z0:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) * 0.5, 4)


def calc_impedance(
    target_z_ohm: float = 50.0,
    mode: str = "microstrip",
    stackup_preset: str = "jlcpcb_4layer_7628",
    dielectric_h_mm: float | None = None,
    er: float | None = None,
    copper_oz: float = 1.0,
    diff_gap_mm: float = 0.18,
    trace_width_mm: float | None = None,
) -> dict[str, Any]:
    """Calculate single-ended (`microstrip`/`stripline`) or edge-coupled `diff_microstrip` width and impedance."""
    preset = STACKUP_PRESETS.get(stackup_preset.strip().lower())
    h = float(dielectric_h_mm) if dielectric_h_mm is not None else (preset.prepreg_thickness_mm if preset else 0.2104)
    eps = float(er) if er is not None else (preset.prepreg_er if preset else 4.4)
    t_mm = 0.035 * float(copper_oz)
    norm_mode = mode.strip().lower()

    if norm_mode in ("diff", "diff_microstrip", "differential"):
        if trace_width_mm is not None:
            w = float(trace_width_mm)
            z0 = _microstrip_z0(w, h, t_mm, eps)
            zdiff = 2.0 * z0 * (1.0 - 0.48 * math.exp(-0.96 * (diff_gap_mm / max(h, 1e-4))))
            return {
                "status": "ok",
                "mode": "diff_microstrip",
                "stackup_preset": preset.name if preset else "custom",
                "dielectric_h_mm": h,
                "er": eps,
                "copper_thickness_mm": round(t_mm, 4),
                "trace_width_mm": round(w, 4),
                "diff_gap_mm": round(diff_gap_mm, 4),
                "single_ended_z0_ohm": round(z0, 2),
                "differential_zdiff_ohm": round(zdiff, 2),
            }
        # Solve width for target Zdiff with fixed diff_gap_mm
        coupling = max(0.2, 1.0 - 0.48 * math.exp(-0.96 * (diff_gap_mm / max(h, 1e-4))))
        target_se = float(target_z_ohm) / (2.0 * coupling)
        w = _solve_width_for_z0(target_se, h, t_mm, eps, "microstrip")
        z0 = _microstrip_z0(w, h, t_mm, eps)
        zdiff = 2.0 * z0 * coupling
        return {
            "status": "ok",
            "mode": "diff_microstrip",
            "stackup_preset": preset.name if preset else "custom",
            "target_z_ohm": target_z_ohm,
            "dielectric_h_mm": h,
            "er": eps,
            "copper_thickness_mm": round(t_mm, 4),
            "recommended_width_mm": w,
            "diff_gap_mm": round(diff_gap_mm, 4),
            "single_ended_z0_ohm": round(z0, 2),
            "achieved_zdiff_ohm": round(zdiff, 2),
        }

    topo = "stripline" if norm_mode == "stripline" else "microstrip"
    if trace_width_mm is not None:
        w = float(trace_width_mm)
        z = _stripline_z0(w, 2.0 * h + t_mm, t_mm, eps) if topo == "stripline" else _microstrip_z0(w, h, t_mm, eps)
        return {
            "status": "ok",
            "mode": topo,
            "stackup_preset": preset.name if preset else "custom",
            "dielectric_h_mm": h,
            "er": eps,
            "trace_width_mm": round(w, 4),
            "impedance_ohm": round(z, 2),
        }

    w = _solve_width_for_z0(float(target_z_ohm), h, t_mm, eps, topo)
    z = _stripline_z0(w, 2.0 * h + t_mm, t_mm, eps) if topo == "stripline" else _microstrip_z0(w, h, t_mm, eps)
    return {
        "status": "ok",
        "mode": topo,
        "stackup_preset": preset.name if preset else "custom",
        "target_z_ohm": target_z_ohm,
        "dielectric_h_mm": h,
        "er": eps,
        "copper_thickness_mm": round(t_mm, 4),
        "recommended_width_mm": w,
        "achieved_z0_ohm": round(z, 2),
    }


def calc_trace_current(
    current_a: float,
    copper_oz: float = 1.0,
    temp_rise_c: float = 10.0,
    length_mm: float = 50.0,
    internal_layer: bool = False,
    ambient_c: float = 25.0,
) -> dict[str, Any]:
    """Compute IPC-2221 minimum trace width, resistance, voltage drop, and power dissipation."""
    if current_a <= 0 or temp_rise_c <= 0 or copper_oz <= 0:
        return {"status": "error", "error": "current_a, temp_rise_c, and copper_oz must be positive."}
    k = 0.024 if internal_layer else 0.048
    area_mil2 = (current_a / (k * (temp_rise_c ** 0.44))) ** (1.0 / 0.725)
    t_mil = copper_oz * 1.378
    w_mil = area_mil2 / t_mil
    w_mm = round(max(0.15, w_mil * 0.0254), 3)

    t_mm = 0.035 * copper_oz
    rho_t = 0.01724 * (1.0 + 0.00393 * ((ambient_c + temp_rise_c) - 20.0))
    r_ohm = rho_t * (length_mm / 1000.0) / (w_mm * t_mm)
    v_drop = current_a * r_ohm
    p_loss_mw = (current_a ** 2) * r_ohm * 1000.0
    return {
        "status": "ok",
        "current_a": current_a,
        "layer_kind": "internal" if internal_layer else "external",
        "copper_oz": copper_oz,
        "temp_rise_c": temp_rise_c,
        "length_mm": length_mm,
        "ipc2221_min_width_mm": w_mm,
        "resistance_ohm": round(r_ohm, 4),
        "voltage_drop_v": round(v_drop, 4),
        "power_loss_mw": round(p_loss_mw, 2),
    }


def calc_thermal_vias(
    power_w: float,
    max_delta_t_c: float = 15.0,
    pad_width_mm: float = 4.0,
    pad_height_mm: float = 4.0,
    board_thickness_mm: float = 1.6,
    via_drill_mm: float = 0.3,
    plating_thickness_mm: float = 0.025,
) -> dict[str, Any]:
    """Compute thermal via resistance and recommended grid array for QFN/LDO/MOSFET exposed pads."""
    if power_w <= 0 or max_delta_t_c <= 0:
        return {"status": "error", "error": "power_w and max_delta_t_c must be positive."}
    k_cu = 385.0  # W/(m*K)
    r_outer = (via_drill_mm * 0.5) / 1000.0
    r_inner = max(1e-6, r_outer - plating_thickness_mm / 1000.0)
    area_m2 = math.pi * (r_outer ** 2 - r_inner ** 2)
    r_th_single = (board_thickness_mm / 1000.0) / (k_cu * area_m2)

    target_r_th = max_delta_t_c / power_w
    needed_vias = max(1, int(math.ceil(r_th_single / target_r_th)))
    pitch = max(via_drill_mm + 0.65, 1.0)
    max_cols = max(1, int(math.floor((pad_width_mm - 0.6) / pitch)) + 1)
    max_rows = max(1, int(math.floor((pad_height_mm - 0.6) / pitch)) + 1)
    max_fit = max_cols * max_rows
    recommended = min(needed_vias, max_fit)
    achieved_r_th = r_th_single / max(1, recommended)
    achieved_dt = power_w * achieved_r_th
    return {
        "status": "ok",
        "power_w": power_w,
        "single_via_r_th_c_per_w": round(r_th_single, 2),
        "needed_vias_for_target_dt": needed_vias,
        "max_vias_fitting_pad": max_fit,
        "recommended_vias": recommended,
        "recommended_grid": {"rows": min(max_rows, math.ceil(math.sqrt(recommended))), "cols": min(max_cols, math.ceil(recommended / max(1, min(max_rows, math.ceil(math.sqrt(recommended)))))), "pitch_mm": round(pitch, 2)},
        "achieved_array_r_th_c_per_w": round(achieved_r_th, 2),
        "estimated_via_delta_t_c": round(achieved_dt, 2),
        "fits_within_pad": needed_vias <= max_fit,
    }


def calc_creepage_clearance(
    working_voltage_v: float,
    layer_kind: str = "external_coated",
    pollution_degree: int = 2,
) -> dict[str, Any]:
    """Estimate IPC-2221 / IEC 62368-1 minimum clearance and creepage (mm) for peak working voltage."""
    v = abs(float(working_voltage_v))
    # IPC-2221 Table 6-1 piecewise approximation (B1 internal, B2 external uncoated, B4 external coated)
    if v <= 15:
        base = {"internal": 0.05, "external_uncoated": 0.10, "external_coated": 0.05}
    elif v <= 30:
        base = {"internal": 0.05, "external_uncoated": 0.10, "external_coated": 0.05}
    elif v <= 50:
        base = {"internal": 0.10, "external_uncoated": 0.60, "external_coated": 0.13}
    elif v <= 100:
        base = {"internal": 0.10, "external_uncoated": 0.60, "external_coated": 0.13}
    elif v <= 150:
        base = {"internal": 0.20, "external_uncoated": 0.60, "external_coated": 0.40}
    elif v <= 300:
        base = {"internal": 0.20, "external_uncoated": 1.25, "external_coated": 0.40}
    elif v <= 500:
        base = {"internal": 0.25, "external_uncoated": 2.50, "external_coated": 0.80}
    else:
        extra = (v - 500.0)
        base = {
            "internal": 0.25 + extra * 0.0025,
            "external_uncoated": 2.50 + extra * 0.005,
            "external_coated": 0.80 + extra * 0.00305,
        }
    key = layer_kind.strip().lower()
    if key not in base:
        key = "external_coated"
    clearance_mm = round(max(0.15, base[key]), 3)
    # IEC 62368-1 CTI IIIb conservative creepage multiplier for Pollution Degree 2/3
    pd_mult = 1.0 if pollution_degree <= 1 else (1.4 if pollution_degree == 2 else 2.0)
    creepage_mm = round(max(clearance_mm, (0.008 * v + 0.4) * pd_mult if v >= 50 else clearance_mm), 3)
    return {
        "status": "ok",
        "working_voltage_v": v,
        "layer_kind": key,
        "pollution_degree": pollution_degree,
        "min_clearance_mm": clearance_mm,
        "min_creepage_mm": creepage_mm,
        "suggest_isolation_slot": v >= 250.0,
    }


def calc_decoupling(
    ic_max_freq_mhz: float = 100.0,
    rail_voltage_v: float = 3.3,
    ic_power_pins: int = 4,
    transient_di_a: float = 0.5,
    max_ripple_mv: float = 50.0,
) -> dict[str, Any]:
    """Recommend decoupling capacitor network, target PDN impedance, and maximum PCB placement distance."""
    z_target_ohm = (max_ripple_mv / 1000.0) / max(transient_di_a, 0.01)
    max_dist_mm = 2.0 if ic_max_freq_mhz >= 100.0 else (3.5 if ic_max_freq_mhz >= 20.0 else 5.0)
    rated_v = 6.3 if rail_voltage_v <= 3.3 else (10.0 if rail_voltage_v <= 5.0 else round(rail_voltage_v * 2.0, 1))
    return {
        "status": "ok",
        "ic_max_freq_mhz": ic_max_freq_mhz,
        "rail_voltage_v": rail_voltage_v,
        "target_pdn_impedance_ohm": round(z_target_ohm, 4),
        "recommended_caps": [
            {"role": "per_vdd_pin", "value": "100nF", "dielectric": "X7R", "package": "0402" if ic_max_freq_mhz >= 80 else "0603", "qty": max(1, ic_power_pins), "min_voltage_v": rated_v},
            {"role": "high_freq_bypass", "value": "10nF", "dielectric": "X7R", "package": "0402", "qty": max(1, ic_power_pins // 2), "min_voltage_v": rated_v} if ic_max_freq_mhz >= 50 else {"role": "bulk_local", "value": "4.7uF", "dielectric": "X5R", "package": "0805", "qty": 1, "min_voltage_v": rated_v},
            {"role": "bulk_rail", "value": "10uF", "dielectric": "X5R", "package": "0805", "qty": 1, "min_voltage_v": rated_v},
        ],
        "max_distance_to_pin_mm": max_dist_mm,
        "placement_rule": f"Place 100nF X7R <= {max_dist_mm} mm from each VDD pin with direct short via to GND plane.",
    }
