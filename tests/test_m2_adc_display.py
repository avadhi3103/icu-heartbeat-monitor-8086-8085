"""M2: READ_ADC and the display path, executed as 8086 machine code."""

import pytest

from sim.system import System

SEG = [0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F]


def decode(pattern):
    return " " if pattern == 0 else str(SEG.index(pattern))


def set_counts(sys_, ch, counts):
    sys_.plant.faults.sensor_stuck[ch] = counts     # transmitter pinned to a value


@pytest.mark.parametrize("counts", [0, 17, 119, 153, 170, 255])
def test_read_adc_and_display(counts):
    s = System()
    set_counts(s, 0, counts)
    set_counts(s, 1, 40)
    set_counts(s, 2, 153)
    set_counts(s, 3, 200)
    s.run_ms(150)                              # first IRQ4 tick at ~100 ms
    assert list(s.ram("RAW", 4)) == [counts, 40, 153, 200]
    assert s.ppiA.control == 0x98 and s.ppiB.control == 0x80
    degc = counts * 150 // 255
    shown = "".join(decode(s.ppiB.latch[i]) for i in range(3))
    assert shown == f"{degc:>3d}"
    assert s.ram("TEMP_C") == degc
    assert s.ram("SENSOR_FLT") == 0
    assert s.bus.errors == 0
