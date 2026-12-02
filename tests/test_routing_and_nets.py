"""Edge-case unit tests for Specctra DSN/SES bridge, fanout clearance, trace widening, and NetClass presets."""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

_MCP_DIR = Path(__file__).resolve().parent.parent / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import electrical_editor
import pcb_editor
import pcb_inspector
import project_generator
import specctra_bridge


def _write_smd(path: Path) -> None:
    """Write a 2-pad 0805 SMD footprint."""
    path.write_text(
        '(footprint "C_0805"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 0 -1.5) (layer "F.SilkS") (uuid "44444444-4444-4444-4444-444444444401") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "100nF" (at 0 1.5) (layer "F.Fab") (uuid "44444444-4444-4444-4444-444444444402") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(pad "1" smd roundrect (at -0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "44444444-4444-4444-4444-444444444403"))\n'
        '\t(pad "2" smd roundrect (at 0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "44444444-4444-4444-4444-444444444404"))\n'
        ')\n',
        encoding="utf-8",
    )


class TestRoutingAndNetClassesEdgeCases(unittest.TestCase):
    """Test Specctra resolution/quoting, fanout obstacle avoidance, clearance-safe widening, and `.kicad_dru` rules."""

    def test_specctra_resolutions_and_special_net_names(self) -> None:
        """Verify `import_specctra_ses` honors `(resolution um 1)`, `(resolution um 10)`, and `(resolution mil 10)`, and DSN quotes special nets."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "DsnEdge", 50.0, 40.0, layers=4, overwrite=True)
            pcb_path = proj["files"][0]
            fp_path = tdir / "C_0805.kicad_mod"
            _write_smd(fp_path)
            pcb_editor.add_footprints_to_pcb(
                pcb_path,
                [
                    {"fp_path": str(fp_path), "reference": "C1", "x": 12.0, "y": 15.0},
                    {"fp_path": str(fp_path), "reference": "C2", "x": 32.0, "y": 15.0},
                ],
            )
            electrical_editor.add_nets_to_pcb(pcb_path, ["/VBAT+", "Net-(C1-Pad2)"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "/VBAT+"},
                    {"reference": "C2", "pad": "1", "net": "/VBAT+"},
                    {"reference": "C1", "pad": "2", "net": "Net-(C1-Pad2)"},
                    {"reference": "C2", "pad": "2", "net": "Net-(C1-Pad2)"},
                ],
            )
            dsn_path = tdir / "edge.dsn"
            meta = specctra_bridge.export_specctra_dsn(pcb_path, dsn_path)
            self.assertEqual(meta["copper_layers"], ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
            dsn_text = dsn_path.read_text(encoding="utf-8")
            self.assertIn("(resolution um 1)", dsn_text)
            self.assertIn('"/VBAT+"', dsn_text)
            self.assertIn('"Net-(C1-Pad2)"', dsn_text)

            for res_hdr, coords, expected_x in [
                ("(resolution um 1)", "10000 -20000 30000 -20000", 10.0),
                ("(resolution um 10)", "100000 -200000 300000 -200000", 10.0),
                ("(resolution mil 10)", "3937 -7874 11811 -7874", 10.0),
            ]:
                ses = tdir / "test.ses"
                ses.write_text(
                    f'(session "t.ses" (routes {res_hdr} (network_out (net "/VBAT+" (wire (path F.Cu 250 {coords}))))))',
                    encoding="utf-8",
                )
                out = specctra_bridge.import_specctra_ses(ses)
                self.assertEqual(len(out["segments"]), 1)
                self.assertAlmostEqual(out["segments"][0]["start"][0], expected_x, places=1)
                self.assertAlmostEqual(out["segments"][0]["start"][1], 20.0, places=1)

    def test_fanout_skips_boxed_in_pad_and_clears_foreign_trace(self) -> None:
        """Verify `fanout_power_vias` skips completely boxed-in pads and avoids crossing foreign copper."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "BoxTest", 40.0, 40.0, layers=4, overwrite=True)
            pcb_path = proj["files"][0]
            fp_path = tdir / "C_0805.kicad_mod"
            _write_smd(fp_path)
            pcb_editor.add_footprints_to_pcb(pcb_path, [{"fp_path": str(fp_path), "reference": "C1", "x": 20.0, "y": 20.0}])
            electrical_editor.add_nets_to_pcb(pcb_path, ["GND", "SIG_WALL"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "SIG_WALL"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                ],
            )
            px, py = 20.95, 20.0
            wall_segs = [
                {"start": [px - 0.8, py - 1.0], "end": [px + 0.8, py - 1.0], "width": 0.3, "layer": "F.Cu", "net": "SIG_WALL"},
                {"start": [px - 0.8, py + 1.0], "end": [px + 0.8, py + 1.0], "width": 0.3, "layer": "F.Cu", "net": "SIG_WALL"},
                {"start": [px + 0.8, py - 1.0], "end": [px + 0.8, py + 1.0], "width": 0.3, "layer": "F.Cu", "net": "SIG_WALL"},
                {"start": [px - 0.8, py - 1.0], "end": [px - 0.8, py + 1.0], "width": 0.3, "layer": "F.Cu", "net": "SIG_WALL"},
            ]
            pcb_editor.edit_pcb_traces(pcb_path, add_segments=wall_segs)
            res = pcb_editor.fanout_power_vias(pcb_path, nets=["GND"], stub_length_mm=1.4, clearance_mm=0.2)
            self.assertEqual(res["fanned_out_pads"], 0)
            self.assertIn("C1.2", res["skipped_pads"])

    def test_update_trace_widths_respects_neighbor_clearance(self) -> None:
        """Verify `update_trace_widths` widens open-board trunks while capping segments near foreign copper."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "WidenTest", 50.0, 40.0, layers=2, overwrite=True)
            pcb_path = proj["files"][0]
            fp_path = tdir / "C_0805.kicad_mod"
            _write_smd(fp_path)
            pcb_editor.add_footprints_to_pcb(pcb_path, [{"fp_path": str(fp_path), "reference": "C1", "x": 5.0, "y": 5.0}])
            electrical_editor.add_nets_to_pcb(pcb_path, ["+5V", "SIG1"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "+5V"},
                    {"reference": "C1", "pad": "2", "net": "SIG1"},
                ],
            )
            pcb_editor.edit_pcb_traces(
                pcb_path,
                add_segments=[
                    {"start": [10.0, 10.0], "end": [30.0, 10.0], "width": 0.25, "layer": "F.Cu", "net": "+5V"},
                    {"start": [10.0, 20.0], "end": [30.0, 20.0], "width": 0.25, "layer": "F.Cu", "net": "+5V"},
                    {"start": [10.0, 20.55], "end": [30.0, 20.55], "width": 0.25, "layer": "F.Cu", "net": "SIG1"},
                ],
            )
            pcb_editor.update_trace_widths(
                pcb_path,
                net_widths={"+5V": 0.8},
                min_width_mm=0.2,
                adaptive_neckdown=True,
                clearance_mm=0.2,
            )
            _, tree = pcb_inspector._parse_pcb_file(pcb_path)
            segs = pcb_inspector._extract_segments(tree, pcb_inspector._extract_net_map(tree))
            open_seg = next(s for s in segs if s["net"] == "+5V" and abs(s["y1"] - 10.0) < 0.01)
            tight_seg = next(s for s in segs if s["net"] == "+5V" and abs(s["y1"] - 20.0) < 0.01)
            self.assertAlmostEqual(open_seg["width"], 0.8, places=2)
            self.assertLessEqual(tight_seg["width"], 0.45)

    def test_netclass_presets_and_dru_formats(self) -> None:
        """Verify all 4 NetClass presets and both flat/nested `.kicad_dru` custom rule formats."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "PresetTest", 50.0, 40.0, layers=4, overwrite=True)
            pcb_path = proj["files"][0]
            for preset in ("standard_2layer", "dense_smd", "high_current", "jlcpcb_4layer"):
                res = electrical_editor.set_netclasses(
                    pcb_path,
                    preset=preset,
                    custom_rules=[
                        {"name": "HV_Nested", "condition": "A.NetName == '+48V'", "constraints": {"clearance": "0.5mm"}},
                        {"name": "HV_Flat", "condition": "A.NetName == '+24V'", "constraint": "clearance", "min": 0.4},
                    ],
                )
                self.assertEqual(res["status"], "ok")
                dru_text = Path(res["dru_path"]).read_text(encoding="utf-8")
                self.assertIn('(rule "HV_Nested"', dru_text)
                self.assertIn("(constraint clearance (min 0.5mm))", dru_text)
                self.assertIn('(rule "HV_Flat"', dru_text)
                self.assertIn("(constraint clearance (min 0.4mm))", dru_text)

            resolved = electrical_editor.resolve_netclasses_from_pro(pcb_path, ["+5V", "GND", "SIG_A"])
            self.assertIn("+5V", resolved)
            self.assertGreaterEqual(resolved["+5V"]["track_width"], 0.4)


if __name__ == "__main__":
    unittest.main()
