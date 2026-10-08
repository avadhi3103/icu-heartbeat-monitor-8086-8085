"""8086 vitals program (asm8086/vitals.asm) run on Unicorn."""

import pytest

from reference import Vitals8086
from tools import build


def settled(**inputs):
    return Vitals8086().settle(40, **inputs)


def test_healthy_patient():
    o = settled()
    assert 73 <= o["HR"] <= 77
    assert 118 <= o["SYS"] <= 122 and o["DIA"] == 80
    assert 97 <= o["SPO2"] <= 98 and o["RR"] == 15
    assert o["RHYTHM"] == 0
    assert o["MAP"] == (o["SYS"] + 2 * o["DIA"]) // 3


def test_heart_failure_levels_raise_hr_and_lower_bp():
    mild, severe = settled(heart=1), settled(heart=2)
    assert 93 <= mild["HR"] <= 97 and 104 <= mild["SYS"] <= 108
    assert severe["HR"] >= 118 and severe["SYS"] <= 82
    assert severe["RHYTHM"] == 3                          # irregular


@pytest.mark.parametrize("vent, rr", [(0, 0), (1, 14)])
def test_cardiac_arrest_is_immediate_flat_line(vent, rr):
    v = Vitals8086()
    v.settle(10)
    o = v.run(heart=3, vent=vent)                          # first second of arrest
    assert (o["HR"], o["SYS"], o["DIA"], o["MAP"], o["SPO2"]) == (0, 0, 0, 0, 0)
    assert o["RHYTHM"] == 4
    o = v.settle(30, heart=3, vent=vent)
    assert o["RR"] == rr                                   # ventilator keeps breathing


def test_lung_failure_and_ventilator_restores_half_the_oxygen():
    off, on = settled(lung=3), settled(lung=3, vent=1)
    assert off["SPO2"] <= 69 and off["RR"] == 37
    assert 82 <= on["SPO2"] <= 83 and on["RR"] == 14
    assert off["HR"] > 100 and off["RHYTHM"] == 1          # tachycardia


def test_brain_failure_cushing_and_apnea():
    off, on = settled(brain=3), settled(brain=3, vent=1)
    assert off["RR"] == 0 and off["SPO2"] <= 63            # stops breathing
    assert off["HR"] <= 41 and off["SYS"] >= 169           # slow heart, high BP
    assert off["RHYTHM"] == 2
    assert on["RR"] == 14 and on["SPO2"] >= 97             # ventilator breathes


def test_kidney_failure_high_bp_slow_irregular():
    o = settled(kidney=3)
    assert o["SYS"] >= 159 and o["DIA"] == 100
    assert o["HR"] <= 46 and o["RHYTHM"] == 3


def test_liver_failure_low_bp_fast_heart():
    o = settled(liver=3)
    assert o["SYS"] <= 86 and o["HR"] >= 104


def test_values_change_gradually():
    v = Vitals8086()
    v.settle(30)
    first = v.run(lung=3)["SPO2"]
    assert first >= 90                                     # 1/4 of the way per second
    later = v.settle(5, lung=3)["SPO2"]
    assert first > later > 68


def test_limits_hold_with_everything_failing():
    for _ in range(3):
        o = settled(lung=3, kidney=3, liver=3, brain=3)
        assert 20 <= o["HR"] <= 221 and 50 <= o["SYS"] <= 241
        assert o["DIA"] <= o["SYS"] - 14 and 40 <= o["SPO2"] <= 100 and o["RR"] <= 50


def test_noise_makes_readings_vary_a_little():
    v = Vitals8086()
    v.settle(30)
    hrs = {v.run()["HR"] for _ in range(30)}
    assert len(hrs) > 1 and min(hrs) >= 74 and max(hrs) <= 76


def test_nasm_rejects_non_8086_instruction(tmp_path):
    src = tmp_path / "bad.asm"
    src.write_text("bits 16\ncpu 8086\norg 0\n    push 5\n")
    r = build.nasm(str(src), str(tmp_path / "bad.bin"))
    assert r.returncode != 0
