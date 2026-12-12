"""Tests for headless ngspice simulation via KiCad 10's bundled ngspice shared library."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))

import server
import spice_simulator


@unittest.skipIf(spice_simulator.discover_ngspice_library() is None, "ngspice shared library not installed")
class SpiceSimulatorTests(unittest.TestCase):
    def test_dc_voltage_divider_op_and_assertions(self) -> None:
        deck = """* 5V to 2.5V divider
V1 vin 0 DC 5
R1 vin vout 10k
R2 vout 0 10k
.op
.end
"""
        res = server.run_validations(
            validation_type="spice",
            netlist_text=deck,
            analysis="op",
            expected_voltages={"vout": {"min": 2.45, "max": 2.55}},
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["passed"])
        self.assertAlmostEqual(res["node_voltages_v"]["vout"], 2.5, places=3)

        fail_res = server.run_validations(
            validation_type="spice",
            netlist_text=deck,
            analysis="op",
            expected_voltages={"vout": {"min": 3.2, "max": 3.4}},
        )
        self.assertEqual(fail_res["status"], "ok")
        self.assertFalse(fail_res["passed"])

    def test_rc_audio_lowpass_ac_cutoff(self) -> None:
        # fc = 1 / (2*pi*1k*100nF) = 1591.5 Hz
        deck = """* Audio RC low-pass filter
Vin vin 0 AC 1
R1 vin vout 1k
C1 vout 0 100n
.ac dec 40 20 20000
.end
"""
        res = server.schematic(
            action="simulate",
            netlist_text=deck,
            analysis="ac",
            probe_node="vout",
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["passed"])
        ac = res["ac_analysis"]
        self.assertIsNotNone(ac["cutoff_minus_3db_hz"])
        self.assertAlmostEqual(ac["cutoff_minus_3db_hz"], 1591.5, delta=120.0)

    def test_transient_sine_wave_stats(self) -> None:
        deck = """* 1kHz 1Vpk sine
V1 vin 0 SIN(0 1 1000)
R1 vin 0 1k
.tran 50u 2m
.end
"""
        res = spice_simulator.run_spice_simulation(netlist_text=deck, analysis="tran")
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["passed"])
        st = res["transient_stats"]["vin"]
        self.assertAlmostEqual(st["vpp"], 2.0, delta=0.15)


if __name__ == "__main__":
    unittest.main()
