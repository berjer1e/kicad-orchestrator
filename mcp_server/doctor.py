"""Environment and installation diagnostics for every supported host."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

_PKG_DIR = Path(__file__).resolve().parent
if str(_PKG_DIR) not in sys.path:
    sys.path.insert(0, str(_PKG_DIR))

try:
    from .cli_wrapper import discover_kicad_cli
except ImportError:
    from cli_wrapper import discover_kicad_cli


ROOT = _PKG_DIR.parent


def _check(name: str, ok: bool, detail: str) -> dict[str, Any]:
    """Format a single diagnostic check item."""
    return {"name": name, "ok": ok, "detail": detail}


def diagnose() -> dict[str, Any]:
    """Run environment and installation diagnostics for Python, MCP, schemas, and `kicad-cli`."""
    checks: list[dict[str, Any]] = [
        _check("python", sys.version_info >= (3, 11), sys.version.split()[0]),
        _check(
            "mcp_dependency",
            importlib.util.find_spec("mcp") is not None,
            "installed" if importlib.util.find_spec("mcp") else "missing; install mcp_server/requirements.txt",
        ),
        _check(
            "pydantic",
            importlib.util.find_spec("pydantic") is not None,
            "installed" if importlib.util.find_spec("pydantic") else "missing; pip install pydantic>=2.0.0",
        ),
    ]
    kipy_ok = importlib.util.find_spec("kipy") is not None
    pil_ok = importlib.util.find_spec("PIL") is not None
    kicad_cli_ok = False
    try:
        cli = discover_kicad_cli()
        kicad_cli_ok = True
        checks.append(_check("kicad_cli", True, str(cli)))
    except FileNotFoundError as exc:
        checks.append(_check("kicad_cli", False, str(exc)))

    schema_dir = _PKG_DIR / "schemas"
    schema_files = sorted(schema_dir.glob("*.json")) if schema_dir.is_dir() else []
    invalid: list[str] = []
    for path in schema_files:
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            invalid.append(path.name)
    checks.append(
        _check(
            "schemas",
            bool(schema_files) and not invalid,
            f"all valid ({len(schema_files)})"
            if (schema_files and not invalid)
            else (f"invalid: {', '.join(invalid)}" if invalid else "no schema files found"),
        )
    )
    is_source_checkout = (ROOT / "pyproject.toml").is_file() or (ROOT / "plugin").is_dir()
    if is_source_checkout:
        checks.append(_check("mcp_config", (ROOT / "plugin" / "mcp_config.json").is_file(), "present"))
        checks.append(_check("agent_contract", (ROOT / "AGENTS.md").is_file(), "present"))

    try:
        from . import pcb_editor
    except ImportError:
        import pcb_editor

    java_bin, jar_path, fr_reason = pcb_editor._discover_freerouting_env()
    freerouting_ready = bool(java_bin and jar_path)
    core_ok = all(item["ok"] for item in checks if item["name"] != "kicad_cli")
    return {
        "status": "ok" if (core_ok and kicad_cli_ok) else ("degraded_no_kicad_cli" if core_ok else "blocked"),
        "install_mode": "source" if is_source_checkout else "wheel",
        "offline_s_expr_tools_ready": core_ok,
        "kicad_cli_ready": kicad_cli_ok,
        "freerouting_ready": freerouting_ready,
        "freerouting_detail": str(jar_path) if freerouting_ready else f"{fr_reason}; using built-in Python A* fallback",
        "ipc_backend_installed": kipy_ok,
        "pillow_crop_installed": pil_ok,
        "checks": checks,
        "kicad_cli_path_env": os.environ.get("KICAD_CLI_PATH"),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `doctor.py`."""
    parser = argparse.ArgumentParser(description="Diagnose KiCad MCP host setup.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    args = parser.parse_args(argv)
    result = diagnose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
