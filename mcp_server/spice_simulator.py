"""Headless SPICE simulation engine using KiCad 10's bundled `ngspice` shared library (`ngspice.dll`/`libngspice`)."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_SPICE_VALUE_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*([a-zA-ZµμΩ]*)\s*$")
_UNIT_SCALE: dict[str, float] = {
    "p": 1e-12,
    "pf": 1e-12,
    "n": 1e-9,
    "nf": 1e-9,
    "nh": 1e-9,
    "u": 1e-6,
    "uf": 1e-6,
    "uh": 1e-6,
    "µ": 1e-6,
    "µf": 1e-6,
    "μ": 1e-6,
    "m": 1e-3,
    "mf": 1e-3,
    "mh": 1e-3,
    "r": 1.0,
    "ohm": 1.0,
    "ω": 1.0,
    "k": 1e3,
    "kohm": 1e3,
    "meg": 1e6,
    "m_ohm": 1e6,
    "g": 1e9,
}

_WORKER_SCRIPT = r"""
import ctypes, json, os, sys

dll_path = sys.argv[1]
cir_path = sys.argv[2]
analysis = sys.argv[3]

if os.name == "nt":
    dll_dir = os.path.dirname(dll_path)
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(dll_dir)
    os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")

lib = ctypes.CDLL(dll_path)

class Complex(ctypes.Structure):
    _fields_ = [("cx_real", ctypes.c_double), ("cx_imag", ctypes.c_double)]

class VectorInfo(ctypes.Structure):
    _fields_ = [
        ("v_name", ctypes.c_char_p),
        ("v_type", ctypes.c_int),
        ("v_flags", ctypes.c_short),
        ("v_realdata", ctypes.POINTER(ctypes.c_double)),
        ("v_compdata", ctypes.POINTER(Complex)),
        ("v_length", ctypes.c_int),
    ]

SEND_CHAR = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
SEND_STAT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
CTRL_EXIT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
SEND_DATA = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)
SEND_INIT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
BG_RUN = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)

logs = []
@SEND_CHAR
def _cb_char(msg, _id, _user):
    if msg:
        logs.append(msg.decode("utf-8", errors="replace"))
    return 0

@SEND_STAT
def _cb_stat(_msg, _id, _user):
    return 0

@CTRL_EXIT
def _cb_exit(_status, _imm, _quit, _id, _user):
    return 0

@SEND_DATA
def _cb_data(_vec, _cnt, _id, _user):
    return 0

@SEND_INIT
def _cb_init(_vec, _id, _user):
    return 0

@BG_RUN
def _cb_bg(_fin, _id, _user):
    return 0

lib.ngSpice_Init.argtypes = [SEND_CHAR, SEND_STAT, CTRL_EXIT, SEND_DATA, SEND_INIT, BG_RUN, ctypes.c_void_p]
lib.ngSpice_Init.restype = ctypes.c_int
lib.ngSpice_Command.argtypes = [ctypes.c_char_p]
lib.ngSpice_Command.restype = ctypes.c_int
lib.ngSpice_CurPlot.argtypes = []
lib.ngSpice_CurPlot.restype = ctypes.c_char_p
lib.ngSpice_AllVecs.argtypes = [ctypes.c_char_p]
lib.ngSpice_AllVecs.restype = ctypes.POINTER(ctypes.c_char_p)
lib.ngGet_Vec_Info.argtypes = [ctypes.c_char_p]
lib.ngGet_Vec_Info.restype = ctypes.POINTER(VectorInfo)

lib.ngSpice_Init(_cb_char, _cb_stat, _cb_exit, _cb_data, _cb_init, _cb_bg, None)

with open(cir_path, "r", encoding="utf-8", errors="replace") as f:
    lines = [ln.rstrip("\r\n") for ln in f]

arr = (ctypes.c_char_p * (len(lines) + 1))()
for i, ln in enumerate(lines):
    arr[i] = ln.encode("utf-8")
arr[len(lines)] = None

lib.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
lib.ngSpice_Circ.restype = ctypes.c_int
rc_circ = lib.ngSpice_Circ(arr)
rc_run = lib.ngSpice_Command(b"run")

