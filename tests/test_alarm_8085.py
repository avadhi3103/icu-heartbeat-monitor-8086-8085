"""8085 alarm program (asm8085/alarm.asm) run on the 8085 emulator."""

import pytest

from reference import Alarm8085

NORMAL = dict(HR=75, SYS=120, DIA=80, MAP=93, SPO2=98, RR=15, RHYTHM=0)


def check(**changes):
    v = dict(NORMAL, **changes)
    return Alarm8085().run(v)


def test_normal_vitals_no_alarm():
    assert check() == {"LEVEL": 0, "BITS": 0, "COUNT": 0}


@pytest.mark.parametrize("name, value, level, bit", [
    ("HR", 50, 0, 0), ("HR", 49, 1, 0x01), ("HR", 39, 2, 0x01),
    ("HR", 120, 0, 0), ("HR", 121, 1, 0x01), ("HR", 150, 1, 0x01), ("HR", 151, 2, 0x01),
    ("SYS", 90, 0, 0), ("SYS", 89, 1, 0x02), ("SYS", 79, 2, 0x02),
    ("SYS", 161, 1, 0x02), ("SYS", 201, 2, 0x02),
    ("SPO2", 92, 0, 0), ("SPO2", 91, 1, 0x04), ("SPO2", 84, 2, 0x04),
    ("RR", 10, 0, 0), ("RR", 9, 1, 0x08), ("RR", 5, 2, 0x08),
    ("RR", 26, 1, 0x08), ("RR", 36, 2, 0x08),
    ("RHYTHM", 3, 1, 0x10), ("RHYTHM", 4, 2, 0x10), ("RHYTHM", 1, 0, 0),
])
def test_limits(name, value, level, bit):
    r = check(**{name: value})
    assert (r["LEVEL"], r["BITS"]) == (level, bit)


def test_worst_level_wins_and_bits_combine():
    r = check(HR=130, SPO2=80)                    # warning + critical
    assert r["LEVEL"] == 2 and r["BITS"] == 0x05


def test_critical_counter_counts_and_resets():
    a = Alarm8085()
    crit = dict(NORMAL, SPO2=70)
    assert [a.run(crit)["COUNT"] for _ in range(3)] == [1, 2, 3]
    assert a.run(NORMAL)["COUNT"] == 0
