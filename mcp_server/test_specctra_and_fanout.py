"""Unittest regression suite for Specctra DSN/SES scaling and fanout stub clearance."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import electrical_editor
import pcb_editor
import pcb_inspector
import project_generator
import specctra_bridge


def _write_smd_footprint(path: Path) -> None:
    """Write a minimal 2-pad 0805 SMD footprint `.kicad_mod` file."""
    path.write_text(
        '(footprint "C_0805"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 0 -1.5) (layer "F.SilkS") (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "100nF" (at 0 1.5) (layer "F.Fab") (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa2") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(pad "1" smd roundrect (at -0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa3"))\n'
        '\t(pad "2" smd roundrect (at 0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa4"))\n'
        ')\n',
        encoding="utf-8",
    )


class TestSpecctraAndFanout(unittest.TestCase):
    """Verify Specctra coordinate scaling and fanout stub foreign-net clearance."""

    def test_specctra_resolution_and_ses_scale(self) -> None:
        """Verify DSN declares `(resolution um 1)` matching 1000 units/mm and SES imports 1:1 mm coordinates."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "proj"), "ScaleTest", 50.0, 40.0, layers=2, overwrite=True)
            pcb_path = proj["files"][0]
            fp_path = tdir / "C_0805.kicad_mod"
            _write_smd_footprint(fp_path)

            pcb_editor.add_footprints_to_pcb(
                pcb_path,
                [
                    {"fp_path": str(fp_path), "reference": "C1", "x": 15.0, "y": 20.0},
                    {"fp_path": str(fp_path), "reference": "C2", "x": 35.0, "y": 20.0},
                ],
            )
            electrical_editor.add_nets_to_pcb(pcb_path, ["SIG1", "GND"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "SIG1"},
                    {"reference": "C2", "pad": "1", "net": "SIG1"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                    {"reference": "C2", "pad": "2", "net": "GND"},
                ],
            )

            dsn_path = tdir / "scale.dsn"
            specctra_bridge.export_specctra_dsn(pcb_path, dsn_path)
            dsn_text = dsn_path.read_text(encoding="utf-8")
            self.assertIn("(resolution um 1)", dsn_text)
            self.assertIn("(place C1 15000 -20000 front 0)", dsn_text)
            self.assertIn("(place C2 35000 -20000 front 0)", dsn_text)

            ses_path = tdir / "scale.ses"
            ses_path.write_text(
                '(session "scale.ses"\n'
                '  (routes\n'
                '    (resolution um 1)\n'
                '    (network_out\n'
                '      (net SIG1\n'
                '        (wire (path F.Cu 250 14050 -20000 34050 -20000))\n'
                '        (via Via_600_300 25000 -20000)\n'
                '      )\n'
                '    )\n'
                '  )\n'
                ')\n',
                encoding="utf-8",
            )
            parsed = specctra_bridge.import_specctra_ses(ses_path)
            self.assertEqual(len(parsed["segments"]), 1)
            seg = parsed["segments"][0]
            self.assertAlmostEqual(seg["start"][0], 14.05, places=2)
            self.assertAlmostEqual(seg["start"][1], 20.0, places=2)
            self.assertAlmostEqual(seg["end"][0], 34.05, places=2)
            self.assertAlmostEqual(seg["end"][1], 20.0, places=2)
            self.assertAlmostEqual(seg["width"], 0.25, places=3)
            self.assertEqual(len(parsed["vias"]), 1)
            self.assertAlmostEqual(parsed["vias"][0]["at"][0], 25.0, places=2)
            self.assertAlmostEqual(parsed["vias"][0]["at"][1], 20.0, places=2)

    def test_fanout_stub_avoids_foreign_copper(self) -> None:
        """Verify `fanout_power_vias` never routes a pad-to-via stub across a foreign-net trace."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "proj"), "FanoutTest", 40.0, 40.0, layers=4, overwrite=True)
            pcb_path = proj["files"][0]
            fp_path = tdir / "C_0805.kicad_mod"
            _write_smd_footprint(fp_path)

            pcb_editor.add_footprints_to_pcb(
                pcb_path,
                [{"fp_path": str(fp_path), "reference": "C1", "x": 20.0, "y": 20.0}],
            )
            electrical_editor.add_nets_to_pcb(pcb_path, ["GND", "SIG_BLOCK"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "SIG_BLOCK"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                ],
            )
            pcb_editor.edit_pcb_traces(
                pcb_path,
                add_segments=[
                    {"start": [21.9, 14.0], "end": [21.9, 26.0], "width": 0.25, "layer": "F.Cu", "net": "SIG_BLOCK"},
                ],
                add_vias=[
                    {"at": [21.6, 20.0], "size": 0.6, "drill": 0.3, "net": "SIG_BLOCK"},
                ],
            )

            res = pcb_editor.fanout_power_vias(
                pcb_path,
                nets=["GND"],
                stub_length_mm=1.6,
                trace_width_mm=0.3,
                via_size_mm=0.6,
                via_drill_mm=0.3,
                clearance_mm=0.2,
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["fanned_out_pads"], 1)

            _, tree = pcb_inspector._parse_pcb_file(pcb_path)
            net_map = pcb_inspector._extract_net_map(tree)
            segs = pcb_inspector._extract_segments(tree, net_map)
            vias = pcb_inspector._extract_vias(tree, net_map)
            gnd_segs = [s for s in segs if s["net"] == "GND"]
            blk_segs = [s for s in segs if s["net"] == "SIG_BLOCK"]
            blk_vias = [v for v in vias if v["net"] == "SIG_BLOCK"]
            self.assertEqual(len(gnd_segs), 1)
            self.assertEqual(len(blk_vias), 1)
            gs = gnd_segs[0]
            bs = blk_segs[0]
            dist = pcb_editor._seg_to_seg_dist(
                gs["x1"], gs["y1"], gs["x2"], gs["y2"], bs["x1"], bs["y1"], bs["x2"], bs["y2"]
            )
            self.assertGreaterEqual(dist, gs["width"] * 0.5 + bs["width"] * 0.5 + 0.2 - 1e-3)
            via_dist = pcb_editor._point_to_seg_dist(
                blk_vias[0]["x"], blk_vias[0]["y"], gs["x1"], gs["y1"], gs["x2"], gs["y2"]
            )
            self.assertGreaterEqual(via_dist, gs["width"] * 0.5 + blk_vias[0]["size"] * 0.5 + 0.2 - 1e-3)

    def test_fanout_stub_avoids_foreign_via_only(self) -> None:
        """Verify `_stub_clear` rejects a pad-to-via stub crossing a foreign-net via even when the endpoint via is clear."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "proj"), "FanoutViaOnly", 40.0, 40.0, layers=4, overwrite=True)
            pcb_path = proj["files"][0]
            fp_path = tdir / "C_0805.kicad_mod"
            _write_smd_footprint(fp_path)

            pcb_editor.add_footprints_to_pcb(
                pcb_path,
                [{"fp_path": str(fp_path), "reference": "C1", "x": 20.0, "y": 20.0}],
            )
            electrical_editor.add_nets_to_pcb(pcb_path, ["GND", "SIG_BLOCK"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "SIG_BLOCK"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                ],
            )
            pcb_editor.edit_pcb_traces(
                pcb_path,
                add_vias=[
                    {"at": [21.65, 20.0], "size": 0.6, "drill": 0.3, "layers": ["F.Cu", "B.Cu"], "net": "SIG_BLOCK"},
                ],
            )

            res = pcb_editor.fanout_power_vias(
                pcb_path,
                nets=["GND"],
                stub_length_mm=1.8,
                trace_width_mm=0.3,
                via_size_mm=0.6,
                via_drill_mm=0.3,
                clearance_mm=0.2,
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["fanned_out_pads"], 1)

            _, tree = pcb_inspector._parse_pcb_file(pcb_path)
            net_map = pcb_inspector._extract_net_map(tree)
            gnd_segs = [s for s in pcb_inspector._extract_segments(tree, net_map) if s["net"] == "GND"]
            self.assertEqual(len(gnd_segs), 1)
            gs = gnd_segs[0]
            self.assertNotAlmostEqual(gs["y2"], 20.0, places=2)
            via_dist = pcb_editor._point_to_seg_dist(21.65, 20.0, gs["x1"], gs["y1"], gs["x2"], gs["y2"])
            self.assertGreaterEqual(via_dist, gs["width"] * 0.5 + 0.3 + 0.2 - 1e-3)


if __name__ == "__main__":
    unittest.main()
