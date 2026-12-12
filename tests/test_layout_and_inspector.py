"""Edge-case unit tests for footprint inspection, center anchor placement, edge audit, ratsnest, silkscreen, and lock staging."""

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
import server


def _write_test_libs(base_dir: Path) -> tuple[Path, Path, Path]:
    """Create sample `.kicad_mod` files inside `.pretty` libraries for testing."""
    audio_lib = base_dir / "Connector_Audio.pretty"
    hdr_lib = base_dir / "Connector_PinSocket_2.54mm.pretty"
    smd_lib = base_dir / "Capacitor_SMD.pretty"
    audio_lib.mkdir(parents=True, exist_ok=True)
    hdr_lib.mkdir(parents=True, exist_ok=True)
    smd_lib.mkdir(parents=True, exist_ok=True)

    jack_fp = audio_lib / "Jack_3.5mm_TRS.kicad_mod"
    jack_fp.write_text(
        '(footprint "Jack_3.5mm_TRS"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 6 0) (layer "F.SilkS") (uuid "11111111-1111-1111-1111-111111111101") (effects (font (size 0.7 0.7) (thickness 0.1))))\n'
        '\t(property "Value" "Jack" (at 6 0) (layer "F.Fab") (uuid "11111111-1111-1111-1111-111111111102") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(fp_text user "PCB edge" (at 12 0) (layer "Cmts.User") (uuid "11111111-1111-1111-1111-111111111103") (effects (font (size 0.8 0.8) (thickness 0.12))))\n'
        '\t(fp_rect (start 0 -3) (end 12 3) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "11111111-1111-1111-1111-111111111104"))\n'
        '\t(pad "1" thru_hole rect (at 0 0) (size 1.6 1.6) (drill 0.9) (layers "*.Cu" "*.Mask") (uuid "11111111-1111-1111-1111-111111111105"))\n'
        '\t(pad "2" thru_hole circle (at 5 -2) (size 1.6 1.6) (drill 0.9) (layers "*.Cu" "*.Mask") (uuid "11111111-1111-1111-1111-111111111106"))\n'
        '\t(pad "3" thru_hole circle (at 9 2) (size 1.6 1.6) (drill 0.9) (layers "*.Cu" "*.Mask") (uuid "11111111-1111-1111-1111-111111111107"))\n'
        ')\n',
        encoding="utf-8",
    )

    pads = []
    for r in range(2):
        for c in range(2):
            idx = r * 2 + c + 1
            pads.append(
                f'\t(pad "{idx}" thru_hole circle (at {c * 2.54:g} {r * 2.54:g}) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask") (uuid "22222222-2222-2222-2222-22222222220{idx}"))'
            )
    hdr_fp = hdr_lib / "PinSocket_2x02_P2.54mm.kicad_mod"
    hdr_fp.write_text(
        '(footprint "PinSocket_2x02_P2.54mm"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 1.27 1.27) (layer "F.SilkS") (uuid "22222222-2222-2222-2222-222222222211") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "HDR" (at 1.27 1.27) (layer "F.Fab") (uuid "22222222-2222-2222-2222-222222222212") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(fp_rect (start -1.27 -1.27) (end 3.81 3.81) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "22222222-2222-2222-2222-222222222213"))\n'
        + "\n".join(pads)
        + "\n)\n",
        encoding="utf-8",
    )

    smd_fp = smd_lib / "C_0805.kicad_mod"
    smd_fp.write_text(
        '(footprint "C_0805"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 0 0) (layer "F.SilkS") (uuid "33333333-3333-3333-3333-333333333301") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "100nF" (at 0 0) (layer "F.Fab") (uuid "33333333-3333-3333-3333-333333333302") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(fp_rect (start -1.68 -0.95) (end 1.68 0.95) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "33333333-3333-3333-3333-333333333303"))\n'
        '\t(pad "1" smd roundrect (at -0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "33333333-3333-3333-3333-333333333304"))\n'
        '\t(pad "2" smd roundrect (at 0.95 0) (size 1.0 1.25) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "33333333-3333-3333-3333-333333333305"))\n'
        ')\n',
        encoding="utf-8",
    )
    return jack_fp, hdr_fp, smd_fp