plot_ptr = lib.ngSpice_CurPlot()
cur_plot = plot_ptr.decode("utf-8", errors="replace") if plot_ptr else ""
vecs_out = {}
if cur_plot:
    all_vecs = lib.ngSpice_AllVecs(cur_plot.encode("utf-8"))
    if all_vecs:
        idx = 0
        while all_vecs[idx]:
            vname = all_vecs[idx].decode("utf-8", errors="replace")
            vinfo_ptr = lib.ngGet_Vec_Info(vname.encode("utf-8"))
            if vinfo_ptr:
                vinfo = vinfo_ptr.contents
                n = int(vinfo.v_length)
                if vinfo.v_realdata:
                    vals = [float(vinfo.v_realdata[k]) for k in range(n)]
                    vecs_out[vname] = {"kind": "real", "values": vals}
                elif vinfo.v_compdata:
                    vals = [[float(vinfo.v_compdata[k].cx_real), float(vinfo.v_compdata[k].cx_imag)] for k in range(n)]
                    vecs_out[vname] = {"kind": "complex", "values": vals}
            idx += 1

print(json.dumps({
    "rc_circ": rc_circ,
    "rc_run": rc_run,
    "plot": cur_plot,
    "vectors": vecs_out,
    "logs": logs[-30:],
}))
"""


def discover_ngspice_library(explicit_path: str | Path | None = None) -> Path | None:
    """Locate KiCad's bundled `ngspice.dll` / `libngspice.so` / `libngspice.dylib`."""
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser())
    env_p = os.environ.get("KICAD_NGSPICE_LIB", "").strip()
    if env_p:
        candidates.append(Path(env_p).expanduser())

    if os.name == "nt":
        for prog_env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
            base = os.environ.get(prog_env, "").strip()
            if not base:
                continue
            kicad_root = Path(base) / "KiCad"
            if kicad_root.is_dir():
                for ver_dir in sorted(kicad_root.iterdir(), reverse=True):
                    candidates.append(ver_dir / "bin" / "ngspice.dll")
    else:
        candidates.extend([
            Path("/usr/lib/x86_64-linux-gnu/libngspice.so.0"),
            Path("/usr/lib/libngspice.so"),
            Path("/usr/local/lib/libngspice.so"),
            Path("/Applications/KiCad/KiCad.app/Contents/Frameworks/libngspice.0.dylib"),
        ])

    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def _normalize_spice_value(raw: str) -> str | None:
    """Convert KiCad component values like `10k`, `100nF`, `4.7uF`, `100R` to SPICE numeric tokens."""
    s = raw.strip().replace(",", ".")
    if not s:
        return None
    m_mid = re.match(r"^(\d+)[rRkKmM](\d+)$", s)
    if m_mid:
        unit = re.search(r"[rRkKmM]", s).group(0).lower()
        base = f"{m_mid.group(1)}.{m_mid.group(2)}"
        return base if unit == "r" else f"{base}{unit}"
    m = _SPICE_VALUE_RE.match(s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2).lower()
    if not unit:
        return f"{num:g}"
    if unit in _UNIT_SCALE:
        val = num * _UNIT_SCALE[unit]
        return f"{val:.6g}"
    return None


def _sanitize_node(name: str) -> str:
    """Convert a KiCad net name to a SPICE-safe node identifier (`GND` -> `0`)."""
    n = name.strip().lstrip("/")
    if n.upper() in ("GND", "AGND", "DGND", "VSS", "0"):
        return "0"
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", n)
    return cleaned or "n_unnamed"


