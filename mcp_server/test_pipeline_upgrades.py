"""Tests for Stage 2-5 pipeline upgrades: sync_from_schematic, placement_solver, fab presets, JLCPCB BOM/CPL, and trajectory_logger."""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import electrical_editor
import manufacturing_export
import pcb_inspector
import placement_solver
import run_tool
import server
import trajectory_logger


def _sample_board_sexpr() -> str:
    """Return a minimal valid KiCad 10 PCB with a board outline, mounting hole, overlapping SMDs, and an edge USB connector."""
    return """(kicad_pcb (version 20260206) (generator pcbnew)
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (44 "Edge.Cuts" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
  )
  (gr_rect (start 0 0) (end 60 40) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (at 5 5 0)
    (property "Reference" "H1" (at 0 -3 0) (layer "F.SilkS"))
    (property "Value" "M3" (at 0 3 0) (layer "F.Fab"))
    (pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask"))
  )
  (footprint "Resistor_SMD:R_0805_2012Metric" (layer "F.Cu") (at 20 20 0)
    (property "Reference" "R1" (at 0 -2 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 2 0) (layer "F.Fab"))
    (property "LCSC" "C17414" (at 0 0 0) (layer "F.Fab"))
    (fp_rect (start -1.6 -1.0) (end 1.6 1.0) (layer "F.CrtYd"))
    (pad "1" smd roundrect (at -1.0 0) (size 1.0 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
    (pad "2" smd roundrect (at 1.0 0) (size 1.0 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (net "+3V3"))
  )
  (footprint "Resistor_SMD:R_0805_2012Metric" (layer "F.Cu") (at 20.5 20 0)
    (property "Reference" "R2" (at 0 -2 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 2 0) (layer "F.Fab"))
    (property "LCSC" "C17414" (at 0 0 0) (layer "F.Fab"))
    (fp_rect (start -1.6 -1.0) (end 1.6 1.0) (layer "F.CrtYd"))
    (pad "1" smd roundrect (at -1.0 0) (size 1.0 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (net "+3V3"))
    (pad "2" smd roundrect (at 1.0 0) (size 1.0 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
  )
  (footprint "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12" (layer "F.Cu") (at 30 34 90)
    (property "Reference" "J_USB1" (at 0 -5 0) (layer "F.SilkS"))
    (property "Value" "USB_C" (at 0 5 0) (layer "F.Fab"))
    (fp_rect (start -4.5 -3.5) (end 4.5 3.5) (layer "F.CrtYd"))
    (pad "1" smd roundrect (at -3.0 -2.5) (size 0.8 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (net "GND"))
    (pad "2" smd roundrect (at 3.0 -2.5) (size 0.8 1.2) (layers "F.Cu" "F.Paste" "F.Mask") (net "+5V"))
  )
)
"""


