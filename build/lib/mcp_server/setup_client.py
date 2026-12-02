"""Cross-platform MCP client configuration generator for KiCad Orchestrator."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
from typing import Any

_MCP_ROOT = Path(__file__).resolve().parent
if str(_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(_MCP_ROOT))

try:
    from cli_wrapper import discover_kicad_cli
except ImportError:
    from .cli_wrapper import discover_kicad_cli


def build_client_config(
    client: str = "generic",
    python_exe: str | None = None,
    kicad_cli: str | None = None,
) -> dict[str, Any]:
    """Build a portable MCP client configuration payload for the current OS and Python environment."""
    py_path = str(Path(python_exe).expanduser().resolve()) if python_exe else str(Path(sys.executable).resolve())
    server_script = str((_MCP_ROOT / "server.py").resolve())
    if kicad_cli:
        cli_val = str(Path(kicad_cli).expanduser().resolve())
    else:
        try:
            cli_val = str(discover_kicad_cli())
        except FileNotFoundError:
            cli_val = shutil.which("kicad-cli") or "kicad-cli"

    entry = {
        "command": py_path,
        "args": [server_script],
        "env": {
            "KICAD_CLI_PATH": cli_val,
            "KICAD_MCP_ROOT": str(_MCP_ROOT.resolve()),
            "KICAD_MCP_PYTHON": py_path,
        },
    }
    normalized = client.strip().lower()
    if normalized == "opencode":
        return {
            "mcp": {
                "kicad_mcp": {
                    "type": "local",
                    "command": [py_path, server_script],
                    "environment": entry["env"],
                }
            }
        }
    return {"mcpServers": {"kicad_mcp": entry}}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint generating or writing an MCP configuration snippet for common AI coding clients."""
    parser = argparse.ArgumentParser(description="Generate portable MCP config for KiCad Orchestrator.")
    parser.add_argument(
        "--client",
        default="generic",
        choices=["generic", "antigravity", "claude", "cursor", "codex", "opencode"],
        help="Target MCP client format.",
    )
    parser.add_argument("--python", dest="python_exe", default=None, help="Override Python executable path.")
    parser.add_argument("--kicad-cli", dest="kicad_cli", default=None, help="Override kicad-cli path.")
    parser.add_argument("--output", default=None, help="Write JSON config to this file path instead of stdout.")
    args = parser.parse_args(argv)

    payload = build_client_config(
        client=args.client,
        python_exe=args.python_exe,
        kicad_cli=args.kicad_cli,
    )
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(json.dumps({"status": "ok", "client": args.client, "output": str(out_path)}, ensure_ascii=False))
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
