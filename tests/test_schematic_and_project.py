"""Edge-case unit tests for KiCad 9/10 project generation and schematic S-expression output."""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

_MCP_DIR = Path(__file__).resolve().parent.parent / "mcp_server"
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import project_generator
from schematic_generator import create_schematic


def _balanced_sexpr(text: str) -> bool:
    """Return True when all parentheses and quoted strings in `text` are balanced."""
    depth = 0
    quoted = False
    escaped = False
    for ch in text:
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth < 0:
            return False
    return depth == 0 and not quoted


class TestProjectAndSchematicEdgeCases(unittest.TestCase):
    """Test 2/4-layer project creation, overwrite safety, auto-tiling, A3 sizing, and append/remove."""

    def test_project_create_2layer_4layer_and_overwrite_guard(self) -> None:
        """Verify 2-layer vs 4-layer stackups and FileExistsError guard when `overwrite=False`."""
        with TemporaryDirectory() as tmp:
            p2 = project_generator.create_kicad_project(
                str(Path(tmp) / "b2"), "Board2L", 80.0, 60.0, layers=2, overwrite=True
            )
            self.assertEqual(p2["status"], "ok")
            self.assertEqual(p2["board"]["layers"], 2)
            pcb2_text = Path(p2["files"][0]).read_text(encoding="utf-8")
            self.assertIn('"F.Cu"', pcb2_text)
            self.assertIn('"B.Cu"', pcb2_text)
            self.assertNotIn('"In1.Cu"', pcb2_text)
            self.assertTrue(_balanced_sexpr(pcb2_text))

            dup = project_generator.create_kicad_project(
                str(Path(tmp) / "b2"), "Board2L", 80.0, 60.0, layers=2, overwrite=False
            )
            self.assertEqual(dup["status"], "error")
            self.assertTrue(dup.get("existing_files"))

            bad_layers = project_generator.create_kicad_project(
                str(Path(tmp) / "b3"), "Board3L", 80.0, 60.0, layers=3, overwrite=True
            )
            self.assertEqual(bad_layers["status"], "error")

            p6 = project_generator.create_kicad_project(
                str(Path(tmp) / "b6"), "Board6L", 80.0, 60.0, layers=6, overwrite=True
            )
            self.assertEqual(p6["status"], "ok")
            self.assertEqual(p6["board"]["layers"], 6)
            pcb6_text = Path(p6["files"][0]).read_text(encoding="utf-8")
            self.assertIn('"In4.Cu"', pcb6_text)
            self.assertTrue(_balanced_sexpr(pcb6_text))

            p4 = project_generator.create_kicad_project(
                str(Path(tmp) / "b4"), "Board4L", 100.0, 80.0, layers=4, overwrite=True
            )
            self.assertEqual(p4["board"]["layers"], 4)
            pcb4_text = Path(p4["files"][0]).read_text(encoding="utf-8")
            self.assertIn('"In1.Cu"', pcb4_text)
            self.assertIn('"In2.Cu"', pcb4_text)
            self.assertIn("(stackup", pcb4_text)
            self.assertTrue(_balanced_sexpr(pcb4_text))

    def test_schematic_auto_tiling_a3_and_empty_components(self) -> None:
        """Verify empty components raises ValueError, omitted `at` auto-tiles, and >12 parts selects A3 paper."""
        with TemporaryDirectory() as tmp:
            empty_sch = Path(tmp) / "empty.kicad_sch"
            with self.assertRaises(ValueError):
                create_schematic(str(empty_sch), "Empty", [], [])

            many_comps = [
                {
                    "reference": f"R{i}",
                    "value": "10k",
                    "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}],
                }
                for i in range(1, 16)
            ]
            large_sch = Path(tmp) / "large.kicad_sch"
            res_large = create_schematic(str(large_sch), "Large", many_comps, [])
            self.assertEqual(res_large["status"], "ok")
            txt = large_sch.read_text(encoding="utf-8")
            self.assertTrue(_balanced_sexpr(txt))
            self.assertIn('(paper "A3")', txt)
            self.assertIn('(symbol "R15_0_1"', txt)

    def test_schematic_append_and_remove_references(self) -> None:
        """Verify `append=True` adds new symbols and `remove_references` strips targeted symbols cleanly."""
        with TemporaryDirectory() as tmp:
            sch = Path(tmp) / "edit.kicad_sch"
            create_schematic(
                str(sch),
                "Edit",
                [
                    {"reference": "R1", "value": "1k", "at": [50.8, 50.8], "pins": [{"number": "1"}, {"number": "2"}]},
                    {"reference": "R2", "value": "2k", "at": [101.6, 50.8], "pins": [{"number": "1"}, {"number": "2"}]},
                ],
                [{"name": "NET1", "pins": ["R1.1", "R2.1"]}],
            )
            create_schematic(
                str(sch),
                "Edit",
                [{"reference": "C1", "value": "100nF", "at": [152.4, 50.8], "pins": [{"number": "1"}, {"number": "2"}]}],
                [],
                append=True,
                remove_references=["R2"],
            )
            txt = sch.read_text(encoding="utf-8")
            self.assertTrue(_balanced_sexpr(txt))
            self.assertIn('"R1"', txt)
            self.assertIn('"C1"', txt)
            self.assertNotIn('(property "Reference" "R2"', txt)


if __name__ == "__main__":
    unittest.main()