def build_spice_netlist_from_schematic(
    sch_path: str,
    analysis: str = "op",
    sources: list[str] | None = None,
    cli: Any | None = None,
) -> tuple[str, list[str]]:
    """Build a basic passive SPICE deck from a KiCad `.kicad_sch` via `kicad-cli sch export netlist`."""
    try:
        import electrical_editor
    except ImportError:
        from . import electrical_editor

    if cli is None:
        try:
            from cli_wrapper import KiCadCLI
        except ImportError:
            from .cli_wrapper import KiCadCLI
        cli = KiCadCLI()

    with tempfile.TemporaryDirectory(prefix="kicad_spice_net_") as tmp:
        out_net = Path(tmp) / "sch.net"
        exp = cli.export_sch_netlist(sch_path, str(out_net))
        if exp.get("status") not in ("ok", "ok_staged") or not out_net.is_file():
            raise RuntimeError(f"Failed to export schematic netlist: {exp}")
        parsed = electrical_editor.parse_kicad_netlist(out_net.read_text(encoding="utf-8", errors="replace"))

    pin_nets: dict[str, dict[str, str]] = {}
    for item in parsed["assignments"]:
        pin_nets.setdefault(item["reference"], {})[str(item["pad"])] = _sanitize_node(item["net"])

    lines = [f"* Auto-generated SPICE deck from {Path(sch_path).name}"]
    skipped: list[str] = []
    for comp in parsed["components"]:
        ref = comp["reference"]
        val = comp["value"]
        prefix = ref[0].upper() if ref else ""
        if prefix in ("R", "C", "L"):
            pmap = pin_nets.get(ref, {})
            n1 = pmap.get("1")
            n2 = pmap.get("2")
            sp_val = _normalize_spice_value(val)
            if n1 and n2 and sp_val:
                lines.append(f"{ref} {n1} {n2} {sp_val}")
            else:
                skipped.append(ref)
        else:
            skipped.append(ref)

    for src in sources or []:
        if src.strip():
            lines.append(src.strip())

    act = analysis.strip().lower()
    if act == "op":
        lines.append(".op")
    elif act.startswith("ac"):
        lines.append(".ac dec 20 20 20000" if act == "ac" else f".{act}")
    elif act.startswith("tran"):
        lines.append(".tran 10u 5m" if act == "tran" else f".{act}")
    lines.append(".end")
    return "\n".join(lines) + "\n", skipped