class TestLayoutAndInspectorEdgeCases(unittest.TestCase):
    """Test footprint_info, center anchor across rotations/flips, edge audit, ratsnest, validation errors, and lock staging."""

    def test_footprint_info_missing_and_valid(self) -> None:
        """Verify `inspect_footprint_files` returns partial status on missing files and exact geometry on valid files."""
        with TemporaryDirectory() as tmp:
            jack_fp, hdr_fp, _ = _write_test_libs(Path(tmp))
            res = pcb_inspector.inspect_footprint_files([str(jack_fp), str(hdr_fp), str(Path(tmp) / "missing.kicad_mod")])
            self.assertEqual(res["status"], "partial")
            self.assertEqual(res["count"], 2)
            self.assertEqual(len(res["errors"]), 1)
            self.assertEqual(res["footprints"][0]["qualified_name"], "Connector_Audio:Jack_3.5mm_TRS")
            self.assertEqual(res["footprints"][0]["center_offset"], [5.6, 0.0])
            self.assertEqual(res["footprints"][0]["pcb_edge_direction"]["cardinal"], "right (+X)")
            self.assertAlmostEqual(res["footprints"][1]["min_pad_gap_mm"], 0.84, places=2)

    def test_center_anchor_rotations_flip_and_edge_orientation(self) -> None:
        """Verify `anchor='center'` aligns bbox center across 0/90/180/270 deg + B.Cu flip and catches sideways connectors."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "PlaceTest", 60.0, 50.0, layers=2, overwrite=True)
            pcb_path = proj["files"][0]
            jack_fp, _, smd_fp = _write_test_libs(tdir / "libs")

            add_res = pcb_editor.add_footprints_to_pcb(
                pcb_path,
                [
                    {"fp_path": str(jack_fp), "reference": "J_AUDIO1", "x": 53.0, "y": 25.0, "rotation": 90.0, "anchor": "center"},
                    {"fp_path": str(smd_fp), "reference": "C_USB1", "x": 20.0, "y": 25.0, "anchor": "center", "flip": True},
                ],
            )
            self.assertEqual(add_res["status"], "ok")

            layout = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
            c_usb = next(f for f in layout["footprints"] if f["reference"] == "C_USB1")
            self.assertEqual(c_usb["layer"], "B.Cu")
            j_aud = next(f for f in layout["footprints"] if f["reference"] == "J_AUDIO1")
            self.assertAlmostEqual((j_aud["bbox"]["min_x"] + j_aud["bbox"]["max_x"]) * 0.5, 53.0, places=2)
            self.assertAlmostEqual((j_aud["bbox"]["min_y"] + j_aud["bbox"]["max_y"]) * 0.5, 25.0, places=2)

            mech_bad = pcb_inspector.check_mechanical_fit(pcb_path)
            checked_refs = [c["reference"] for c in mech_bad["edge_interface_orientation_audit"]]
            self.assertNotIn("C_USB1", checked_refs)
            self.assertIn("J_AUDIO1", checked_refs)
            j_audit = next(c for c in mech_bad["edge_interface_orientation_audit"] if c["reference"] == "J_AUDIO1")
            self.assertTrue(j_audit["facing_sideways"])
            self.assertFalse(j_audit["passed"])

            for angle in (0.0, 180.0, 270.0):
                pcb_editor.edit_pcb_layout(
                    pcb_path,
                    footprint_placements={"J_AUDIO1": {"x": 53.5, "y": 25.0, "rotation": angle, "anchor": "center"}},
                )
                l_rot = pcb_inspector.inspect_pcb_layout(pcb_path, compact=False)
                j_rot = next(f for f in l_rot["footprints"] if f["reference"] == "J_AUDIO1")
                self.assertAlmostEqual((j_rot["bbox"]["min_x"] + j_rot["bbox"]["max_x"]) * 0.5, 53.5, places=2)
                self.assertAlmostEqual((j_rot["bbox"]["min_y"] + j_rot["bbox"]["max_y"]) * 0.5, 25.0, places=2)

            pcb_editor.edit_pcb_layout(
                pcb_path,
                footprint_placements={"J_AUDIO1": {"x": 53.5, "y": 25.0, "rotation": 0.0, "anchor": "center"}},
            )
            mech_ok = pcb_inspector.check_mechanical_fit(pcb_path)
            j_ok = next(c for c in mech_ok["edge_interface_orientation_audit"] if c["reference"] == "J_AUDIO1")
            self.assertTrue(j_ok["passed"])

    def test_ratsnest_crossings_and_empty_board(self) -> None:
        """Verify `analyze_ratsnest` handles empty boards and detects explicit airwire crossings."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "RatsTest", 50.0, 50.0, layers=2, overwrite=True)
            pcb_path = proj["files"][0]
            r_empty = pcb_inspector.analyze_ratsnest(pcb_path)
            self.assertEqual(r_empty["net_count"], 0)
            self.assertEqual(r_empty["airwire_crossing_count"], 0)

            _, _, smd_fp = _write_test_libs(tdir / "libs")
            pcb_editor.add_footprints_to_pcb(
                pcb_path,
                [
                    {"fp_path": str(smd_fp), "reference": "C1", "x": 10.0, "y": 10.0},
                    {"fp_path": str(smd_fp), "reference": "C2", "x": 30.0, "y": 30.0},
                    {"fp_path": str(smd_fp), "reference": "C3", "x": 10.0, "y": 30.0},
                    {"fp_path": str(smd_fp), "reference": "C4", "x": 30.0, "y": 10.0},
                ],
            )
            electrical_editor.add_nets_to_pcb(pcb_path, ["NET_A", "NET_B"])
            electrical_editor.assign_pad_nets(
                pcb_path,
                [
                    {"reference": "C1", "pad": "1", "net": "NET_A"},
                    {"reference": "C2", "pad": "1", "net": "NET_A"},
                    {"reference": "C3", "pad": "1", "net": "NET_B"},
                    {"reference": "C4", "pad": "1", "net": "NET_B"},
                ],
            )
            rats = pcb_inspector.analyze_ratsnest(pcb_path)
            self.assertEqual(rats["net_count"], 2)
            self.assertGreaterEqual(rats["airwire_crossing_count"], 1)
            self.assertTrue(rats["crossing_component_pairs"])

    def test_invalid_keys_silkscreen_cleanup_and_lock_staging(self) -> None:
        """Verify validation rejects bogus outline/placement keys, global silkscreen clears overlaps, and `.lck` forces staging."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "EdgeTest", 50.0, 50.0, layers=2, overwrite=True)
            pcb_path = Path(proj["files"][0])
            _, _, smd_fp = _write_test_libs(tdir / "libs")
            pcb_editor.add_footprints_to_pcb(
                str(pcb_path),
                [
                    {"fp_path": str(smd_fp), "reference": "C1", "x": 20.0, "y": 20.0},
                    {"fp_path": str(smd_fp), "reference": "C2", "x": 20.0, "y": 23.0},
                ],
            )
            dup = pcb_editor.add_footprints_to_pcb(
                str(pcb_path),
                [{"fp_path": str(smd_fp), "reference": "C1", "x": 30.0, "y": 30.0}],
            )
            self.assertEqual(dup["status"], "error")

            with self.assertRaises(ValueError):
                pcb_editor.edit_pcb_layout(str(pcb_path), board_outline={"bogus": 1})
            with self.assertRaises(ValueError):
                pcb_editor.edit_pcb_layout(str(pcb_path), footprint_placements={"C1": {"bogus": 1}})

            clean = pcb_editor.edit_pcb_layout(str(pcb_path), clean_silkscreen=True)
            self.assertEqual(clean["status"], "ok")
            sa = pcb_inspector.inspect_pcb_layout(str(pcb_path), compact=True)["silkscreen_audit"]
            self.assertEqual(sa["undersized_text_count"], 0)
            self.assertEqual(sa["pad_overlap_warnings_count"], 0)

            lock_file = pcb_path.parent / f"~{pcb_path.name}.lck"
            lock_file.write_text("locked", encoding="utf-8")
            staged = pcb_editor.edit_pcb_layout(
                str(pcb_path),
                footprint_placements={"C1": {"x": 25.0, "y": 20.0}},
            )
            self.assertEqual(staged["status"], "ok_staged")
            self.assertNotEqual(Path(staged["saved_path"]).resolve(), pcb_path.resolve())
            self.assertTrue(Path(staged["saved_path"]).is_file())

    def test_dry_run_diff_and_atomic_backup(self) -> None:
        """Verify `dry_run=True` returns a diff preview without modifying disk, and real writes create `.bak` backups."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "DryRunTest", 50.0, 40.0, layers=2, overwrite=True)
            pcb_path = Path(proj["files"][0])
            _, _, smd_fp = _write_test_libs(tdir / "libs")
            add_footprint = {"fp_path": str(smd_fp), "reference": "C1", "x": 15.0, "y": 15.0}
            before_add = pcb_path.read_text(encoding="utf-8")
            add_preview = server.pcb_layout(
                action="add",
                pcb_path=str(pcb_path),
                footprints=[add_footprint],
                dry_run=True,
            )
            self.assertEqual(add_preview["status"], "dry_run")
            self.assertGreater(add_preview["diff_summary"]["added_lines"], 0)
            self.assertEqual(pcb_path.read_text(encoding="utf-8"), before_add)

            server.pcb_layout(action="add", pcb_path=str(pcb_path), footprints=[add_footprint])
            before = pcb_path.read_text(encoding="utf-8")

            dry = pcb_editor.edit_pcb_layout(
                str(pcb_path),
                footprint_placements={"C1": {"x": 25.0, "y": 25.0}},
                dry_run=True,
            )
            self.assertEqual(dry["status"], "dry_run")
            self.assertFalse(dry["modified_in_place"])
            self.assertGreater(dry["diff_summary"]["added_lines"], 0)
            self.assertEqual(pcb_path.read_text(encoding="utf-8"), before)

            real = pcb_editor.edit_pcb_layout(
                str(pcb_path),
                footprint_placements={"C1": {"x": 25.0, "y": 25.0}},
                dry_run=False,
            )
            self.assertEqual(real["status"], "ok")
            self.assertTrue(real["backup_path"] and Path(real["backup_path"]).is_file())
            self.assertEqual(Path(real["backup_path"]).read_text(encoding="utf-8"), before)

    def test_4layer_stackup_tht_internal_plane_and_analog_tht_protection(self) -> None:
        """Verify 4-layer copper detection, THT internal-plane connectivity, and analog THT preservation metadata."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = project_generator.create_kicad_project(str(tdir / "p"), "Audio4L", 60.0, 50.0, layers=4, overwrite=True)
            pcb_path = Path(proj["files"][0])
            jack_fp, hdr_fp, _ = _write_test_libs(tdir / "libs")
            pcb_editor.add_footprints_to_pcb(
                str(pcb_path),
                [
                    {"fp_path": str(jack_fp), "reference": "J_HP", "value": "3.5mm_TRS", "x": 52.0, "y": 25.0, "anchor": "center"},
                    {"fp_path": str(hdr_fp), "reference": "C_HP_L", "value": "100uF_16V", "x": 25.0, "y": 25.0, "anchor": "center"},
                ],
            )
            electrical_editor.add_nets_to_pcb(str(pcb_path), ["GND", "AUDIO_L"])
            electrical_editor.assign_pad_nets(
                str(pcb_path),
                [
                    {"reference": "J_HP", "pad": "1", "net": "GND"},
                    {"reference": "C_HP_L", "pad": "1", "net": "GND"},
                    {"reference": "J_HP", "pad": "2", "net": "AUDIO_L"},
                    {"reference": "C_HP_L", "pad": "2", "net": "AUDIO_L"},
                ],
            )
            filled_in1 = (
                '\t(zone (net "GND") (net_name "GND") (layer "In1.Cu") (uuid "99999999-9999-9999-9999-999999999999")\n'
                "\t\t(polygon (pts (xy 1 1) (xy 59 1) (xy 59 49) (xy 1 49)))\n"
                "\t\t(filled_polygon (layer \"In1.Cu\") (pts (xy 1 1) (xy 59 1) (xy 59 49) (xy 1 49)))\n"
                "\t)\n"
            )
            raw_pcb = pcb_path.read_text(encoding="utf-8")
            end_i = raw_pcb.rfind(")")
            pcb_path.write_text(raw_pcb[:end_i] + filled_in1 + ")\n", encoding="utf-8")

            layout = pcb_inspector.inspect_pcb_layout(str(pcb_path), compact=True)
            self.assertEqual(layout["board_stackup"]["layer_count"], 4)
            self.assertEqual(layout["board_stackup"]["copper_layers"], ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
            self.assertIn("C_HP_L", layout["mounting_technology"]["protected_analog_tht_refs"])
            self.assertIn("J_HP", layout["mounting_technology"]["protected_analog_tht_refs"])

            unrouted_gnd = pcb_inspector.find_unrouted_pads(str(pcb_path), net_filter="GND")
            self.assertTrue(unrouted_gnd["passed"], unrouted_gnd)
            self.assertEqual(unrouted_gnd["counts"]["routed_by_internal_plane_count"], 2)
            self.assertEqual(unrouted_gnd["counts"]["zone_only_count"], 0)


if __name__ == "__main__":
    unittest.main()
