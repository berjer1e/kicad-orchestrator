"""Comprehensive v2.0 verification suite: all 18 audit fixes, spatial vision, and Zero-Python Brownfield E2E benchmark."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_REPO_ROOT = Path(__file__).resolve().parent.parent
_MCP_DIR = _REPO_ROOT / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import electrical_editor
import manufacturing_export
import pcb_editor
import pcb_inspector
import server
import spatial_index
import specctra_bridge
from core.backend import KiCadIPCBackend
from core.rule_engine import audit_diff_pairs, audit_return_paths, collect_compact_metrics


def _write_r0805(fp_dir: Path, name: str = "R_0805") -> Path:
    fp = fp_dir / f"{name}.kicad_mod"
    fp.write_text(
        f'(footprint "{name}"\n'
        f'\t(layer "F.Cu")\n'
        f'\t(property "Reference" "REF**" (at 0 -1.5 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
        f'\t(property "Value" "10k" (at 0 1.5 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
        f'\t(fp_rect (start -1.6 -0.95) (end 1.6 0.95) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd"))\n'
        f'\t(pad "1" smd roundrect (at -0.95 0) (size 1.0 1.3) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        f'\t(pad "2" smd roundrect (at 0.95 0) (size 1.0 1.3) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        f')\n',
        encoding="utf-8",
    )
    return fp


def _write_tht_hdr(fp_dir: Path, name: str = "PinHeader_1x02") -> Path:
    fp = fp_dir / f"{name}.kicad_mod"
    fp.write_text(
        f'(footprint "{name}"\n'
        f'\t(layer "F.Cu")\n'
        f'\t(property "Reference" "J**" (at 0 -2.2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
        f'\t(property "Value" "HDR2" (at 0 2.2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
        f'\t(fp_rect (start -2.5 -1.5) (end 2.5 1.5) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd"))\n'
        f'\t(pad "1" thru_hole roundrect (at -1.27 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask"))\n'
        f'\t(pad "2" thru_hole circle (at 1.27 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask"))\n'
        f')\n',
        encoding="utf-8",
    )
    return fp


def _write_m3_hole(fp_dir: Path) -> Path:
    fp = fp_dir / "MountingHole_M3.kicad_mod"
    fp.write_text(
        '(footprint "MountingHole_M3"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "H**" (at 0 -3.5 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "M3" (at 0 3.5 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask"))\n'
        ')\n',
        encoding="utf-8",
    )
    return fp


class TestV2AuditFixesAndSpatialVision(unittest.TestCase):
    """Verify every P0/P1/P2 audit fix (#1-#18) plus spatial_index.py."""

    def test_block_a_rl_trajectory_real_drc_errors_lock_fix_compact_audit_and_widen(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj_dir = tdir / "BlockA"
            proj = server.project(action="create", project_dir=str(proj_dir), project_name="BlockA", width_mm=60, height_mm=40)
            pcb = proj["files"][0]
            r_fp = _write_r0805(tdir)

            # #8: ~BlockA.kicad_pro.lck MUST NOT block editing BlockA.kicad_pcb!
            pro_lck = proj_dir / "~BlockA.kicad_pro.lck"
            pro_lck.write_text("project manager", encoding="utf-8")
            lck_info = pcb_inspector.check_kicad_lock_files(pcb)
            self.assertFalse(lck_info["target_locked"])
            self.assertTrue(lck_info["project_manager_open"])

            old_log = os.environ.get("KICAD_MCP_TRAJECTORY_LOG")
            old_drc = os.environ.get("KICAD_MCP_TRAJECTORY_INCLUDE_DRC")
            old_sess = os.environ.get("KICAD_MCP_TRAJECTORY_SESSION")
            os.environ["KICAD_MCP_TRAJECTORY_LOG"] = "1"
            os.environ["KICAD_MCP_TRAJECTORY_INCLUDE_DRC"] = "1"
            os.environ["KICAD_MCP_TRAJECTORY_SESSION"] = "unit_block_a"
            try:
                add_res = server.pcb_layout(
                    action="add",
                    pcb_path=pcb,
                    footprints=[
                        {"fp_path": str(r_fp), "reference": "R1", "x": 15, "y": 20},
                        {"fp_path": str(r_fp), "reference": "R2", "x": 45, "y": 20},
                    ],
                )
                self.assertEqual(add_res["status"], "ok")
                self.assertTrue(add_res["modified_in_place"])

                server.pcb_nets(action="declare", pcb_path=pcb, nets=["/+5V_MAIN", "/GND"])
                server.pcb_nets(
                    action="assign",
                    pcb_path=pcb,
                    assignments=[
                        {"reference": "R1", "pad": "1", "net": "/+5V_MAIN"},
                        {"reference": "R1", "pad": "2", "net": "/GND"},
                        {"reference": "R2", "pad": "1", "net": "/+5V_MAIN"},
                        {"reference": "R2", "pad": "2", "net": "/GND"},
                    ],
                )
                # Intentionally route two touching foreign-net traces to trigger real KiCad DRC clearance error!
                server.pcb_traces(
                    action="edit",
                    pcb_path=pcb,
                    options={
                        "add_segments": [
                            {"start": [14.05, 20.0], "end": [44.05, 20.0], "width": 0.18, "layer": "F.Cu", "net": "/+5V_MAIN"},
                            {"start": [15.95, 20.0], "end": [45.95, 20.0], "width": 0.25, "layer": "F.Cu", "net": "/GND"},
                        ]
                    },
                )
                # #2: Verify collect_compact_metrics(include_drc=True) reports real non-zero drc_errors!
                m_bad = collect_compact_metrics(pcb, include_drc=True)
                self.assertIsNotNone(m_bad)
                self.assertGreater(m_bad.drc_errors, 0, "drc_errors must not silently report 0 on real DRC errors!")

                # #1: Verify server.py wrote trajectory JSONL records automatically!
                traj_file = proj_dir / "output" / "trajectories" / "unit_block_a.jsonl"
                self.assertTrue(traj_file.is_file(), "server.py must emit trajectory JSONL when KICAD_MCP_TRAJECTORY_LOG=1")
                rows = [json.loads(ln) for ln in traj_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertGreaterEqual(len(rows), 3)
                last_row = rows[-1]
                self.assertEqual(last_row["tool"], "pcb_traces")
                self.assertGreater(last_row["metrics_after"]["drc_errors"], 0)

                # #10: Compact audit stays slim while preserving metrics, findings, next_actions, and critical_nets
                aud_compact = server.pcb_audit(pcb_path=pcb, check="all", compact=True)
                self.assertTrue(aud_compact["compact"])
                self.assertNotIn("ratsnest", aud_compact)
                self.assertIn("metrics", aud_compact)
                self.assertIn("next_actions", aud_compact)
                aud_full = server.pcb_audit(pcb_path=pcb, check="all", compact=False)
                self.assertIn("ratsnest", aud_full)

                # #9: pcb_traces(action="widen", nets=["/+5V_MAIN"]) actually widens without explicit net_widths!
                server.pcb_traces(action="clear", pcb_path=pcb, options={"clear_all": True})
                server.pcb_traces(
                    action="edit",
                    pcb_path=pcb,
                    options={
                        "add_segments": [
                            {"start": [14.05, 20.0], "end": [14.05, 12.0], "width": 0.20, "layer": "F.Cu", "net": "/+5V_MAIN"},
                            {"start": [14.05, 12.0], "end": [44.05, 12.0], "width": 0.20, "layer": "F.Cu", "net": "/+5V_MAIN"},
                            {"start": [44.05, 12.0], "end": [44.05, 20.0], "width": 0.20, "layer": "F.Cu", "net": "/+5V_MAIN"},
                        ]
                    },
                )
                server.pcb_nets(action="set_netclasses", pcb_path=pcb, preset="jlcpcb_2layer")
                w_res = server.pcb_traces(action="widen", pcb_path=pcb, nets=["/+5V_MAIN"])
                self.assertEqual(w_res["status"], "ok")
                self.assertGreater(w_res["updated_segments"], 0)

                # Direct PCB lock (~BlockA.kicad_pcb.lck) MUST still force safe staging!
                pcb_lck = proj_dir / "~BlockA.kicad_pcb.lck"
                pcb_lck.write_text("pcbnew active", encoding="utf-8")
                staged = server.pcb_layout(action="update", pcb_path=pcb, footprint_placements={"R1": {"x": 16, "y": 20}})
                self.assertEqual(staged["status"], "ok_staged")
                self.assertFalse(staged["modified_in_place"])
            finally:
                for k, v in (
                    ("KICAD_MCP_TRAJECTORY_LOG", old_log),
                    ("KICAD_MCP_TRAJECTORY_INCLUDE_DRC", old_drc),
                    ("KICAD_MCP_TRAJECTORY_SESSION", old_sess),
                ):
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_block_b_slash_netclasses_fab_presets_and_full_dsn_export(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "BlockB"), project_name="BlockB", layers=4, stackup_preset="jlcpcb_4layer_7628", width_mm=80, height_mm=50)
            pcb = proj["files"][0]
            r_fp = _write_r0805(tdir)
            server.pcb_layout(
                action="set_outline",
                pcb_path=pcb,
                board_outline={
                    "x": 0, "y": 0, "width": 80, "height": 50,
                    "cutouts": [{"type": "rect", "min_x": 35, "min_y": 15, "max_x": 45, "max_y": 35}],
                },
            )
            server.pcb_layout(
                action="add",
                pcb_path=pcb,
                footprints=[
                    {"fp_path": str(r_fp), "reference": "R1", "x": 15, "y": 25},
                    {"fp_path": str(r_fp), "reference": "R2", "x": 65, "y": 25},
                ],
            )
            server.pcb_zones(
                action="add_keepout",
                pcb_path=pcb,
                keepout_zones=[{"name": "L48V_KO", "min_x": 5, "min_y": 5, "max_x": 12, "max_y": 12, "layers": ["B.Cu"]}],
            )
            server.pcb_nets(action="declare", pcb_path=pcb, nets=["/+48V_RAW", "/+12VA", "/+5V_MAIN", "/GND", "/USB_DP"])
            server.pcb_nets(
                action="assign",
                pcb_path=pcb,
                assignments=[
                    {"reference": "R1", "pad": "1", "net": "/+48V_RAW"},
                    {"reference": "R2", "pad": "1", "net": "/+48V_RAW"},
                    {"reference": "R1", "pad": "2", "net": "/GND"},
                    {"reference": "R2", "pad": "2", "net": "/GND"},
                ],
            )
            # #3 & #4: jlcpcb_4layer has DiffPair_90/100/RF_50 AND slash-prefixed nets match Power_High/Power!
            server.pcb_nets(
                action="set_netclasses",
                pcb_path=pcb,
                preset="jlcpcb_4layer",
                min_track_width_mm=0.15,
                custom_rules=[
                    {"name": "HV_Phantom", "condition": "A.NetName.matches('*+48V*')", "constraint": "clearance", "min": "0.55mm"}
                ],
            )
            resolved = electrical_editor.resolve_netclasses_from_pro(pcb, ["/+48V_RAW", "/+12VA", "/+5V_MAIN", "/GND", "/USB_DP"])
            self.assertAlmostEqual(resolved["/+12VA"]["track_width"], 0.80, places=2)
            self.assertAlmostEqual(resolved["/+5V_MAIN"]["track_width"], 0.40, places=2)
            self.assertAlmostEqual(resolved["/GND"]["track_width"], 0.40, places=2)
            self.assertAlmostEqual(resolved["/USB_DP"]["track_width"], 0.19, places=2)
            self.assertGreaterEqual(resolved["/+48V_RAW"]["clearance"], 0.55)

            # #5: DSN must export cutout, keepout, HV clearance (570um), 1-pin __OBS_* obstacles, and route_layers!
            dsn_path = tdir / "block_b.dsn"
            meta = specctra_bridge.export_specctra_dsn(
                pcb,
                dsn_path,
                route_layers=["F.Cu", "B.Cu"],
                exclude_nets={"/GND"},
            )
            dsn_txt = dsn_path.read_text(encoding="utf-8")
            self.assertEqual(meta["cutout_count"], 1)
            self.assertEqual(meta["keepout_count"], 1)
            self.assertEqual(meta["obstacle_pin_count"], 2)  # R1.2 & R2.2 (/GND excluded -> 1-pin obstacles)
            self.assertIn('(keepout "cutout_0"', dsn_txt)
            self.assertIn("L48V_KO_B.Cu", dsn_txt)
            self.assertIn("(clearance 570)", dsn_txt)
            self.assertIn("(class Plane_Obstacles", dsn_txt)
            self.assertIn("(layer In1.Cu (type power)", dsn_txt)
            self.assertIn("(layer In2.Cu (type power)", dsn_txt)

    def test_block_c_brownfield_schematic_crud_tht_collisions_mirror_and_mouse_bites(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj_dir = tdir / "BlockC"
            proj = server.project(action="create", project_dir=str(proj_dir), project_name="BlockC", width_mm=90, height_mm=50)
            pcb, sch = proj["files"][0], proj["files"][1]

            # Create schematic with R1, R2, R3
            server.schematic(
                action="create",
                sch_path=sch,
                project_name="BlockC",
                components=[
                    {"reference": "R1", "value": "10k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0805_2012Metric", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                    {"reference": "R2", "value": "10k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0805_2012Metric", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                    {"reference": "R3", "value": "1k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0805_2012Metric", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                ],
                nets=[
                    {"name": "SIG_A", "connections": ["R1.1", "R2.1"]},
                    {"name": "GND", "connections": ["R1.2", "R2.2", "R3.2"]},
                    {"name": "DEAD_NET", "connections": ["R3.1"]},
                ],
            )
            # #6: Remove R3 cleanly — attached wires & DEAD_NET label must disappear (0 ERC errors!)
            server.schematic(action="remove", sch_path=sch, project_name="BlockC", remove_references=["R3"])
            sch_after_rm = Path(sch).read_text(encoding="utf-8")
            self.assertNotIn('"R3"', sch_after_rm)
            self.assertNotIn('"DEAD_NET"', sch_after_rm)

            # #7: Edit R2 properties + relabel pin + append R4 wired directly to EXISTING R1.1!
            ed = server.schematic(
                action="edit",
                sch_path=sch,
                edits={
                    "update_properties": {"R2": {"Value": "20k_0.1%", "LCSC": "C17514"}},
                    "relabel_pins": {"R2.1": "SIG_B"},
                },
            )
            self.assertEqual(ed["status"], "ok", ed)
            server.schematic(
                action="append",
                sch_path=sch,
                project_name="BlockC",
                components=[
                    {"reference": "R4", "value": "4.7k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0805_2012Metric", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                ],
                nets=[
                    {"name": "SIG_B", "connections": ["R4.1", "R1.1"]},
                    {"name": "GND", "connections": ["R4.2"]},
                ],
            )
            # #16: Repeated add_power & add_subsheet auto-offset Y without overlapping at (25.4, 25.4)
            server.schematic(action="add_power", sch_path=sch, project_name="BlockC", power_nets=["GND"], add_pwr_flag=True)
            server.schematic(action="add_power", sch_path=sch, project_name="BlockC", power_nets=["+5V"], add_pwr_flag=True)
            s1 = server.schematic(action="add_subsheet", sch_path=sch, sheet_name="SubA", sheet_file="sub_a.kicad_sch", pins=[{"name": "IN", "direction": "input"}])
            s2 = server.schematic(action="add_subsheet", sch_path=sch, sheet_name="SubB", sheet_file="sub_b.kicad_sch", pins=[{"name": "OUT", "direction": "output"}])
            self.assertEqual(s1["status"], "ok")
            self.assertEqual(s2["status"], "ok")
            sch_info = server.schematic(action="read", sch_path=sch, compact=False)
            self.assertEqual(sch_info["subsheet_count"], 2)
            pwr_ys = [p["at"][1] for p in sch_info["power_symbols"]]
            self.assertGreater(len(set(pwr_ys)), 1, "Repeated add_power calls must auto-offset Y!")

            # #11: Cross-layer THT collision check (F.Cu THT J1 vs B.Cu SMD R1 placed at identical XY!)
            r_fp = _write_r0805(tdir)
            j_fp = _write_tht_hdr(tdir)
            h_fp = _write_m3_hole(tdir)
            server.pcb_layout(
                action="set_outline",
                pcb_path=pcb,
                board_outline={
                    "x": 0, "y": 0, "width": 90, "height": 50,
                    "mouse_bites": {"axis": "vertical", "gap_start_mm": 60, "gap_width_mm": 5, "tab_positions_mm": [15, 35], "tab_width_mm": 6},
                },
            )
            # #12: B.SilkS text must automatically include (justify mirror)!
            server.pcb_layout(
                action="graphics",
                pcb_path=pcb,
                graphics=[{"type": "text", "text": "BACK_LBL", "x": 20, "y": 10, "layer": "B.SilkS"}],
            )
            # #13: board_only=True mounting hole + THT J1 + overlapping B.Cu R1
            server.pcb_layout(
                action="add",
                pcb_path=pcb,
                footprints=[
                    {"fp_path": str(j_fp), "reference": "J1", "x": 30, "y": 25},
                    {"fp_path": str(r_fp), "reference": "R1", "x": 30, "y": 25, "layer": "B.Cu"},
                    {"fp_path": str(h_fp), "reference": "H1", "x": 5, "y": 5, "board_only": True},
                ],
            )
            pcb_txt = Path(pcb).read_text(encoding="utf-8")
            self.assertIn("(justify mirror)", pcb_txt)
            self.assertIn("MouseBites:Breakaway_Tabs", pcb_txt)
            self.assertIn("(attr board_only exclude_from_pos_files exclude_from_bom)", pcb_txt)

            rc = server.pcb_placement(action="resolve_collisions", pcb_path=pcb, pinned_refs=["J1", "H1", "MB_TABS"])
            self.assertGreaterEqual(rc["moved_count"], 1, "B.Cu SMD R1 overlapping F.Cu THT J1 MUST be separated!")

    def test_block_d_ipc_flip_center_spatial_vision_crop_and_jlcpcb_cpl(self) -> None:
        # #14: Mock KiCadIPCBackend: flip ONLY when needed + anchor='center' via get_item_bounding_box
        class _Vec:
            def __init__(self, x: float, y: float) -> None:
                self.x, self.y = x, y

        class _Box:
            def __init__(self, cx: float, cy: float) -> None:
                self._c = _Vec(cx, cy)

            def center(self) -> _Vec:
                return self._c

        class _Fp:
            def __init__(self, ref: str, layer: int, pos: tuple[float, float], bbox_c: tuple[float, float]) -> None:
                self.reference = ref
                self.layer = layer
                self.position = pos
                self.orientation = 0.0
                self._bbox = _Box(*bbox_c)

        class _Board:
            def __init__(self, fps: list[_Fp]) -> None:
                self._fps = fps
                self.flipped_refs: list[str] = []

            def begin_commit(self):
                return object()

            def get_footprints(self):
                return self._fps

            def get_item_bounding_box(self, fp, include_text=False):
                return fp._bbox

            def update_items(self, items):
                pass

            def flip_items(self, items):
                self.flipped_refs.extend(fp.reference for fp in items)

            def push_commit(self, commit, msg):
                pass

        fp_already_back = _Fp("U_BACK", 34, (10.0, 10.0), (12.0, 10.0))  # BL_B_Cu = 34
        fp_on_front = _Fp("U_FRONT", 3, (20.0, 20.0), (22.0, 21.0))  # BL_F_Cu = 3
        board_mock = _Board([fp_already_back, fp_on_front])

        class _Client:
            def get_board(self):
                return board_mock

        be = KiCadIPCBackend()
        be.is_board_open_in_gui = lambda p: (True, _Client(), [p])  # type: ignore[method-assign]
        res_ipc = be.move_footprints(
            "dummy.kicad_pcb",
            {
                "U_BACK": {"x": 15.0, "y": 15.0, "layer": "B.Cu", "anchor": "center"},
                "U_FRONT": {"x": 30.0, "y": 30.0, "layer": "B.Cu", "anchor": "center"},
            },
        )
        self.assertEqual(res_ipc["status"], "ok")
        self.assertEqual(board_mock.flipped_refs, ["U_FRONT"], "U_BACK is already on B.Cu and must NOT be double-flipped!")
        # U_BACK origin was (10,10), bbox center was (12,10), target center (15,15) -> origin shifts by (+3, +5) = (13, 15)!
        self.assertEqual(fp_already_back.position, (13.0, 15.0))

        # Spatial Vision + 2-level tensor pyramid + crop_region grid/DRC markers + JLCPCB CPL rotations + audio diff pairs
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "BlockD"), project_name="BlockD", width_mm=60, height_mm=40)
            pcb = proj["files"][0]
            server.pcb_layout(
                action="set_outline",
                pcb_path=pcb,
                board_outline={
                    "x": 0, "y": 0, "width": 60, "height": 40,
                    "cutouts": [{"type": "rect", "min_x": 25, "min_y": 10, "max_x": 35, "max_y": 30}],
                },
            )
            sot_fp = _write_r0805(tdir, name="SOT-23")
            server.pcb_layout(
                action="add",
                pcb_path=pcb,
                footprints=[
                    {"fp_path": str(sot_fp), "reference": "Q1", "x": 12, "y": 20, "rotation": 90},
                    {"fp_path": str(sot_fp), "reference": "Q2", "x": 48, "y": 20, "rotation": 90, "layer": "B.Cu"},
                ],
            )
            # BoardSpatialIndex + 2-level pyramid (< 1 MB) + spatial digest
            sidx = spatial_index.BoardSpatialIndex(pcb)
            self.assertFalse(sidx.point_inside_board(30.0, 20.0), "Center of cutout must be outside board!")
            self.assertTrue(sidx.point_inside_board(12.0, 20.0))
            coarse = sidx.rasterize_global_coarse(resolution_mm=0.5)
            fine = sidx.rasterize_local_fine(12.0, 20.0, window_mm=20.0, resolution_mm=0.05)
            self.assertLess(coarse["memory_bytes"], 512_000)
            self.assertLess(fine["memory_bytes"], 600_000)

            dig = server.pcb_audit(pcb_path=pcb, check="spatial", ref="Q1", window_mm=20.0)
            self.assertEqual(dig["status"], "ok")
            self.assertEqual(len(dig["ascii_map"]), 20)

            # Via stitching MUST skip cutout [25..35, 10..30]!
            server.pcb_nets(action="declare", pcb_path=pcb, nets=["GND", "/XLR_HOT", "/XLR_COLD"])
            st = server.pcb_traces(action="via_stitch", pcb_path=pcb, nets=["GND"], options={"stitch_mode": "grid", "spacing_mm": 4.0})
            self.assertEqual(st["status"], "ok")
            _, tree = pcb_inspector._parse_pcb_file(pcb)
            vias = pcb_inspector._extract_vias(tree, pcb_inspector._extract_net_map(tree))
            self.assertTrue(all(not (24.5 <= v["x"] <= 35.5 and 9.5 <= v["y"] <= 30.5) for v in vias), "Stitch via landed inside cutout!")

            # Audio differential pair (_HOT/_COLD) + trombone match_length_mm
            dp = server.pcb_traces(
                action="route_diff_pair",
                pcb_path=pcb,
                trace_width_mm=0.25,
                options={
                    "net_p": "/XLR_HOT", "net_n": "/XLR_COLD",
                    "waypoints": [[6, 5], [20, 5]],
                    "gap_mm": 0.25, "match_length_mm": 16.0,
                },
            )
            self.assertEqual(dp["status"], "ok")
            self.assertGreater(dp["length_p_mm"], 14.5)
            dp_aud = server.pcb_audit(pcb_path=pcb, check="diff_pairs")
            self.assertEqual(dp_aud["pair_count"], 1)

            # Crop region SVG with mm-grid and red DRC markers
            crop_svg = tdir / "q1_crop.svg"
            cr = server.export_project(
                target_path=pcb,
                output_path=str(crop_svg),
                export_type="crop_region",
                ref="Q1",
                size_mm=16.0,
                grid_mm=2.0,
                drc_markers=[{"x": 12.0, "y": 20.0, "label": "CLR1"}],
            )
            self.assertEqual(cr["status"], "ok")
            svg_txt = crop_svg.read_text(encoding="utf-8")
            self.assertIn('id="mcp_qa_overlay"', svg_txt)
            self.assertIn("CLR1", svg_txt)

            # JLCPCB CPL rotation offsets (SOT-23: Top 90+180=270, Bottom (180-90)+180=270)
            jlc = server.export_project(target_path=pcb, output_path=str(tdir / "jlc"), export_type="jlcpcb_bom_cpl")
            self.assertEqual(jlc["status"], "ok")
            cpl_txt = Path(jlc["cpl_path"]).read_text(encoding="utf-8")
            self.assertIn("Q1,", cpl_txt)
            self.assertIn(",Top,270.0", cpl_txt)
            self.assertIn(",Bottom,270.0", cpl_txt)

    def test_zero_python_brownfield_e2e_benchmark(self) -> None:
        """Ultimate Gate: full 4-layer break-away brownfield rework using 100% MCP tools (0 external Python S-expr edits)."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj_dir = tdir / "BrownfieldBench"
            old_log = os.environ.get("KICAD_MCP_TRAJECTORY_LOG")
            old_drc = os.environ.get("KICAD_MCP_TRAJECTORY_INCLUDE_DRC")
            old_sess = os.environ.get("KICAD_MCP_TRAJECTORY_SESSION")
            os.environ["KICAD_MCP_TRAJECTORY_LOG"] = "1"
            os.environ["KICAD_MCP_TRAJECTORY_INCLUDE_DRC"] = "0"
            os.environ["KICAD_MCP_TRAJECTORY_SESSION"] = "brownfield_zero_py"
            try:
                # 1. Create 4-layer project + local footprints via MCP
                proj = server.project(
                    action="create",
                    project_dir=str(proj_dir),
                    project_name="BrownfieldBench",
                    layers=4,
                    stackup_preset="jlcpcb_4layer_7628",
                    width_mm=80,
                    height_mm=40,
                )
                pcb, sch = proj["files"][0], proj["files"][1]
                local_pretty = proj_dir / "Project_Local.pretty"
                local_pretty.mkdir(exist_ok=True)
                _write_r0805(local_pretty, "R_0805")
                _write_tht_hdr(local_pretty, "HDR2")
                h_fp = _write_m3_hole(local_pretty)
                (proj_dir / "fp-lib-table").write_text(
                    '(fp_lib_table (version 7)\n  (lib (name "Project_Local")(type "KiCad")(uri "${KIPRJMOD}/Project_Local.pretty")(options "")(descr ""))\n)\n',
                    encoding="utf-8",
                )

                # 2. Initial brownfield schematic -> remove R_OLD -> edit R2 -> append R3 wired to existing R1 -> ERC 0!
                server.schematic(
                    action="create",
                    sch_path=sch,
                    project_name="BrownfieldBench",
                    components=[
                        {"reference": "R1", "value": "10k", "lib_id": "Device:R", "footprint": "Project_Local:R_0805", "lcsc": "C17414", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                        {"reference": "R2", "value": "10k", "lib_id": "Device:R", "footprint": "Project_Local:R_0805", "lcsc": "C17414", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                        {"reference": "R_OLD", "value": "1k", "lib_id": "Device:R", "footprint": "Project_Local:R_0805", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                        {"reference": "J1", "value": "PWR", "lib_id": "Connector_Generic:Conn_01x02", "footprint": "Project_Local:HDR2", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                    ],
                    nets=[
                        {"name": "+5V_MAIN", "connections": ["J1.1", "R1.1"]},
                        {"name": "MID_OLD", "connections": ["R1.2", "R2.1"]},
                        {"name": "GND", "connections": ["J1.2", "R2.2", "R_OLD.2"]},
                        {"name": "OBS_NET", "connections": ["R_OLD.1"]},
                    ],
                )
                server.schematic(action="remove", sch_path=sch, project_name="BrownfieldBench", remove_references=["R_OLD"])
                server.schematic(action="edit", sch_path=sch, edits={"update_properties": {"R2": {"Value": "20k"}}, "relabel_pins": {"R2.1": "MID_NEW", "R1.2": "MID_NEW"}})
                server.schematic(
                    action="append",
                    sch_path=sch,
                    project_name="BrownfieldBench",
                    components=[
                        {"reference": "R3", "value": "4.7k", "lib_id": "Device:R", "footprint": "Project_Local:R_0805", "lcsc": "C17673", "pins": [{"number": "1", "name": "~"}, {"number": "2", "name": "~"}]},
                    ],
                    nets=[
                        {"name": "MID_NEW", "connections": ["R3.1"]},
                        {"name": "GND", "connections": ["R3.2"]},
                    ],
                )
                erc = server.run_validations(target_path=sch, validation_type="erc", compact=True, errors_only=True)
                self.assertEqual(erc["status"], "ok")
                self.assertEqual(erc.get("error_count", 0), 0, erc)

                # 3. F8 sync + break-away mouse-bites outline + board_only holes + keepout + 4-layer copper zones
                sync = server.pcb_nets(action="sync_from_schematic", pcb_path=pcb, sch_path=sch, place_missing_footprints=True)
                self.assertEqual(sync["status"], "ok", sync)
                self.assertEqual(sorted(sync["placed_footprints"]), ["J1", "R1", "R2", "R3"])

                server.pcb_layout(
                    action="set_outline",
                    pcb_path=pcb,
                    board_outline={
                        "x": 0, "y": 0, "width": 80, "height": 40,
                        "mouse_bites": {"axis": "vertical", "gap_start_mm": 55, "gap_width_mm": 5, "tab_positions_mm": [12, 28], "tab_width_mm": 6},
                    },
                )
                server.pcb_layout(
                    action="add",
                    pcb_path=pcb,
                    footprints=[
                        {"fp_path": str(h_fp), "reference": "H1", "x": 5, "y": 5, "board_only": True},
                        {"fp_path": str(h_fp), "reference": "H2", "x": 50, "y": 35, "board_only": True},
                    ],
                )
                server.pcb_layout(
                    action="update",
                    pcb_path=pcb,
                    footprint_placements={
                        "J1": {"x": 10, "y": 20, "anchor": "center"},
                        "R1": {"x": 24, "y": 15, "anchor": "center"},
                        "R2": {"x": 36, "y": 15, "anchor": "center"},
                        "R3": {"x": 36, "y": 25, "anchor": "center"},
                    },
                )
                server.pcb_zones(
                    action="add_keepout",
                    pcb_path=pcb,
                    keepout_zones=[{"name": "NO_CU", "min_x": 42, "min_y": 5, "max_x": 50, "max_y": 12, "layers": ["B.Cu"]}],
                )
                server.pcb_zones(
                    action="add_copper",
                    pcb_path=pcb,
                    zones=[{"net": "/GND", "layer": "In1.Cu", "min_x": 1.0, "min_y": 1.0, "max_x": 54.0, "max_y": 39.0}],
                )
                server.pcb_nets(action="set_netclasses", pcb_path=pcb, preset="jlcpcb_4layer")

                # 4. Route-first single-threaded autoroute + via stitch + widen + zone refill
                snap = server.project(action="snapshot", pcb_path=pcb, label="pre_route")
                self.assertEqual(snap["status"], "ok")
                rt = server.pcb_traces(
                    action="autoroute",
                    pcb_path=pcb,
                    router="auto",
                    clearance_mm=0.2,
                    via_size_mm=0.55,
                    via_drill_mm=0.3,
                    options={"route_first": True, "route_layers": ["F.Cu", "B.Cu"], "freerouting_timeout_s": 60, "min_width_mm": 0.2},
                )
                self.assertEqual(rt["status"], "ok", rt)
                self.assertIn("freerouting", rt.get("router_used", ""), f"Expected Freerouting to succeed on break-away board: {rt}")
                server.pcb_traces(action="via_stitch", pcb_path=pcb, nets=["/GND"], options={"stitch_mode": "perimeter", "spacing_mm": 10.0, "area_bbox": {"min_x": 3, "min_y": 3, "max_x": 52, "max_y": 37}})
                server.pcb_zones(action="refill", pcb_path=pcb, force_when_locked=True)

                # 5. Mandatory DRC (0/0/0) + RuleEngine compact audit + spatial digest + crop + Gerbers + BOM/CPL
                drc = server.run_validations(target_path=pcb, validation_type="drc", schematic_parity=True, refill_zones=True, compact=True, errors_only=True)
                self.assertEqual(drc["status"], "ok")
                self.assertEqual(drc["error_count"], 0, drc)
                self.assertEqual(drc["unconnected_count"], 0, drc)
                self.assertEqual(drc["schematic_parity_count"], 0, drc)

                aud = server.pcb_audit(pcb_path=pcb, check="all", compact=True)
                self.assertEqual(aud["status"], "ok")
                sp = server.pcb_audit(pcb_path=pcb, check="spatial", ref="R1", window_mm=18.0)
                self.assertEqual(sp["status"], "ok")

                out_dir = proj_dir / "output"
                self.assertEqual(server.export_project(pcb, str(out_dir / "gerbers"), export_type="gerbers")["status"], "ok")
                self.assertEqual(server.export_project(pcb, str(out_dir / "jlc"), export_type="jlcpcb_bom_cpl")["status"], "ok")
                self.assertEqual(server.export_project(pcb, str(out_dir / "r1_crop.svg"), export_type="crop_region", ref="R1", grid_mm=2.0)["status"], "ok")

                # 6. Verify RL trajectory JSONL recorded full brownfield chain!
                traj_file = out_dir / "trajectories" / "brownfield_zero_py.jsonl"
                self.assertTrue(traj_file.is_file())
                traj_rows = [json.loads(ln) for ln in traj_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                tools_seen = {r["tool"] for r in traj_rows}
                self.assertTrue({"schematic", "pcb_nets", "pcb_layout", "pcb_zones", "pcb_traces"}.issubset(tools_seen), tools_seen)
            finally:
                for k, v in (
                    ("KICAD_MCP_TRAJECTORY_LOG", old_log),
                    ("KICAD_MCP_TRAJECTORY_INCLUDE_DRC", old_drc),
                    ("KICAD_MCP_TRAJECTORY_SESSION", old_sess),
                ):
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
