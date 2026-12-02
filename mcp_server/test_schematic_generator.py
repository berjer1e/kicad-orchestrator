"""Focused regression tests for KiCad 10 schematic unit symbols, Y-axis inversion, and outward wire geometry."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schematic_generator import create_schematic


def _balanced(text: str) -> bool:
    """Return True if parentheses and quotes are balanced in `text`."""
    depth = 0
    quoted = False
    escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if depth < 0:
            return False
    return depth == 0 and not quoted


def test_wire_starts_at_embedded_pin_connection_point() -> None:
    """Verify unprefixed `_0_1`/`_1_1` units, inverted sheet Y-coordinates, and outward left/right stubs."""
    with TemporaryDirectory() as directory:
        output = Path(directory) / "geometry.kicad_sch"
        create_schematic(
            str(output),
            "Geometry",
            [
                {
                    "reference": "U1",
                    "at": [81.28, 60.96],
                    "pins": [{"number": "1"}, {"number": "2"}, {"number": "3"}, {"number": "4"}],
                }
            ],
            [
                {"name": "VCC", "connections": [{"reference": "U1", "pad": "1"}]},
                {"name": "GND", "connections": [{"reference": "U1", "pad": "2"}]},
                {"name": "IN", "connections": [{"reference": "U1", "pad": "3"}]},
                {"name": "OUT", "connections": [{"reference": "U1", "pad": "4"}]},
            ],
        )
        text = output.read_text(encoding="utf-8")
        assert _balanced(text)
        assert '(symbol "U1_0_1"' in text
        assert '(symbol "U1_1_1"' in text
        assert 'Orchestrator:U1_0_1' not in text
        assert "(xy 68.58 58.42) (xy 63.5 58.42)" in text
        assert "(xy 93.98 58.42) (xy 99.06 58.42)" in text
        assert "(xy 68.58 60.96) (xy 63.5 60.96)" in text
        assert "(xy 93.98 60.96) (xy 99.06 60.96)" in text
        assert "(at 63.5 58.42 180)" in text
        assert "(at 99.06 58.42 0)" in text


class TestSchematicGenerator(unittest.TestCase):
    """Unittest suite wrapping schematic geometry regression checks."""

    def test_wire_geometry(self) -> None:
        """Run the embedded pin and outward wire geometry check."""
        test_wire_starts_at_embedded_pin_connection_point()


if __name__ == "__main__":
    unittest.main()
