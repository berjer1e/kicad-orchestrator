"""Live KiCad CLI (9.0 / 10.0) and optional Freerouting end-to-end integration tests."""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

_MCP_DIR = Path(__file__).resolve().parent.parent / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import cli_wrapper
import pcb_editor
import run_tool
import server


def _has_kicad_cli() -> bool:
    """Return True if a working `kicad-cli` binary is available on this machine."""
    try:
        cli_wrapper.discover_kicad_cli()
        return True
    except FileNotFoundError:
        return False


def _has_freerouting() -> bool:
    """Return True if Java and `freerouting.jar` are available for live autorouting tests."""
    java_bin, jar_path, _ = pcb_editor._discover_freerouting_env()
    return bool(java_bin and jar_path)


@unittest.skipUnless(_has_kicad_cli(), "kicad-cli not installed on this host")
class TestKiCadCliIntegration(unittest.TestCase):
    """Run real `kicad-cli` ERC, DRC, zone refill, and fabrication exports across KiCad versions."""

    def test_end_to_end_4layer_erc_drc_and_exports(self) -> None:
        """Create a 4-layer board, run real ERC, fanout, routing, DRC, and Gerber/SVG/Drill exports."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_res = server.project(
                action="create",
                project_dir=str(tdir / "QA_Board"),
                project_name="QA_Board",
                width_mm=50.0,
                height_mm=40.0,
                layers=4,
                overwrite=True,
            )
            self.assertEqual(p_res["status"], "ok")
            pcb_path = p_res["files"][0]
            sch_path = p_res["files"][1]

            ver = server.run_validations(validation_type="version")
            self.assertEqual(ver["status"], "ok")
            self.assertTrue(ver["kicad_version"])

            sch_res = server.schematic(
                action="create",
                output_path=sch_path,
                project_name="QA_Board",
                components=[
                    {"reference": "R1", "value": "10k", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                    {"reference": "C1", "value": "100nF", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                ],
                nets=[
                    {"name": "GND", "pins": ["R1.2", "C1.2"]},
                    {"name": "+5V", "pins": ["R1.1", "C1.1"]},
                ],
            )
            self.assertEqual(sch_res["status"], "ok")
            erc = server.run_validations(target_path=sch_path, validation_type="erc", compact=True)
            self.assertEqual(erc["status"], "ok")

            fp_path = tdir / "C_0805.kicad_mod"
            fp_path.write_text(
                '(footprint "C_0805"\n'
                '\t(layer "F.Cu")\n'
                '\t(property "Reference" "REF**" (at 0 -1.8) (layer "F.SilkS") (uuid "55555555-5555-5555-5555-555555555501") (effects (font (size 1 1) (thickness 0.15))))\n'
                '\t(property "Value" "100nF" (at 0 1.8) (layer "F.Fab") (uuid "55555555-5555-5555-5555-555555555502") (effects (font (size 1 1) (thickness 0.15))))\n'
                '\t(pad "1" smd roundrect (at -0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "55555555-5555-5555-5555-555555555503"))\n'
                '\t(pad "2" smd roundrect (at 0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "55555555-5555-5555-5555-555555555504"))\n'
                ')\n',
                encoding="utf-8",
            )
            server.pcb_layout(
                action="add",
                pcb_path=pcb_path,
                footprints=[
                    {"fp_path": str(fp_path), "reference": "R1", "value": "10k", "x": 15.0, "y": 20.0, "anchor": "center"},
                    {"fp_path": str(fp_path), "reference": "C1", "value": "100nF", "x": 35.0, "y": 20.0, "anchor": "center"},
                ],
            )
            server.pcb_nets(action="declare", pcb_path=pcb_path, nets=["GND", "+5V"])
            server.pcb_nets(
                action="assign",
                pcb_path=pcb_path,
                assignments=[
                    {"reference": "R1", "pad": "1", "net": "+5V"},
                    {"reference": "C1", "pad": "1", "net": "+5V"},
                    {"reference": "R1", "pad": "2", "net": "GND"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                ],
            )
            server.pcb_layout(
                action="update",
                pcb_path=pcb_path,
                zones=[{"net": "GND", "layer": "In1.Cu", "inset_mm": 0.5}],
                clean_silkscreen=True,
            )
            server.pcb_nets(action="set_netclasses", pcb_path=pcb_path, preset="jlcpcb_4layer")
            server.pcb_traces(action="fanout", pcb_path=pcb_path, nets=["GND"])

            rt = server.pcb_traces(
                action="autoroute",
                pcb_path=pcb_path,
                router="astar",
                clearance_mm=0.2,
                options={"min_width_mm": 0.2},
            )
            self.assertEqual(rt["status"], "ok", rt)

            drc = server.run_validations(
                target_path=pcb_path,
                validation_type="drc",
                schematic_parity=False,
                refill_zones=True,
                compact=True,
                errors_only=True,
            )
            self.assertEqual(drc["status"], "ok")
            self.assertEqual(drc.get("counts", {}).get("unconnected_items", 0), 0)
            critical_drc = [
                v for v in drc.get("violations", [])
                if v.get("type") in ("clearance", "shorting_items", "track_dangling")
            ]
            self.assertEqual(critical_drc, [], f"Critical DRC errors found: {critical_drc}")

            layout_info = server.pcb_layout(action="read", pcb_path=pcb_path, compact=True)
            self.assertEqual(layout_info["footprint_count"], 2)
            self.assertEqual(layout_info["silkscreen_audit"]["undersized_text_count"], 0)
            self.assertEqual(layout_info["silkscreen_audit"]["pad_overlap_warnings_count"], 0)

            summary_path = tdir / "out" / "state_summary.json"
            summary = run_tool.save_state_summary(pcb_path, str(summary_path))
            self.assertEqual(summary["schema_version"], run_tool.STATE_SUMMARY_SCHEMA_VERSION)
            self.assertIn("stages", summary["stage_report"])
            self.assertTrue(summary_path.is_file())

            svg_out = tdir / "out" / "board.svg"
            gerb_out = tdir / "out" / "gerbers"
            drill_out = tdir / "out" / "drill"
            self.assertEqual(server.export_project(pcb_path, str(svg_out), export_type="pcb_svg")["status"], "ok")
            self.assertTrue(svg_out.is_file() and svg_out.stat().st_size > 100)
            self.assertEqual(server.export_project(pcb_path, str(gerb_out), export_type="gerbers")["status"], "ok")
            gerber_files = [p.name for p in gerb_out.iterdir() if p.is_file()]
            self.assertGreaterEqual(len(gerber_files), 5, f"Expected >=5 Gerber layers, got {gerber_files}")
            self.assertEqual(server.export_project(pcb_path, str(drill_out), export_type="drill")["status"], "ok")
            drill_files = [p.name for p in drill_out.iterdir() if p.is_file()]
            self.assertTrue(any(name.endswith(".drl") for name in drill_files), drill_files)

    def test_golden_calculator_project_audit(self) -> None:
        """Verify the checked-in Calculator golden PCB parses cleanly and emits a versioned state summary."""
        calc_pcb = Path(__file__).resolve().parent.parent / "examples" / "calculator" / "Calculator.kicad_pcb"
        if not calc_pcb.is_file():
            self.skipTest("Golden Calculator project not present")
        with TemporaryDirectory() as tmp:
            summary_json = Path(tmp) / "calc_state.json"
            res = run_tool.save_state_summary(str(calc_pcb), str(summary_json))
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["schema_version"], run_tool.STATE_SUMMARY_SCHEMA_VERSION)
            layout = server.pcb_layout(action="read", pcb_path=str(calc_pcb), compact=True)
            self.assertGreaterEqual(layout["footprint_count"], 40)


if __name__ == "__main__":
    unittest.main()
