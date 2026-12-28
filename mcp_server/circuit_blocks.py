"""Verified parametric hardware subcircuit blocks inserting schematic + PCB placement hints in one call."""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import schematic_generator
except ImportError:
    from . import schematic_generator


def _build_usb_c_power_esd(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vbus_net = str(params.get("vbus_net", "VBUS"))
    gnd = str(params.get("gnd_net", "GND"))
    include_data = bool(params.get("include_data", True))
    comps = [
        {"reference": f"J{p}USB", "value": "USB_C_Receptacle_USB2.0", "lib_id": "Connector:USB_C_Receptacle_USB2.0_16P", "footprint": "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "lcsc": "C165948", "pins": [{"number": "A1", "name": "GND"}, {"number": "A4", "name": "VBUS"}, {"number": "A5", "name": "CC1"}, {"number": "B5", "name": "CC2"}, {"number": "A6", "name": "D+"}, {"number": "A7", "name": "D-"}]},
        {"reference": f"R{p}CC1", "value": "5.1k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C23186", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"R{p}CC2", "value": "5.1k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C23186", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"F{p}USB", "value": "500mA", "lib_id": "Device:Polyfuse", "footprint": "Fuse:Fuse_1206_3216Metric", "lcsc": "C369159", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"D{p}ESD", "value": "USBLC6-2SC6", "lib_id": "Power_Protection:USBLC6-2SC6", "footprint": "Package_TO_SOT_SMD:SOT-23-6", "lcsc": "C7519", "pins": [{"number": "1", "name": "IO1"}, {"number": "2", "name": "GND"}, {"number": "3", "name": "IO2"}, {"number": "4", "name": "IO2"}, {"number": "5", "name": "VBUS"}, {"number": "6", "name": "IO1"}]},
        {"reference": f"C{p}USB1", "value": "100nF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
    ]
    nets = [
        {"name": gnd, "pins": [f"J{p}USB.A1", f"R{p}CC1.2", f"R{p}CC2.2", f"D{p}ESD.2", f"C{p}USB1.2"]},
        {"name": f"{vbus_net}_RAW", "pins": [f"J{p}USB.A4", f"F{p}USB.1", f"D{p}ESD.5"]},
        {"name": vbus_net, "pins": [f"F{p}USB.2", f"C{p}USB1.1"]},
        {"name": f"USB{p}_CC1", "pins": [f"J{p}USB.A5", f"R{p}CC1.1"]},
        {"name": f"USB{p}_CC2", "pins": [f"J{p}USB.B5", f"R{p}CC2.1"]},
    ]
    if include_data:
        nets.extend([
            {"name": f"USB{p}_D+", "pins": [f"J{p}USB.A6", f"D{p}ESD.1", f"D{p}ESD.6"]},
            {"name": f"USB{p}_D-", "pins": [f"J{p}USB.A7", f"D{p}ESD.3", f"D{p}ESD.4"]},
        ])
    rel = [
        {"ref": f"J{p}USB", "dx": 0.0, "dy": 0.0, "role": "edge_connector"},
        {"ref": f"D{p}ESD", "dx": 8.0, "dy": 0.0, "role": "esd_inline_with_connector"},
        {"ref": f"R{p}CC1", "dx": 6.0, "dy": -4.0, "role": "cc_pulldown"},
        {"ref": f"R{p}CC2", "dx": 6.0, "dy": 4.0, "role": "cc_pulldown"},
        {"ref": f"F{p}USB", "dx": 12.0, "dy": -3.0, "role": "series_polyfuse"},
        {"ref": f"C{p}USB1", "dx": 15.0, "dy": -3.0, "role": "vbus_decoupling"},
    ]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Route USB_D+/D- as 90 Ohm differential pair", "Place ESD diode inline between USB-C and MCU"]}


def _build_buck_dcdc(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vin = str(params.get("vin_net", "VBUS"))
    vout = str(params.get("vout_net", "+3V3"))
    gnd = str(params.get("gnd_net", "GND"))
    r_top = str(params.get("r_fb_top", "47k"))
    r_bot = str(params.get("r_fb_bot", "15k"))
    ind_val = str(params.get("inductor", "4.7uH"))
    comps = [
        {"reference": f"U{p}BUCK", "value": "TPS562201", "lib_id": "Regulator_Switching:TPS562201", "footprint": "Package_TO_SOT_SMD:SOT-23-6", "lcsc": "C116592", "pins": [{"number": "1", "name": "GND"}, {"number": "2", "name": "SW"}, {"number": "3", "name": "VIN"}, {"number": "4", "name": "VFB"}, {"number": "5", "name": "EN"}, {"number": "6", "name": "VBST"}]},
        {"reference": f"C{p}IN", "value": "10uF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0805_2012Metric", "lcsc": "C15850", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}BST", "value": "100nF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"L{p}1", "value": ind_val, "lib_id": "Device:L", "footprint": "Inductor_SMD:L_4.0x4.0mm_H2.0mm", "lcsc": "C167220", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}OUT", "value": "22uF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0805_2012Metric", "lcsc": "C45783", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"R{p}FB1", "value": r_top, "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C25819", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"R{p}FB2", "value": r_bot, "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C22809", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
    ]
    nets = [
        {"name": vin, "pins": [f"U{p}BUCK.3", f"U{p}BUCK.5", f"C{p}IN.1"]},
        {"name": gnd, "pins": [f"U{p}BUCK.1", f"C{p}IN.2", f"C{p}OUT.2", f"R{p}FB2.2"]},
        {"name": f"BUCK{p}_SW", "pins": [f"U{p}BUCK.2", f"L{p}1.1", f"C{p}BST.1"]},
        {"name": f"BUCK{p}_BST", "pins": [f"U{p}BUCK.6", f"C{p}BST.2"]},
        {"name": vout, "pins": [f"L{p}1.2", f"C{p}OUT.1", f"R{p}FB1.1"]},
        {"name": f"BUCK{p}_FB", "pins": [f"U{p}BUCK.4", f"R{p}FB1.2", f"R{p}FB2.1"]},
    ]
    rel = [
        {"ref": f"U{p}BUCK", "dx": 0.0, "dy": 0.0, "role": "switching_ic"},
        {"ref": f"C{p}IN", "dx": -4.0, "dy": 0.0, "role": "hot_loop_input_cap"},
        {"ref": f"C{p}BST", "dx": 0.0, "dy": -3.5, "role": "bootstrap_cap"},
        {"ref": f"L{p}1", "dx": 5.5, "dy": 0.0, "role": "switching_inductor"},
        {"ref": f"C{p}OUT", "dx": 11.0, "dy": 0.0, "role": "output_bulk_cap"},
        {"ref": f"R{p}FB1", "dx": 4.0, "dy": 4.5, "role": "fb_divider_top"},
        {"ref": f"R{p}FB2", "dx": 0.5, "dy": 4.5, "role": "fb_divider_bot"},
    ]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Keep Cin-IC-L1-Cout hot loop ultra-compact", "Keep SW polygon small to limit EMI", "Route FB away from SW node"]}


def _build_ldo_reg(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vin = str(params.get("vin_net", "+5V"))
    vout = str(params.get("vout_net", "+3V3"))
    gnd = str(params.get("gnd_net", "GND"))
    comps = [
        {"reference": f"U{p}LDO", "value": "AMS1117-3.3", "lib_id": "Regulator_Linear:AMS1117-3.3", "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2", "lcsc": "C6186", "pins": [{"number": "1", "name": "GND"}, {"number": "2", "name": "VO"}, {"number": "3", "name": "VI"}]},
        {"reference": f"C{p}LDO_IN", "value": "10uF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0805_2012Metric", "lcsc": "C15850", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}LDO_OUT", "value": "22uF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0805_2012Metric", "lcsc": "C45783", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
    ]
    nets = [
        {"name": vin, "pins": [f"U{p}LDO.3", f"C{p}LDO_IN.1"]},
        {"name": vout, "pins": [f"U{p}LDO.2", f"C{p}LDO_OUT.1"]},
        {"name": gnd, "pins": [f"U{p}LDO.1", f"C{p}LDO_IN.2", f"C{p}LDO_OUT.2"]},
    ]
    rel = [
        {"ref": f"U{p}LDO", "dx": 0.0, "dy": 0.0, "role": "ldo"},
        {"ref": f"C{p}LDO_IN", "dx": -5.5, "dy": 0.0, "role": "input_cap"},
        {"ref": f"C{p}LDO_OUT", "dx": 5.5, "dy": 0.0, "role": "output_cap"},
    ]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Add copper pour + thermal vias on tab if P_diss > 0.3 W"]}


def _build_mcu_min_system(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vdd = str(params.get("vdd_net", "+3V3"))
    gnd = str(params.get("gnd_net", "GND"))
    xtal_mhz = str(params.get("xtal_mhz", "8MHz"))
    cl_val = str(params.get("load_cap", "18pF"))
    comps = [
        {"reference": f"Y{p}1", "value": xtal_mhz, "lib_id": "Device:Crystal", "footprint": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "lcsc": "C115962", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}X1", "value": cl_val, "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C1647", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}X2", "value": cl_val, "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C1647", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"R{p}RST", "value": "10k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C25804", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}RST", "value": "100nF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}DEC1", "value": "100nF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}DEC2", "value": "100nF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"J{p}SWD", "value": "SWD_Header", "lib_id": "Connector_Generic:Conn_01x04", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "pins": [{"number": "1", "name": "VDD"}, {"number": "2", "name": "SWDIO"}, {"number": "3", "name": "SWCLK"}, {"number": "4", "name": "GND"}]},
    ]
    nets = [
        {"name": vdd, "pins": [f"R{p}RST.1", f"C{p}DEC1.1", f"C{p}DEC2.1", f"J{p}SWD.1"]},
        {"name": gnd, "pins": [f"C{p}X1.2", f"C{p}X2.2", f"C{p}RST.2", f"C{p}DEC1.2", f"C{p}DEC2.2", f"J{p}SWD.4"]},
        {"name": f"MCU{p}_XTAL_IN", "pins": [f"Y{p}1.1", f"C{p}X1.1"]},
        {"name": f"MCU{p}_XTAL_OUT", "pins": [f"Y{p}1.2", f"C{p}X2.1"]},
        {"name": f"MCU{p}_NRST", "pins": [f"R{p}RST.2", f"C{p}RST.1"]},
        {"name": f"MCU{p}_SWDIO", "pins": [f"J{p}SWD.2"]},
        {"name": f"MCU{p}_SWCLK", "pins": [f"J{p}SWD.3"]},
    ]
    rel = [
        {"ref": f"Y{p}1", "dx": 0.0, "dy": 0.0, "role": "crystal_near_mcu"},
        {"ref": f"C{p}X1", "dx": -3.0, "dy": 2.5, "role": "crystal_load_cap"},
        {"ref": f"C{p}X2", "dx": 3.0, "dy": 2.5, "role": "crystal_load_cap"},
        {"ref": f"C{p}DEC1", "dx": -6.0, "dy": -3.0, "role": "vdd_decoupling"},
        {"ref": f"C{p}DEC2", "dx": 6.0, "dy": -3.0, "role": "vdd_decoupling"},
        {"ref": f"R{p}RST", "dx": -6.0, "dy": 4.0, "role": "reset_pullup"},
        {"ref": f"C{p}RST", "dx": -3.0, "dy": 5.5, "role": "reset_cap"},
        {"ref": f"J{p}SWD", "dx": 10.0, "dy": 0.0, "role": "swd_debug"},
    ]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Keep XTAL traces <= 10 mm with GND guard", "Place C_DEC <= 3 mm from MCU VDD pins"]}


def _build_i2c_pullups(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vdd = str(params.get("vdd_net", "+3V3"))
    r_val = str(params.get("pullup_ohm", "4.7k"))
    sda = str(params.get("sda_net", "I2C_SDA"))
    scl = str(params.get("scl_net", "I2C_SCL"))
    comps = [
        {"reference": f"R{p}SDA", "value": r_val, "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C23162", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"R{p}SCL", "value": r_val, "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C23162", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
    ]
    nets = [
        {"name": vdd, "pins": [f"R{p}SDA.1", f"R{p}SCL.1"]},
        {"name": sda, "pins": [f"R{p}SDA.2"]},
        {"name": scl, "pins": [f"R{p}SCL.2"]},
    ]
    rel = [{"ref": f"R{p}SDA", "dx": 0.0, "dy": 0.0, "role": "pullup"}, {"ref": f"R{p}SCL", "dx": 0.0, "dy": 2.5, "role": "pullup"}]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Keep I2C total bus capacitance <= 400 pF (trace <= 150 mm)"]}


def _build_rs485_transceiver(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vdd = str(params.get("vdd_net", "+3V3"))
    gnd = str(params.get("gnd_net", "GND"))
    comps = [
        {"reference": f"U{p}485", "value": "MAX3485", "lib_id": "Interface_UART:MAX3485", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "lcsc": "C8963", "pins": [{"number": "1", "name": "RO"}, {"number": "2", "name": "~RE"}, {"number": "3", "name": "DE"}, {"number": "4", "name": "DI"}, {"number": "5", "name": "GND"}, {"number": "6", "name": "A"}, {"number": "7", "name": "B"}, {"number": "8", "name": "VCC"}]},
        {"reference": f"R{p}TERM", "value": "120", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0805_2012Metric", "lcsc": "C17437", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"C{p}485", "value": "100nF", "lib_id": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric", "lcsc": "C14663", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
        {"reference": f"D{p}485", "value": "SM712", "lib_id": "Power_Protection:SM712", "footprint": "Package_TO_SOT_SMD:SOT-23", "lcsc": "C90830", "pins": [{"number": "1", "name": "A"}, {"number": "2", "name": "B"}, {"number": "3", "name": "GND"}]},
    ]
    nets = [
        {"name": vdd, "pins": [f"U{p}485.8", f"C{p}485.1"]},
        {"name": gnd, "pins": [f"U{p}485.5", f"C{p}485.2", f"D{p}485.3"]},
        {"name": f"RS485{p}_A", "pins": [f"U{p}485.6", f"R{p}TERM.1", f"D{p}485.1"]},
        {"name": f"RS485{p}_B", "pins": [f"U{p}485.7", f"R{p}TERM.2", f"D{p}485.2"]},
        {"name": f"RS485{p}_TX", "pins": [f"U{p}485.4"]},
        {"name": f"RS485{p}_RX", "pins": [f"U{p}485.1"]},
        {"name": f"RS485{p}_DE", "pins": [f"U{p}485.2", f"U{p}485.3"]},
    ]
    rel = [
        {"ref": f"U{p}485", "dx": 0.0, "dy": 0.0, "role": "transceiver"},
        {"ref": f"C{p}485", "dx": -4.5, "dy": 0.0, "role": "decoupling"},
        {"ref": f"R{p}TERM", "dx": 5.5, "dy": -1.5, "role": "termination_120r"},
        {"ref": f"D{p}485", "dx": 8.5, "dy": 0.0, "role": "bus_tvs"},
    ]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Route RS485_A/B as 120 Ohm differential pair", "Place SM712 TVS at bus connector entry"]}


def _build_reverse_polarity_pmos(p: str, params: dict[str, Any]) -> dict[str, Any]:
    vin = str(params.get("vin_net", "VIN_RAW"))
    vout = str(params.get("vout_net", "VIN_PROT"))
    gnd = str(params.get("gnd_net", "GND"))
    comps = [
        {"reference": f"Q{p}REV", "value": "AO3401A", "lib_id": "Device:Q_PMOS_GSD", "footprint": "Package_TO_SOT_SMD:SOT-23", "lcsc": "C15127", "pins": [{"number": "1", "name": "G"}, {"number": "2", "name": "S"}, {"number": "3", "name": "D"}]},
        {"reference": f"D{p}Z1", "value": "12V", "lib_id": "Device:D_Zener", "footprint": "Diode_SMD:D_SOD-123", "lcsc": "C8062", "pins": [{"number": "1", "name": "K"}, {"number": "2", "name": "A"}]},
        {"reference": f"R{p}G1", "value": "100k", "lib_id": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric", "lcsc": "C25803", "pins": [{"number": "1", "name": "1"}, {"number": "2", "name": "2"}]},
    ]
    nets = [
        {"name": vin, "pins": [f"Q{p}REV.3"]},
        {"name": vout, "pins": [f"Q{p}REV.2", f"D{p}Z1.1"]},
        {"name": f"PMOS{p}_GATE", "pins": [f"Q{p}REV.1", f"D{p}Z1.2", f"R{p}G1.1"]},
        {"name": gnd, "pins": [f"R{p}G1.2"]},
    ]
    rel = [
        {"ref": f"Q{p}REV", "dx": 0.0, "dy": 0.0, "role": "pmos_switch"},
        {"ref": f"D{p}Z1", "dx": 4.0, "dy": -2.0, "role": "vgs_clamp"},
        {"ref": f"R{p}G1", "dx": 4.0, "dy": 2.0, "role": "gate_pulldown"},
    ]
    return {"components": comps, "nets": nets, "relative_layout": rel, "design_rules": ["Connect Drain to VIN_RAW and Source to VIN_PROT so body diode conducts on forward polarity"]}


_BLOCK_BUILDERS = {
    "usb_c_power_esd": ("USB-C 2.0 receptacle + 5.1k CC + polyfuse + USBLC6 ESD + decoupling", _build_usb_c_power_esd),
    "buck_dcdc": ("Synchronous Buck DC-DC converter with Cin/Cout hot-loop, bootstrap & FB divider", _build_buck_dcdc),
    "ldo_reg": ("AMS1117-3.3 linear regulator with input/output bulk capacitors", _build_ldo_reg),
    "mcu_min_system": ("MCU support cluster: crystal + load caps + RC reset + decoupling + SWD header", _build_mcu_min_system),
    "i2c_pullups": ("I2C SDA/SCL pull-up resistor pair", _build_i2c_pullups),
    "rs485_transceiver": ("RS-485 transceiver with 120 Ohm termination, decoupling & SM712 TVS", _build_rs485_transceiver),
    "reverse_polarity_pmos": ("High-side P-MOSFET reverse-polarity protection with 12V Vgs clamp", _build_reverse_polarity_pmos),
}


def list_circuit_blocks() -> dict[str, Any]:
    """Return available verified hardware subcircuit blocks and descriptions."""
    return {
        "status": "ok",
        "count": len(_BLOCK_BUILDERS),
        "blocks": [{"name": k, "description": desc} for k, (desc, _) in sorted(_BLOCK_BUILDERS.items())],
    }


def insert_circuit_block(
    block_name: str,
    sch_path: str,
    project_name: str,
    prefix: str = "",
    params: dict[str, Any] | None = None,
    origin_x: float = 20.0,
    origin_y: float = 20.0,
) -> dict[str, Any]:
    """Append a verified hardware subcircuit into `.kicad_sch` and return absolute PCB placement targets & design rules."""
    key = block_name.strip().lower()
    if key not in _BLOCK_BUILDERS:
        return {"status": "error", "error": f"Unknown circuit block '{block_name}'. Use: {sorted(_BLOCK_BUILDERS)}."}

    _desc, builder = _BLOCK_BUILDERS[key]
    p = f"_{prefix.strip()}_" if prefix.strip() else ""
    spec = builder(p, params or {})

    target = Path(sch_path).expanduser().resolve()
    append_mode = target.is_file() and target.stat().st_size > 20
    sch_res = schematic_generator.create_schematic(
        output_path=str(target),
        project_name=project_name,
        components=spec["components"],
        nets=spec["nets"],
        append=append_mode,
    )
    pcb_targets = {
        item["ref"]: {
            "x": round(float(origin_x) + float(item["dx"]), 2),
            "y": round(float(origin_y) + float(item["dy"]), 2),
            "anchor": "center",
            "role": item["role"],
        }
        for item in spec["relative_layout"]
    }
    return {
        "status": sch_res.get("status", "ok"),
        "block_name": key,
        "sch_path": str(target),
        "component_refs": [c["reference"] for c in spec["components"]],
        "net_names": [n["name"] for n in spec["nets"]],
        "recommended_pcb_placements": pcb_targets,
        "design_rules": spec["design_rules"],
        "next_step": "Run pcb_nets(action='sync_from_schematic', place_missing_footprints=True) then apply recommended_pcb_placements via pcb_layout(action='update').",
    }
