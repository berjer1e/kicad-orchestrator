"""Tests for KiCad library discovery, verification, `${KIPRJMOD}` registration, and parametric generation."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import library_manager
import part_lookup
import schematic_generator
import server
from generators.parametric import generate_parametric_component


class LibraryAndParametricTests(unittest.TestCase):
    def test_parametric_soic_and_install_registers_kiprjmod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = Path(tmp) / "MyBoard"
            proj_dir.mkdir()
            gen_dir = Path(tmp) / "staging"

            res = server.module(
                action="generate_custom",
                output_dir=str(gen_dir),
                project_dir=str(proj_dir),
                lib_name="Custom_Audio",
                use_cli=False,
                spec={
                    "name": "PCM5102_Test",
                    "package_type": "soic",
                    "pin_count": 8,
                    "pitch": 1.27,
                    "row_spacing": 5.4,
                    "pad_size": 1.2,
                },
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["pin_count"], 8)
            self.assertTrue((proj_dir / "Custom_Audio.pretty" / "PCM5102_Test.kicad_mod").is_file())
            self.assertTrue((proj_dir / "Custom_Audio.kicad_sym").is_file())

            fp_table = (proj_dir / "fp-lib-table").read_text(encoding="utf-8")
            sym_table = (proj_dir / "sym-lib-table").read_text(encoding="utf-8")
            self.assertIn("${KIPRJMOD}/Custom_Audio.pretty", fp_table)
            self.assertIn("${KIPRJMOD}/Custom_Audio.kicad_sym", sym_table)

            search_res = library_manager.search_libraries("PCM5102_Test", kind="both", project_dir=str(proj_dir))
            self.assertEqual(search_res["status"], "ok")
            ids = {m["full_id"] for m in search_res["matches"]}
            self.assertIn("Custom_Audio:PCM5102_Test", ids)

    def test_verify_rejects_malformed_sexpr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_fp = Path(tmp) / "Broken.kicad_mod"
            bad_fp.write_text('(footprint "Broken" (layer "F.Cu"', encoding="utf-8")
            ver = library_manager.verify_library_asset(str(bad_fp))
            self.assertFalse(ver["valid"])
            self.assertEqual(ver["status"], "error")

            proj_dir = Path(tmp) / "Proj"
            inst = library_manager.install_library_asset(str(bad_fp), str(proj_dir))
            self.assertEqual(inst["status"], "error")
            self.assertFalse((proj_dir / "Project_Local.pretty" / "Broken.kicad_mod").exists())

    def test_parametric_qfn_and_custom_packages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qfn = generate_parametric_component(
                {"name": "QFN16_Test", "package_type": "qfn", "pin_count": 16, "pitch": 0.5},
                tmp,
                kind="footprint",
            )
            self.assertEqual(qfn["status"], "ok")
            self.assertEqual(qfn["footprint"]["pad_count"], 16)

            custom = generate_parametric_component(
                {
                    "name": "Jack_Test",
                    "package_type": "custom",
                    "drill": 1.1,
                    "pins": [
                        {"number": "1", "name": "SLEEVE", "x": 0.0, "y": 0.0},
                        {"number": "2", "name": "TIP", "x": 5.0, "y": -2.5},
                    ],
                },
                tmp,
                kind="both",
            )
            self.assertEqual(custom["status"], "ok")
            self.assertEqual(custom["pin_count"], 2)

    def test_qfn_exposed_pad_and_module_overhang(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qfn_ep = generate_parametric_component(
                {
                    "name": "QFN16_EP",
                    "package_type": "qfn",
                    "pin_count": 16,
                    "pitch": 0.5,
                    "ep_width": 2.4,
                    "ep_height": 2.4,
                    "overhang_width": 12.0,
                    "overhang_height": 10.0,
                },
                tmp,
                kind="footprint",
            )
            self.assertEqual(qfn_ep["status"], "ok")
            self.assertEqual(qfn_ep["footprint"]["pad_count"], 17)

    def test_part_lookup_offline_and_datasheet_hints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds = Path(tmp) / "fake_ds.txt"
            ds.write_text("Supply 3.3 V to 5.0 V, max current 500 mA, pitch 0.5 mm QFN", encoding="utf-8")
            res = server.module(action="lookup_part", query="R_0805", online=False, datasheet_path=str(ds))
            self.assertEqual(res["status"], "ok")
            self.assertIn("3.3", res["datasheet_hints"]["voltages_v"])
            self.assertIn("0.5", res["datasheet_hints"]["pitches_mm"])

    def test_schematic_embeds_real_kicad_symbol_from_local_lib(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "Proj"
            proj.mkdir()
            sym_lib = proj / "TestLib.kicad_sym"
            sym_lib.write_text(
                '(kicad_symbol_lib (version 20231120) (generator "kicad_symbol_editor")\n'
                '  (symbol "MyRes" (in_bom yes) (on_board yes)\n'
                '    (property "Reference" "R" (at 0 0 0))\n'
                '    (property "Value" "MyRes" (at 0 0 0))\n'
                '    (symbol "MyRes_0_1"\n'
                '      (rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254) (type default)) (fill (type none)))\n'
                '    )\n'
                '    (symbol "MyRes_1_1"\n'
                '      (pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))\n'
                '      (pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))\n'
                '    )\n'
                '  )\n'
                ')\n',
                encoding="utf-8",
            )
            sch_path = proj / "board.kicad_sch"
            res = schematic_generator.create_schematic(
                output_path=str(sch_path),
                project_name="Proj",
                components=[{"reference": "R1", "value": "10k", "lib_id": "TestLib:MyRes"}],
                nets=[{"name": "SIG", "connections": [{"reference": "R1", "pad": "1"}]}],
            )
            self.assertEqual(res["status"], "ok")
            sch_text = sch_path.read_text(encoding="utf-8")
            self.assertIn('(symbol "TestLib:MyRes"', sch_text)
            self.assertIn('(symbol "MyRes_0_1"', sch_text)
            self.assertIn('(start -1.016 -2.54)', sch_text)

    def test_generate_custom_emits_4_file_bundle_vrml_and_spice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "Bundle4"
            gen = server.module(
                action="generate_custom",
                output_dir=str(proj / "gen"),
                project_dir=str(proj),
                lib_name="Project_Local",
                use_cli=False,
                spec={
                    "name": "BuckMod_3V3",
                    "package_type": "mezzanine",
                    "pin_count": 4,
                    "pitch": 2.54,
                    "body_width": 17.0,
                    "body_height": 11.0,
                    "standoff_height_mm": 6.5,
                    "mounting_holes": [{"x": 6.0, "y": 4.0, "drill": 2.2, "keepout_dia": 4.8}],
                    "spice": {"type": "regulator", "vout": 3.3, "r_out": 0.05},
                },
            )
            self.assertEqual(gen["status"], "ok")
            for key in ("footprint", "symbol", "model_3d", "spice"):
                self.assertIn(key, gen)
                self.assertTrue(Path(gen[key]["file_path"]).is_file())
            self.assertTrue((proj / "models" / "BuckMod_3V3.wrl").is_file())
            self.assertTrue((proj / "spice" / "BuckMod_3V3.lib").is_file())

            fp_text = Path(gen["footprint"]["file_path"]).read_text(encoding="utf-8")
            self.assertIn('(model "${KIPRJMOD}/models/BuckMod_3V3.wrl"', fp_text)
            sym_text = Path(gen["symbol"]["file_path"]).read_text(encoding="utf-8")
            self.assertIn('"Sim.Library" "${KIPRJMOD}/spice/BuckMod_3V3.lib"', sym_text)
            self.assertIn('"Sim.Device" "SUBCKT"', sym_text)
            wrl_text = Path(gen["model_3d"]["file_path"]).read_text(encoding="utf-8")
            self.assertTrue(wrl_text.startswith("#VRML V2.0 utf8"))
            self.assertIn("Cylinder", wrl_text)

            import spice_simulator
            if spice_simulator.discover_ngspice_library() is not None:
                lib_text = Path(gen["spice"]["file_path"]).read_text(encoding="utf-8")
                deck = (
                    f"* Test BuckMod_3V3 macromodel\n"
                    f"{lib_text}\n"
                    f"Vin vin 0 DC 12\n"
                    f"X1 vin 0 nc_out vout BuckMod_3V3\n"
                    f"Rload vout 0 100\n"
                    f".op\n.end\n"
                )
                sim = spice_simulator.run_spice_simulation(
                    netlist_text=deck,
                    analysis="op",
                    expected_voltages={"vout": {"min": 3.2, "max": 3.4}},
                )
                self.assertEqual(sim["status"], "ok")
                self.assertTrue(sim["passed"], sim)


if __name__ == "__main__":
    unittest.main()
