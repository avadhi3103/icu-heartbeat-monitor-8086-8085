"""M4: control laws in the 8086 binary, observed through the port latches."""

import pytest

from sim.system import System


def run_with(level, temp=119, ms=400):
    s = System()
    s.plant.faults.sensor_stuck.update({0: temp, 2: level})
    s.run_ms(150)
    s.press("START")
    s.run_ms(ms)
    assert s.mode == "RUN"
    return s


@pytest.mark.parametrize("level, expected", [
    (153, 0),          # at set point: err = 0
    (140, 52),         # err 13 * 4
    (100, 212),        # err 53 * 4
    (60, 255),         # err 93 * 4 = 372 -> clamped high
    (200, 0),          # err -47 -> clamped low (signed compare)
])
def test_inlet_p_control_with_clamps(level, expected):
    s = run_with(level)
    assert s.ram("CMD_IN") == expected
    assert s.dac_inlet.value == expected
    assert s.dac_outlet.value == 0x60


def test_heater_hysteresis():
    s = run_with(153, temp=110)
    assert s.port_b & 0x02                       # below 116: on
    s.plant.faults.sensor_stuck[0] = 119
    s.run_ms(200)
    assert s.port_b & 0x02                       # inside band: holds
    s.plant.faults.sensor_stuck[0] = 123
    s.run_ms(200)
    assert not s.port_b & 0x02                   # above 122: off
    s.plant.faults.sensor_stuck[0] = 119
    s.run_ms(200)
    assert not s.port_b & 0x02                   # inside band: holds off
    s.plant.faults.sensor_stuck[0] = 115
    s.run_ms(200)
    assert s.port_b & 0x02


def test_pump_needs_level_above_20_percent():
    assert run_with(52).port_b & 0x01
    assert not run_with(51).port_b & 0x01


def test_stop_returns_to_idle_outputs_off():
    s = run_with(140, temp=100)
    s.press("STOP")
    s.run_ms(300)
    assert s.mode == "IDLE"
    assert s.port_b & 0x7F == 0x20               # only the READY lamp
    assert s.dac_inlet.value == 0 and s.dac_outlet.value == 0


def test_temperature_warning_turns_cooling_on():
    s = run_with(153, temp=160)
    assert s.port_b & 0x04 and not s.port_b & 0x02 and s.port_b & 0x08
    assert s.log.find("8086", "WARNING temperature")
