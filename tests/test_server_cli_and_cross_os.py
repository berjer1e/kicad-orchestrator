"""Cross-platform unit tests for MCP schema sync, CLI runner, client setup generator, and `kicad-cli` discovery."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

_MCP_DIR = Path(__file__).resolve().parent.parent / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import cli_wrapper
import doctor
import run_tool
import server
import setup_client


class TestServerCliAndCrossOs(unittest.TestCase):
    """Test schema synchronization, CLI error handling, portable client setup, and cross-OS CLI discovery."""

    def test_schema_sync_matches_checked_in_schemas(self) -> None:
        """Verify `sync_mcp_schemas` exports 10 valid object-typed schemas matching `mcp_server/schemas/`."""
        with TemporaryDirectory() as tmp:
            res = server.sync_mcp_schemas(tmp)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["tool_count"], 10)
            repo_schemas = _MCP_DIR / "schemas"
            for tool_name in res["tools"]:
                gen_data = json.loads((Path(tmp) / f"{tool_name}.json").read_text(encoding="utf-8"))
                repo_data = json.loads((repo_schemas / f"{tool_name}.json").read_text(encoding="utf-8"))
                self.assertEqual(gen_data["parameters"]["type"], "object")
                self.assertEqual(gen_data, repo_data, f"Checked-in schema out of sync: {tool_name}.json")

    def test_run_tool_cli_args_file_and_error_handling(self) -> None:
        """Verify `run_tool.main` handles `--args-file`, invalid JSON, and `doctor` cleanly with captured stdout."""
        with TemporaryDirectory() as tmp:
            args_file = Path(tmp) / "args.json"
            args_file.write_text(json.dumps({"action": "list"}), encoding="utf-8")
            ok_buf = io.StringIO()
            with redirect_stdout(ok_buf):
                rc = run_tool.main(["module", "--args-file", str(args_file)])
            self.assertEqual(rc, 0)
            self.assertIn("Mini560", ok_buf.getvalue())

            err_buf = io.StringIO()
            with redirect_stdout(err_buf):
                rc_bad = run_tool.main(["module", "--args", "{not-json"])
            self.assertEqual(rc_bad, 1)
            self.assertIn("Invalid arguments JSON", err_buf.getvalue())

            diag = doctor.diagnose()
            self.assertTrue(diag["offline_s_expr_tools_ready"])

    def test_setup_client_formats_are_portable(self) -> None:
        """Verify `setup_client.build_client_config` generates valid configs for all supported clients."""
        for client in ("generic", "antigravity", "claude", "cursor", "codex"):
            cfg = setup_client.build_client_config(client=client, kicad_cli="kicad-cli")
            self.assertIn("mcpServers", cfg)
            self.assertIn("kicad_mcp", cfg["mcpServers"])
            self.assertTrue(cfg["mcpServers"]["kicad_mcp"]["args"][0].endswith("server.py"))

        oc = setup_client.build_client_config(client="opencode", kicad_cli="kicad-cli")
        self.assertIn("mcp", oc)
        self.assertEqual(oc["mcp"]["kicad_mcp"]["type"], "local")

    def test_dry_run_rejects_unsupported_trace_actions(self) -> None:
        """Verify dry-run cannot silently fall through to mutating fanout actions."""
        result = server.pcb_traces(action="fanout", dry_run=True)
        self.assertEqual(result["status"], "error")
        self.assertIn("only supported for pcb_traces edit actions", result["error"])

    def test_discover_kicad_cli_env_override_and_missing_error(self) -> None:
        """Verify `KICAD_CLI_PATH` override works and missing binary raises clear `FileNotFoundError`."""
        with TemporaryDirectory() as tmp:
            fake_cli = Path(tmp) / "kicad-cli"
            fake_cli.write_text("", encoding="utf-8")
            with patch.dict(os.environ, {"KICAD_CLI_PATH": str(fake_cli)}):
                self.assertTrue(os.path.samefile(cli_wrapper.discover_kicad_cli(), fake_cli))

            with patch.dict(os.environ, {"KICAD_CLI_PATH": ""}, clear=False):
                with patch.object(cli_wrapper.shutil, "which", return_value=None):
                    with patch.object(cli_wrapper, "_iter_default_kicad_cli_candidates", return_value=[]):
                        with self.assertRaises(FileNotFoundError):
                            cli_wrapper.discover_kicad_cli()

    def test_doctor_wheel_mode_without_repo_files(self) -> None:
        """Verify `doctor.diagnose()` succeeds in non-editable wheel mode when repo-only files are absent."""
        with TemporaryDirectory() as fake_site:
            with patch.object(doctor, "ROOT", Path(fake_site)):
                diag = doctor.diagnose()
                self.assertEqual(diag["install_mode"], "wheel")
                self.assertTrue(diag["offline_s_expr_tools_ready"], diag)
                self.assertNotEqual(diag["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
