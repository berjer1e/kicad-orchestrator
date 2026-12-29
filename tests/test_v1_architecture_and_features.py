"""Comprehensive tests for KiCad Orchestrator v1.0.0 architecture, bugfixes, 15 tools, Dual Backend, and E2E workflow."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_MCP_DIR = _REPO_ROOT / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import cli_wrapper
from core.backend import HeadlessFileBackend, KiCadIPCBackend, resolve_backend
from core.rule_engine import RuleEngine, compute_reward_delta
import lcsc_importer
import pcb_editor
import pcb_inspector
import server
import specctra_bridge


def _has_kicad_cli() -> bool:
    try:
        cli_wrapper.discover_kicad_cli()
        return True
    except FileNotFoundError:
        return False


def _write_two_pad_fp(path: Path, name: str = "C_0603", x_off: float = 0.8) -> None:
    path.write_text(
        f'(footprint "{name}"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 0 -1.5 0) (layer "F.SilkS") (uuid "77777777-7777-7777-7777-777777777701") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "VAL" (at 0 1.5 0) (layer "F.Fab") (uuid "77777777-7777-7777-7777-777777777702") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(fp_rect (start -1.4 -0.8) (end 1.4 0.8) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "77777777-7777-7777-7777-777777777703"))\n'
        f'\t(pad "1" smd roundrect (at {-x_off:g} 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "77777777-7777-7777-7777-777777777704"))\n'
        f'\t(pad "2" smd roundrect (at {x_off:g} 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "77777777-7777-7777-7777-777777777705"))\n'
        ')\n',
        encoding="utf-8",
    )


def _write_ic_fp(path: Path, name: str = "QFN_Test") -> None:
    path.write_text(
        f'(footprint "{name}"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 0 -4.0 0) (layer "F.SilkS") (uuid "88888888-8888-8888-8888-888888888801") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "MCU" (at 0 4.0 0) (layer "F.Fab") (uuid "88888888-8888-8888-8888-888888888802") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(fp_rect (start -3.0 -3.0) (end 3.0 3.0) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "88888888-8888-8888-8888-888888888803"))\n'
        '\t(pad "1" smd roundrect (at -2.5 -1.0) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "88888888-8888-8888-8888-888888888804"))\n'
        '\t(pad "2" smd roundrect (at -2.5 1.0) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "88888888-8888-8888-8888-888888888805"))\n'
        '\t(pad "3" smd roundrect (at 2.5 -1.0) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "88888888-8888-8888-8888-888888888806"))\n'
        '\t(pad "4" smd roundrect (at 2.5 1.0) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio 0.25) (uuid "88888888-8888-8888-8888-888888888807"))\n'
        '\t(pad "5" smd rect (at 0 0) (size 3.2 3.2) (layers "F.Cu" "F.Paste" "F.Mask") (uuid "88888888-8888-8888-8888-888888888808"))\n'
        ')\n',
        encoding="utf-8",
    )


class TestV1BugfixesAndCore(unittest.TestCase):
    """Verify all 5 audited bugfixes, typed core architecture, RuleEngine, transactions, and Dual Backend."""

    def test_bugfix1_symbol_library_install_merges_without_clobber(self) -> None:
        with TemporaryDirectory() as tmp:
            proj = Path(tmp) / "MergeProj"
            res1 = server.module(
                action="generate_custom",
                output_dir=str(proj / "gen"),
                project_dir=str(proj),
                lib_name="Project_Local",
                use_cli=False,
                spec={"name": "PartAlpha", "package_type": "soic", "pin_count": 8},
            )
            res2 = server.module(
                action="generate_custom",
                output_dir=str(proj / "gen"),
                project_dir=str(proj),
                lib_name="Project_Local",
                use_cli=False,
                spec={"name": "PartBeta", "package_type": "soic", "pin_count": 8},
            )
            self.assertEqual(res1["status"], "ok")
            self.assertEqual(res2["status"], "ok")
            sym_text = (proj / "Project_Local.kicad_sym").read_text(encoding="utf-8")
            self.assertIn('(symbol "PartAlpha"', sym_text)
            self.assertIn('(symbol "PartBeta"', sym_text)

    def test_bugfix2_rule_engine_widen_next_action_and_3v3_decoupling(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "AuditP"), project_name="AuditP", width_mm=80, height_mm=60, layers=2)
            pcb = proj["files"][0]
            ic_fp = tdir / "U1.kicad_mod"
            c_fp = tdir / "C1.kicad_mod"
            _write_ic_fp(ic_fp)
            _write_two_pad_fp(c_fp)

            server.pcb_layout(
                action="add",
                pcb_path=pcb,
                footprints=[
                    {"fp_path": str(ic_fp), "reference": "U1", "value": "STM32", "x": 15.0, "y": 30.0},
                    {"fp_path": str(c_fp), "reference": "C1", "value": "100nF", "x": 65.0, "y": 30.0},
                ],
            )
            server.pcb_nets(action="declare", pcb_path=pcb, nets=["+3V3", "GND"])
            server.pcb_nets(
                action="assign",
                pcb_path=pcb,
                assignments=[
                    {"reference": "U1", "pad": "1", "net": "+3V3"},
                    {"reference": "U1", "pad": "2", "net": "GND"},
                    {"reference": "C1", "pad": "1", "net": "+3V3"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                ],
            )
            # Route an undersized 0.15 mm trace on +3V3 (auto 1.5 A requires wider copper)
            server.pcb_traces(
                action="edit",
                pcb_path=pcb,
                options={
                    "add_segments": [
                        {"start": [12.5, 29.0], "end": [64.2, 30.0], "width": 0.15, "layer": "F.Cu", "net": "+3V3"},
                        {"start": [12.5, 31.0], "end": [65.8, 30.0], "width": 0.5, "layer": "B.Cu", "net": "GND"},
                    ]
                },
            )
            audit = server.pcb_audit(pcb_path=pcb, check="all")
            self.assertFalse(audit["passed"])
            # Decoupling on +3V3 > 8mm must be flagged!
            dec_failed = audit["traces"]["critical_nets"]["decoupling_capacitors"]
            self.assertTrue(any(d["capacitor"] == "C1" and not d["passed"] for d in dec_failed), dec_failed)
            # next_actions must include pcb_traces widen!
            widen_acts = [a for a in audit["next_actions"] if a["tool"] == "pcb_traces" and a["action"] == "widen"]
            self.assertTrue(widen_acts, audit["next_actions"])
            self.assertIn("+3V3", widen_acts[0]["nets"])

    def test_bugfix3_4layer_specctra_preserves_power_planes(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "L4"), project_name="L4", layers=4, stackup_preset="jlcpcb_4layer_7628")
            pcb = proj["files"][0]
            dsn = tdir / "l4.dsn"
            specctra_bridge.export_specctra_dsn(pcb, dsn)
            text = dsn.read_text(encoding="utf-8")
            self.assertIn("(layer F.Cu (type signal)", text)
            self.assertIn("(layer In1.Cu (type power)", text)
            self.assertIn("(layer In2.Cu (type power)", text)
            self.assertIn("(layer B.Cu (type signal)", text)

    def test_bugfix5_flip_footprint_mirrors_angles_and_silkscreen(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "FlipP"), project_name="FlipP")
            pcb = proj["files"][0]
            fp = tdir / "Asym.kicad_mod"
            fp.write_text(
                '(footprint "Asym"\n'
                '\t(layer "F.Cu")\n'
                '\t(property "Reference" "REF**" (at 1 -2 90) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
                '\t(property "Value" "VAL" (at 0 2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
                '\t(pad "1" smd rect (at 2 -1 45) (size 1 2) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
                ')\n',
                encoding="utf-8",
            )
            server.pcb_layout(action="add", pcb_path=pcb, footprints=[{"fp_path": str(fp), "reference": "D1", "x": 20, "y": 20, "flip": True}])
            raw = Path(pcb).read_text(encoding="utf-8")
            self.assertIn('(layer "B.Cu")', raw)
            self.assertIn("(justify mirror)", raw)
            # KiCad native B.Cu flip mirrors Y across X-axis (keeping X intact for 3D STEP alignment)
            self.assertIn("(at 2 1 315)", raw)
            self.assertIn("(at 1 2 270)", raw)

    def test_kicad10_pad_angle_rotation_and_specctra_paste_skip(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "RotP"), project_name="RotP")
            pcb = proj["files"][0]
            fp = tdir / "RotPart.kicad_mod"
            fp.write_text(
                '(footprint "RotPart"\n'
                '\t(layer "F.Cu")\n'
                '\t(property "Reference" "U1" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
                '\t(property "Value" "VAL" (at 0 2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
                '\t(pad "1" thru_hole roundrect (at 0 0) (size 1.7 1.7) (drill 1.0) (layers "*.Cu" "*.Mask"))\n'
                '\t(pad "" smd roundrect (at 0.5 0.5) (size 0.8 0.8) (layers "F.Paste"))\n'
                ')\n',
                encoding="utf-8",
            )
            server.pcb_layout(action="add", pcb_path=pcb, footprints=[{"fp_path": str(fp), "reference": "U1", "x": 20, "y": 20, "rotation": 0}])
            server.pcb_layout(action="update", pcb_path=pcb, footprint_placements={"U1": {"x": 20, "y": 20, "rotation": 90}})
            raw = Path(pcb).read_text(encoding="utf-8")
            self.assertIn('(pad "1" thru_hole roundrect (at 0 0 90)', raw)

            dsn = tdir / "rot.dsn"
            specctra_bridge.export_specctra_dsn(pcb, dsn)
            dsn_txt = dsn.read_text(encoding="utf-8")
            # Square roundrect pad must export as rect (not circle), and F.Paste-only helper pad must be skipped
            self.assertIn("(shape (rect F.Cu -850 -850 850 850))", dsn_txt)
            self.assertNotIn("P2", dsn_txt)

    def test_transactions_snapshot_and_rollback(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "TxP"), project_name="TxP")
            pcb = Path(proj["files"][0])
            orig_bytes = pcb.read_bytes()

            snap = server.project(action="snapshot", pcb_path=str(pcb), label="clean_start")
            self.assertEqual(snap["status"], "ok")
            sid = snap["snapshot_id"]

            # Mutate outline
            server.pcb_layout(action="set_outline", pcb_path=str(pcb), board_outline={"width": 40, "height": 30})
            self.assertNotEqual(pcb.read_bytes(), orig_bytes)

            # Rollback must restore byte-identical file
            rb = server.project(action="rollback", pcb_path=str(pcb), snapshot_id=sid)
            self.assertEqual(rb["status"], "ok")
            self.assertEqual(pcb.read_bytes(), orig_bytes)

    def test_dual_backend_ipc_session_pinning_and_fallback(self) -> None:
        class _FakeCommit:
            pass

        class _FakeFp:
            def __init__(self, ref: str) -> None:
                self.reference = ref
                self.position = (0.0, 0.0)
                self.orientation = 0.0

        class _FakeBoard:
            def __init__(self) -> None:
                self.fps = [_FakeFp("R1")]
                self.commits = 0
                self.flipped = 0

            def begin_commit(self):
                return _FakeCommit()

            def get_footprints(self):
                return self.fps

            def update_items(self, items):
                pass

            def flip_items(self, items):
                self.flipped += len(items)

            def push_commit(self, commit, msg=""):
                self.commits += 1

            def drop_commit(self, commit):
                pass

            def refill_zones(self, block=True):
                pass

        class _FakeClient:
            def __init__(self, open_path: str) -> None:
                self._open = open_path
                self.board = _FakeBoard()

            def get_version(self) -> str:
                return "10.0.8"

            def get_open_documents(self):
                return [{"path": self._open}]

            def get_board(self):
                return self.board

        with TemporaryDirectory() as tmp:
            pcb = str((Path(tmp) / "live.kicad_pcb").resolve())
            other = str((Path(tmp) / "other.kicad_pcb").resolve())
            client = _FakeClient(pcb)

            be_match = resolve_backend(pcb, mode="auto", client_factory=lambda: client)
            self.assertIsInstance(be_match, KiCadIPCBackend)
            res = be_match.move_footprints(pcb, {"R1": {"x": 12.0, "y": 14.0, "rotation": 90.0, "flip": True}})
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["backend"], "ipc")
            self.assertEqual(client.board.commits, 1)
            self.assertEqual(client.board.flipped, 1)

            # Session pinning: non-open board must fall back to headless in auto mode
            be_other = resolve_backend(other, mode="auto", client_factory=lambda: client)
            self.assertIsInstance(be_other, HeadlessFileBackend)

    def test_rl_reward_delta_penalizes_drc_and_keepout(self) -> None:
        before = {"drc_errors": 4, "keepout_violations": 2, "critical_net_violations": 1, "ratsnest_hpwl_mm": 100.0}
        after_good = {"drc_errors": 0, "keepout_violations": 0, "critical_net_violations": 0, "ratsnest_hpwl_mm": 105.0}
        # Fixing real DRC & keepout violations must strongly outweigh tiny HPWL increase
        self.assertGreater(compute_reward_delta(before, after_good), 30.0)


class TestV1EngineeringFeatures(unittest.TestCase):
    """Verify calculators, circuit blocks, schematic CRUD, placement, zones/keepouts, diff pairs, stitching, and LCSC import."""

    def test_calc_engineering_all_five_modes(self) -> None:
        z50 = server.calc_engineering("impedance", {"target_z_ohm": 50.0, "stackup_preset": "jlcpcb_4layer_7628"})
        self.assertEqual(z50["status"], "ok")
        self.assertTrue(0.25 <= z50["recommended_width_mm"] <= 0.50, z50)

        z90 = server.calc_engineering("impedance", {"target_z_ohm": 90.0, "mode": "diff_microstrip", "stackup_preset": "jlcpcb_4layer_7628", "diff_gap_mm": 0.18})
        self.assertEqual(z90["status"], "ok")
        self.assertAlmostEqual(z90["achieved_zdiff_ohm"], 90.0, delta=2.0)

        cur = server.calc_engineering("trace_current", {"current_a": 3.0, "copper_oz": 1.0, "temp_rise_c": 10.0})
        self.assertGreater(cur["ipc2221_min_width_mm"], 1.0)

        tv = server.calc_engineering("thermal_vias", {"power_w": 2.0, "max_delta_t_c": 10.0, "pad_width_mm": 4.0, "pad_height_mm": 4.0})
        self.assertGreaterEqual(tv["recommended_vias"], 4)

        hv = server.calc_engineering("creepage", {"working_voltage_v": 250.0, "layer_kind": "external_coated"})
        self.assertTrue(hv["suggest_isolation_slot"])
        self.assertGreater(hv["min_creepage_mm"], 2.0)

        dec = server.calc_engineering("decoupling", {"ic_max_freq_mhz": 168.0, "rail_voltage_v": 3.3, "ic_power_pins": 4})
        self.assertEqual(dec["max_distance_to_pin_mm"], 2.0)

    def test_circuit_blocks_and_schematic_read_power_nc_subsheet(self) -> None:
        listing = server.circuit_block(action="list")
        self.assertEqual(listing["status"], "ok")
        self.assertGreaterEqual(listing["count"], 7)

        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "BlkP"), project_name="BlkP", layers=6, stackup_preset="jlcpcb_6layer")
            self.assertEqual(proj["board"]["layers"], 6)
            sch = proj["files"][1]

            b1 = server.circuit_block(action="insert", block_name="usb_c_power_esd", sch_path=sch, project_name="BlkP")
            b2 = server.circuit_block(action="insert", block_name="buck_dcdc", sch_path=sch, project_name="BlkP")
            self.assertEqual(b1["status"], "ok")
            self.assertEqual(b2["status"], "ok")

            pwr = server.schematic(action="add_power", sch_path=sch, project_name="BlkP", power_nets=["GND", "VBUS", "+3V3"])
            self.assertEqual(pwr["status"], "ok")
            sub = server.schematic(action="add_subsheet", sch_path=sch, sheet_name="Analog", sheet_file="analog.kicad_sch", pins=[{"name": "AIN", "direction": "input"}])
            self.assertEqual(sub["status"], "ok")
            self.assertTrue(Path(sub["child_sch"]).is_file())

            info = server.schematic(action="read", sch_path=sch, compact=True)
            self.assertEqual(info["status"], "ok")
            self.assertGreaterEqual(info["component_count"], 13)
            self.assertGreaterEqual(info["power_symbol_count"], 6)
            self.assertEqual(info["subsheet_count"], 1)
            self.assertTrue(any(c.get("lcsc") == "C165948" for c in info["components"]))

    def test_polygon_cutouts_keepouts_place_relative_diffpair_and_stitching(self) -> None:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = server.project(action="create", project_dir=str(tdir / "EngP"), project_name="EngP", width_mm=70, height_mm=50, layers=4)
            pcb = proj["files"][0]
            ic_fp = tdir / "U1.kicad_mod"
            c_fp = tdir / "C1.kicad_mod"
            _write_ic_fp(ic_fp)
            _write_two_pad_fp(c_fp)

            # Custom polygon outline + internal isolation slot cutout
            out_res = server.pcb_layout(
                action="set_outline",
                pcb_path=pcb,
                board_outline={
                    "points": [[0, 0], [70, 0], [70, 50], [10, 50], [0, 40]],
                    "cutouts": [{"type": "slot", "x1": 55, "y1": 10, "x2": 55, "y2": 20, "width": 1.5}],
                },
            )
            self.assertEqual(out_res["status"], "ok")
            self.assertGreaterEqual(out_res["added_edge_items"], 9)

            server.pcb_layout(
                action="add",
                pcb_path=pcb,
                footprints=[
                    {"fp_path": str(ic_fp), "reference": "U1", "value": "MCU", "x": 25.0, "y": 25.0},
                    {"fp_path": str(c_fp), "reference": "C1", "value": "100nF", "x": 50.0, "y": 40.0},
                ],
            )
            server.pcb_nets(action="declare", pcb_path=pcb, nets=["GND", "+3V3", "USB_DP", "USB_DM"])
            server.pcb_nets(
                action="assign",
                pcb_path=pcb,
                assignments=[
                    {"reference": "U1", "pad": "1", "net": "+3V3"},
                    {"reference": "U1", "pad": "3", "net": "USB_DP"},
                    {"reference": "U1", "pad": "4", "net": "USB_DM"},
                    {"reference": "U1", "pad": "5", "net": "GND"},
                    {"reference": "C1", "pad": "1", "net": "+3V3"},
                    {"reference": "C1", "pad": "2", "net": "GND"},
                ],
            )

            # Place C1 relative to U1 pad 1
            rel = server.pcb_placement(action="place_relative", pcb_path=pcb, ref="C1", anchor_ref="U1", anchor_pad="1", distance_mm=1.2)
            self.assertEqual(rel["status"], "ok")
            layout = server.pcb_layout(action="read", pcb_path=pcb, compact=False)
            c1 = next(f for f in layout["footprints"] if f["reference"] == "C1")
            u1 = next(f for f in layout["footprints"] if f["reference"] == "U1")
            self.assertLess(abs(c1["position"]["x"] - u1["position"]["x"]), 10.0)

            # Copper pour with solid connect + priority, plus RF antenna keepout zone
            z_cu = server.pcb_zones(
                action="add_copper",
                pcb_path=pcb,
                zones=[{"net": "GND", "layer": "In1.Cu", "priority": 1, "connect_pads": "solid", "island_removal_mode": "below_area", "min_island_area_mm2": 5.0}],
            )
            self.assertEqual(z_cu["status"], "ok")
            z_ko = server.pcb_zones(
                action="add_keepout",
                pcb_path=pcb,
                keepout_zones=[{"name": "RF_ANT", "min_x": 0.0, "min_y": 0.0, "max_x": 12.0, "max_y": 12.0, "layers": ["*.Cu"]}],
            )
            self.assertEqual(z_ko["status"], "ok")

            # Route coupled USB diff pair + GND perimeter stitching + QFN thermal via array
            dp = server.pcb_traces(
                action="route_diff_pair",
                pcb_path=pcb,
                trace_width_mm=0.2,
                options={
                    "net_p": "USB_DP",
                    "net_n": "USB_DM",
                    "waypoints": [[30, 25], [40, 25], [45, 30]],
                    "gap_mm": 0.18,
                },
            )
            self.assertEqual(dp["status"], "ok")
            self.assertLess(dp["skew_mm"], 0.5)

            st_th = server.pcb_traces(action="via_stitch", pcb_path=pcb, options={"stitch_mode": "thermal_pad", "target_ref": "U1", "target_pad": "5", "spacing_mm": 1.1})
            self.assertEqual(st_th["status"], "ok")
            self.assertGreaterEqual(st_th["added_vias"], 4)

            st_per = server.pcb_traces(action="via_stitch", pcb_path=pcb, nets=["GND"], options={"stitch_mode": "perimeter", "spacing_mm": 8.0})
            self.assertEqual(st_per["status"], "ok")
            self.assertGreater(st_per["added_vias"], 5)

            # Verify no stitching vias entered RF_ANT keepout!
            ko_audit = server.pcb_audit(pcb_path=pcb, check="keepouts")
            self.assertTrue(ko_audit["passed"], ko_audit)
            dp_audit = server.pcb_audit(pcb_path=pcb, check="diff_pairs")
            self.assertEqual(dp_audit["pair_count"], 1)
            self.assertTrue(dp_audit["passed"])

    def test_lcsc_importer_offline_payload_and_preflight_bom(self) -> None:
        fake_easyeda = {
            "result": {
                "title": "TEST_SOT23",
                "packageDetail": {
                    "dataStr": {
                        "head": {"x": 0, "y": 0},
                        "shape": [
                            "PAD~RECT~-4~4~4~5~1~~1~0",
                            "PAD~RECT~4~4~4~5~1~~2~0",
                            "PAD~RECT~0~-4~4~5~1~~3~0",
                        ],
                    }
                },
                "dataStr": {
                    "shape": [
                        "P~show~0~1~0~0~0^^0~0^^0~0~0~0~G",
                        "P~show~0~2~0~0~0^^0~0^^0~0~0~0~S",
                        "P~show~0~3~0~0~0^^0~0^^0~0~0~0~D",
                    ]
                },
            }
        }
        with TemporaryDirectory() as tmp:
            proj = Path(tmp) / "LcscProj"
            res = lcsc_importer.install_lcsc_part("C15127", str(proj), lib_name="Project_Local", payload_override=fake_easyeda)
            self.assertEqual(res["status"], "ok", res)
            self.assertEqual(res["pin_count"], 3)
            self.assertTrue((proj / "Project_Local.kicad_sym").is_file())
            self.assertTrue((proj / "Project_Local.pretty").is_dir())

            # Preflight BOM test with mocked JLCPCB catalog
            sch = proj / "test.kicad_sch"
            server.schematic(
                action="create",
                output_path=str(sch),
                project_name="LcscProj",
                components=[
                    {"reference": "R1", "value": "10k", "lcsc": "C25804", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                    {"reference": "U1", "value": "EXT_IC", "lcsc": "C99999", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                ],
                nets=[],
            )
            fake_cat = lambda q, limit=1: {
                "parts": [{"lcsc": q, "mpn": q, "stock": 5000, "unit_price_usd": 0.01, "basic_part": q == "C25804"}]
            }
            pf = lcsc_importer.preflight_bom(str(sch), online=True, catalog_lookup_fn=fake_cat)
            self.assertEqual(pf["status"], "ok")
            self.assertTrue(pf["passed"])
            self.assertEqual(pf["basic_part_lines"], 1)
            self.assertEqual(pf["extended_part_lines"], 1)
            self.assertEqual(pf["estimated_extended_feeder_fee_usd"], 3.0)

    @unittest.skipUnless(_has_kicad_cli(), "kicad-cli not installed")
    def test_e2e_idea_to_prototype_only_mcp_tools_with_cli_exports(self) -> None:
        """Full Idea -> Prototype board using ONLY the 15 MCP tools + real KiCad 10 CLI ERC/DRC/exports/crops."""
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj_dir = tdir / "Proto4L"
            pr = server.project(
                action="create",
                project_dir=str(proj_dir),
                project_name="Proto4L",
                width_mm=50.0,
                height_mm=40.0,
                layers=4,
                stackup_preset="jlcpcb_4layer_7628",
            )
            pcb, sch = pr["files"][0], pr["files"][1]

            # 1. Generate & install a local 2-pad SMD footprint into ${KIPRJMOD}
            gen = server.module(
                action="generate_custom",
                output_dir=str(proj_dir / "gen"),
                project_dir=str(proj_dir),
                lib_name="Project_Local",
                spec={
                    "name": "SMD_0805_Local",
                    "package_type": "custom",
                    "attr": "smd",
                    "pins": [
                        {"number": "1", "name": "1", "x": -0.95, "y": 0.0, "pad_w": 1.0, "pad_h": 1.25, "pad_type": "smd", "shape": "roundrect"},
                        {"number": "2", "name": "2", "x": 0.95, "y": 0.0, "pad_w": 1.0, "pad_h": 1.25, "pad_type": "smd", "shape": "roundrect"},
                    ],
                },
            )
            self.assertEqual(gen["status"], "ok", gen)

            # 2. Build schematic with LCSC metadata + power symbols, verify ERC
            server.schematic(
                action="create",
                output_path=sch,
                project_name="Proto4L",
                components=[
                    {"reference": "R1", "value": "10k", "footprint": "Project_Local:SMD_0805_Local", "lcsc": "C17414", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                    {"reference": "C1", "value": "100nF", "footprint": "Project_Local:SMD_0805_Local", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
                ],
                nets=[
                    {"name": "+3V3", "pins": ["R1.1", "C1.1"]},
                    {"name": "GND", "pins": ["R1.2", "C1.2"]},
                ],
            )
            erc = server.run_validations(target_path=sch, validation_type="erc", compact=True)
            self.assertEqual(erc["status"], "ok")

            # 3. True headless F8 sync (auto-places R1 & C1 from Project_Local + stamps LCSC!)
            sync = server.pcb_nets(action="sync_from_schematic", pcb_path=pcb, sch_path=sch, place_missing_footprints=True)
            self.assertEqual(sync["status"], "ok", sync)
            self.assertEqual(sorted(sync["placed_footprints"]), ["C1", "R1"])
            self.assertEqual(sync["properties_propagated"], 2)

            # 4. Relative placement + GND zone + fanout + routing + refill + DRC
            server.pcb_placement(action="place_relative", pcb_path=pcb, ref="C1", anchor_ref="R1", distance_mm=3.0)
            server.pcb_zones(action="add_copper", pcb_path=pcb, zones=[{"net": "GND", "layer": "In1.Cu", "inset_mm": 0.5}])
            server.pcb_nets(action="set_netclasses", pcb_path=pcb, preset="jlcpcb_4layer")
            server.pcb_traces(action="fanout", pcb_path=pcb, nets=["GND"])
            rt = server.pcb_traces(action="autoroute", pcb_path=pcb, router="astar", clearance_mm=0.2, options={"min_width_mm": 0.2})
            self.assertEqual(rt["status"], "ok", rt)

            drc = server.run_validations(target_path=pcb, validation_type="drc", schematic_parity=False, refill_zones=True, compact=True)
            self.assertEqual(drc["status"], "ok")
            self.assertEqual(drc.get("counts", {}).get("unconnected_items", 0), 0)

            # 5. New KiCad 10 CLI exports + Vision-in-the-Loop crop + backend status
            be_stat = server.run_validations(target_path=pcb, validation_type="backend_status")
            self.assertEqual(be_stat["status"], "ok")

            out_dir = tdir / "exports"
            self.assertEqual(server.export_project(sch, str(out_dir / "sch_svg"), export_type="sch_svg")["status"], "ok")
            self.assertEqual(server.export_project(sch, str(out_dir / "bom.csv"), export_type="bom")["status"], "ok")
            self.assertEqual(server.export_project(pcb, str(out_dir / "pos.csv"), export_type="pos")["status"], "ok")
            self.assertEqual(server.export_project(pcb, str(out_dir / "mech.dxf"), export_type="dxf")["status"], "ok")
            stats = server.export_project(pcb, str(out_dir / "stats.json"), export_type="stats")
            self.assertEqual(stats["status"], "ok")
            crop = server.export_project(pcb, str(out_dir / "r1_crop.svg"), export_type="crop_region", ref="R1", size_mm=15.0)
            self.assertEqual(crop["status"], "ok")
            self.assertTrue(Path(crop["output_path"]).is_file())
            jlcpcb = server.export_project(pcb, str(out_dir / "jlc"), export_type="jlcpcb_bom_cpl")
            self.assertEqual(jlcpcb["status"], "ok")
            bom_txt = Path(jlcpcb["bom_path"]).read_text(encoding="utf-8")
            self.assertIn("C17414", bom_txt)
            self.assertIn("C14663", bom_txt)


if __name__ == "__main__":
    unittest.main()
