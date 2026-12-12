"""Tests for 2.5D mezzanine module generation, F.Fab/Z-clearance/standoff audit, and auto-standoff placement."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import pcb_inspector
import project_generator
import server


class Mezzanine25DTests(unittest.TestCase):
    def test_mezzanine_generation_audit_and_add_standoffs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "MezBoard"
            project_generator.create_kicad_project(str(proj), "MezBoard", width_mm=80.0, height_mm=60.0)
            pcb = proj / "MezBoard.kicad_pcb"

            gen = server.module(
                action="generate_custom",
                output_dir=str(proj / "gen"),
                project_dir=str(proj),
                lib_name="Mezz_Libs",
                use_cli=False,
                spec={
                    "name": "DAC_Module",
                    "package_type": "mezzanine",
                    "pin_count": 6,
                    "pitch": 2.54,
                    "body_width": 32.0,
                    "body_height": 20.0,
                    "body_offset_x": 14.0,
                    "body_offset_y": 0.0,
                    "standoff_height_mm": 8.5,
                },
            )
            self.assertEqual(gen["status"], "ok")
            self.assertTrue(gen["footprint"]["mezzanine"])
            fp_path = gen["footprint"]["file_path"]
            fp_text = Path(fp_path).read_text(encoding="utf-8")
            self.assertIn('property "Mezzanine_Height_mm" "8.5"', fp_text)
            self.assertIn('(layer "F.Fab")', fp_text)
            self.assertIn('(layer "F.CrtYd")', fp_text)

            # Create a low SMD resistor and a tactile switch to place under the mezzanine cantilever
            r_fp = proj / "gen" / "R_0805.kicad_mod"
            r_fp.write_text(
                '(footprint "R_0805"\n'
                '  (version 20260206)\n'
                '  (layer "F.Cu")\n'
                '  (property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS"))\n'
                '  (property "Value" "10k" (at 0 2 0) (layer "F.Fab"))\n'
                '  (fp_rect (start -1.5 -0.9) (end 1.5 0.9) (layer "F.CrtYd"))\n'
                '  (pad "1" smd roundrect (at -1 0) (size 1 1.2) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
                '  (pad "2" smd roundrect (at 1 0) (size 1 1.2) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
                ')\n',
                encoding="utf-8",
            )
            sw_fp = proj / "gen" / "SW_Tact.kicad_mod"
            sw_fp.write_text(
                '(footprint "SW_Tact"\n'
                '  (version 20260206)\n'
                '  (layer "F.Cu")\n'
                '  (property "Reference" "REF**" (at 0 -4 0) (layer "F.SilkS"))\n'
                '  (property "Value" "Tact" (at 0 4 0) (layer "F.Fab"))\n'
                '  (fp_rect (start -3 -3) (end 3 3) (layer "F.CrtYd"))\n'
                '  (pad "1" thru_hole circle (at -2 0) (size 1.6 1.6) (drill 0.9) (layers "*.Cu" "*.Mask"))\n'
                ')\n',
                encoding="utf-8",
            )

            server.pcb_layout(
                action="add",
                pcb_path=str(pcb),
                footprints=[
                    {"fp_path": fp_path, "reference": "MOD1", "value": "DAC_Module", "x": 15.0, "y": 30.0},
                    {"fp_path": str(r_fp), "reference": "R1", "value": "10k", "x": 30.0, "y": 30.0},
                    {"fp_path": str(sw_fp), "reference": "SW1", "value": "Tact", "x": 36.0, "y": 30.0},
                ],
            )

            mech = pcb_inspector.check_mechanical_fit(str(pcb))
            mez = mech["mezzanine_and_standoff_audit"]["mezzanine_25d"]
            self.assertEqual(mez["module_count"], 1)
            # R1 is low SMD under MOD1 cantilever -> allowed!
            sup = mez["standoff_support"][0]
            self.assertIn("R1", sup["allowed_low_smd_under_module"])
            # SW1 is interactive under MOD1 -> flagged!
            self.assertEqual(len(mez["under_module_conflicts"]), 1)
            self.assertEqual(mez["under_module_conflicts"][0]["conflicts"][0]["reference"], "SW1")
            # Cantilevered 32mm module with 0 standoffs -> needs_standoff = True!
            self.assertTrue(sup["needs_standoff"])
            self.assertEqual(len(sup["suggested_standoffs"]), 2)

            # Now auto-place standoffs via pcb_layout(action="add_standoffs")
            st_res = server.pcb_layout(action="add_standoffs", pcb_path=str(pcb))
            self.assertEqual(st_res["status"], "ok")
            self.assertEqual(st_res["added_count"], 2)

            mech_after = pcb_inspector.check_mechanical_fit(str(pcb))
            sup_after = mech_after["mezzanine_and_standoff_audit"]["mezzanine_25d"]["standoff_support"][0]
            self.assertFalse(sup_after["needs_standoff"])
            self.assertGreaterEqual(len(sup_after["supporting_holes"]), 2)


if __name__ == "__main__":
    unittest.main()