class PipelineUpgradeTests(unittest.TestCase):
    def test_sync_from_schematic_netlist(self) -> None:
        sample_net = """(export (version "E")
  (components
    (comp (ref "R1") (value "10k") (footprint "Resistor_SMD:R_0805_2012Metric"))
    (comp (ref "R2") (value "10k") (footprint "Resistor_SMD:R_0805_2012Metric"))
    (comp (ref "U_MISSING") (value "STM32") (footprint "Package_QFP:LQFP-48"))
  )
  (nets
    (net (code "1") (name "NET_SIG_A")
      (node (ref "R1") (pin "1"))
      (node (ref "R2") (pin "1"))
    )
    (net (code "2") (name "NET_SIG_B")
      (node (ref "R1") (pin "2"))
      (node (ref "R2") (pin "2"))
    )
  )
)"""
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "board.kicad_pcb"
            netf = Path(tmp) / "board.net"
            pcb.write_text(_sample_board_sexpr(), encoding="utf-8")
            netf.write_text(sample_net, encoding="utf-8")

            dry = electrical_editor.sync_pcb_from_schematic(str(pcb), netlist_file=str(netf), dry_run=True)
            self.assertEqual(dry["status"], "ok")
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["missing_on_pcb"], ["U_MISSING"])
            self.assertEqual(dry["assignments_planned"], 4)

            applied = electrical_editor.sync_pcb_from_schematic(str(pcb), netlist_file=str(netf), dry_run=False)
            self.assertEqual(applied["status"], "ok")
            self.assertEqual(applied["assignments_applied"], 4)
            text = pcb.read_text(encoding="utf-8")
            self.assertIn("NET_SIG_A", text)
            self.assertIn("NET_SIG_B", text)

    def test_placement_solver_separates_collisions_and_preserves_pinned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "board.kicad_pcb"
            pcb.write_text(_sample_board_sexpr(), encoding="utf-8")

            before_mech = pcb_inspector.check_mechanical_fit(str(pcb))
            self.assertGreater(len(before_mech["courtyard_collisions"]), 0)

            res = placement_solver.resolve_collisions(str(pcb), min_clearance_mm=0.5)
            self.assertEqual(res["status"], "ok")
            self.assertGreater(res["moved_count"], 0)
            self.assertNotIn("H1", res["moved_refs"])

            after_mech = pcb_inspector.check_mechanical_fit(str(pcb))
            self.assertEqual(len(after_mech["courtyard_collisions"]), 0)

            auto_res = server.pcb_layout(action="auto_place", pcb_path=str(pcb))
            self.assertEqual(auto_res["status"], "ok")
            self.assertIn("orientation_opt", auto_res)

    def test_fab_presets_available(self) -> None:
        for preset in ("jlcpcb_2layer", "jlcpcb_4layer", "pcbway_2layer", "pcbway_4layer"):
            self.assertIn(preset, electrical_editor.NETCLASS_PRESETS)

    def test_export_jlcpcb_bom_cpl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "board.kicad_pcb"
            out = Path(tmp) / "mfg"
            pcb.write_text(_sample_board_sexpr(), encoding="utf-8")

            res = server.export_project(target_path=str(pcb), output_path=str(out), export_type="jlcpcb_bom_cpl")
            self.assertEqual(res["status"], "ok")
            bom_path = Path(res["bom_path"])
            cpl_path = Path(res["cpl_path"])
            self.assertTrue(bom_path.is_file())
            self.assertTrue(cpl_path.is_file())

            with bom_path.open(encoding="utf-8") as f:
                bom_rows = list(csv.reader(f))
            self.assertEqual(bom_rows[0], ["Comment", "Designator", "Footprint", "LCSC Part #"])
            # R1 and R2 should be grouped together with LCSC C17414, H1 excluded
            r_rows = [r for r in bom_rows[1:] if "R1" in r[1]]
            self.assertEqual(len(r_rows), 1)
            self.assertEqual(r_rows[0][1], "R1,R2")
            self.assertEqual(r_rows[0][3], "C17414")
            self.assertFalse(any("H1" in r[1] for r in bom_rows[1:]))

            with cpl_path.open(encoding="utf-8") as f:
                cpl_rows = list(csv.reader(f))
            self.assertEqual(cpl_rows[0], ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
            self.assertEqual(len(cpl_rows) - 1, 3)

    def test_trajectory_logger_records_reward_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "board.kicad_pcb"
            pcb.write_text(_sample_board_sexpr(), encoding="utf-8")

            rc = run_tool.main([
                "pcb_layout",
                "--record-trajectory",
                "--session-id",
                "unit_test",
                "--args",
                json.dumps({"action": "resolve_collisions", "pcb_path": str(pcb)}),
            ])
            self.assertEqual(rc, 0)
            traj_file = Path(tmp) / "output" / "trajectories" / "unit_test.jsonl"
            self.assertTrue(traj_file.is_file())
            lines = traj_file.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["tool"], "pcb_layout")
            self.assertGreater(rec["reward_delta"], 0.0)


if __name__ == "__main__":
    unittest.main()