def run_spice_simulation(
    netlist_text: str = "",
    target_path: str = "",
    analysis: str = "op",
    sources: list[str] | None = None,
    expected_voltages: dict[str, dict[str, float]] | None = None,
    probe_node: str = "",
    ngspice_lib: str | None = None,
    timeout_s: int = 30,
    cli: Any | None = None,
) -> dict[str, Any]:
    """Run headless SPICE simulation (`.op`, `.ac`, `.tran`) via KiCad's bundled `ngspice` shared library."""
    dll = discover_ngspice_library(ngspice_lib)
    if dll is None:
        return {
            "status": "error",
            "passed": False,
            "error": "ngspice shared library (ngspice.dll / libngspice.so) not found. Ensure KiCad 10 is installed or set KICAD_NGSPICE_LIB.",
        }

    skipped_components: list[str] = []
    deck = netlist_text.strip()
    if not deck:
        if not target_path:
            return {"status": "error", "passed": False, "error": "Provide either 'netlist_text' or 'target_path' (.cir/.sp/.kicad_sch)."}
        tpath = Path(target_path).expanduser().resolve()
        if not tpath.is_file():
            return {"status": "error", "passed": False, "error": f"Target file not found: {tpath}"}
        if tpath.suffix.lower() == ".kicad_sch":
            try:
                deck, skipped_components = build_spice_netlist_from_schematic(
                    str(tpath), analysis=analysis, sources=sources, cli=cli
                )
            except Exception as exc:
                return {"status": "error", "passed": False, "error": str(exc)}
        else:
            deck = tpath.read_text(encoding="utf-8", errors="replace")

    if ".end" not in deck.lower():
        deck = deck.rstrip() + "\n.end\n"

    with tempfile.TemporaryDirectory(prefix="kicad_ngspice_") as tmp:
        cir_path = Path(tmp) / "sim.cir"
        worker_path = Path(tmp) / "worker.py"
        cir_path.write_text(deck, encoding="utf-8")
        worker_path.write_text(_WORKER_SCRIPT, encoding="utf-8")

        try:
            proc = subprocess.run(
                [sys.executable, str(worker_path), str(dll), str(cir_path), analysis],
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"status": "error", "passed": False, "error": f"ngspice simulation timed out after {timeout_s}s."}

    if proc.returncode != 0 or not proc.stdout.strip():
        return {
            "status": "error",
            "passed": False,
            "error": f"ngspice worker failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}",
        }

    raw = json.loads(proc.stdout.strip().splitlines()[-1])
    vectors: dict[str, Any] = raw.get("vectors") or {}
    summary: dict[str, Any] = {
        "status": "ok",
        "passed": True,
        "ngspice_lib": str(dll),
        "plot": raw.get("plot", ""),
        "analysis": analysis,
        "skipped_non_passive_components": skipped_components,
        "node_voltages_v": {},
        "branch_currents_a": {},
        "checks": [],
    }

    act = analysis.strip().lower()
    if act == "op" or raw.get("plot", "").startswith("op"):
        for vname, vdata in vectors.items():
            vals = vdata.get("values") or []
            if not vals or vdata.get("kind") != "real":
                continue
            val0 = round(float(vals[0]), 6)
            if vname.endswith("#branch"):
                summary["branch_currents_a"][vname] = val0
            else:
                summary["node_voltages_v"][vname] = val0

    elif act.startswith("ac") or raw.get("plot", "").startswith("ac"):
        freqs = [
            (c[0] if isinstance(c, list) else float(c))
            for c in (vectors.get("frequency", {}).get("values") or [])
        ]
        target_vec = probe_node.lower() if probe_node else ""
        if not target_vec:
            candidates = [k for k in vectors if k != "frequency" and not k.endswith("#branch")]
            target_vec = candidates[-1] if candidates else ""
        if target_vec and target_vec in vectors and freqs:
            cvals = vectors[target_vec]["values"]
            mags_db: list[float] = []
            for item in cvals:
                mag = math.hypot(item[0], item[1]) if isinstance(item, list) else abs(float(item))
                mags_db.append(20.0 * math.log10(max(mag, 1e-15)))
            peak_db = max(mags_db)
            cutoff_hz = None
            for freq, db in zip(freqs, mags_db):
                if db <= peak_db - 3.0:
                    cutoff_hz = round(float(freq), 2)
                    break
            summary["ac_analysis"] = {
                "probe": target_vec,
                "points": len(freqs),
                "freq_min_hz": round(float(freqs[0]), 2),
                "freq_max_hz": round(float(freqs[-1]), 2),
                "peak_gain_db": round(peak_db, 3),
                "gain_at_min_hz_db": round(mags_db[0], 3),
                "gain_at_max_hz_db": round(mags_db[-1], 3),
                "cutoff_minus_3db_hz": cutoff_hz,
            }

    elif act.startswith("tran") or raw.get("plot", "").startswith("tran"):
        stats: dict[str, dict[str, float]] = {}
        for vname, vdata in vectors.items():
            if vname == "time" or vdata.get("kind") != "real":
                continue
            vals = vdata.get("values") or []
            if not vals:
                continue
            vmin, vmax = min(vals), max(vals)
            vrms = math.sqrt(sum(v * v for v in vals) / len(vals))
            stats[vname] = {
                "min_v": round(vmin, 5),
                "max_v": round(vmax, 5),
                "vpp": round(vmax - vmin, 5),
                "rms": round(vrms, 5),
            }
        summary["transient_stats"] = stats

    if expected_voltages:
        norm_nodes = {k.lower(): v for k, v in summary["node_voltages_v"].items()}
        for node_name, bounds in expected_voltages.items():
            actual = norm_nodes.get(node_name.strip().lower())
            lo = bounds.get("min")
            hi = bounds.get("max")
            ok = actual is not None and (lo is None or actual >= float(lo)) and (hi is None or actual <= float(hi))
            summary["checks"].append({
                "node": node_name,
                "actual_v": actual,
                "min_v": lo,
                "max_v": hi,
                "passed": ok,
            })
            if not ok:
                summary["passed"] = False

    if raw.get("rc_circ", 0) != 0 or raw.get("rc_run", 0) != 0:
        summary["passed"] = False
        summary["status"] = "error"
        summary["logs"] = raw.get("logs", [])

    return summary
