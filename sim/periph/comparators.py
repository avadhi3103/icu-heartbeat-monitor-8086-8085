"""Hard-wired trip comparators (LM339-style, with hysteresis) and the status buffer.

These are the HARD-TRIP layer of a defence-in-depth design. They watch their
own trip transmitters (independent of the control sensors read through the
ADC), so a stuck or open control sensor cannot blind them. Their outputs are
wired to 8259 IR0-IR3; the 8086's software WARNING checks are a separate,
earlier layer.

A 74LS244 buffer at port B0h lets the 8086 read the live comparator levels,
the master-relay feedback and the E-stop line (needed to validate RESET).
"""


class Comparator:
    def __init__(self, name, trip, reset):
        self.name = name
        self.trip = trip          # output goes high above this
        self.reset = reset        # and returns low below this (hysteresis)
        self.out = False

    def update(self, value):
        if self.out:
            if value < self.reset:
                self.out = False
        elif value > self.trip:
            self.out = True
        return self.out


class TripComparators:
    def __init__(self):
        self.overpressure = Comparator("OVERPRESSURE", 6.0, 5.7)    # bar   -> IR0
        self.overtemp = Comparator("OVERTEMP", 100.0, 97.0)          # degC  -> IR1
        self.high_level = Comparator("HIGH-HIGH LEVEL", 95.0, 93.0)  # %     -> IR2
        self.sensor_open = False                                     # detector -> IR3

    def update(self, pressure, temperature, level, any_sensor_open):
        self.overpressure.update(pressure)
        self.overtemp.update(temperature)
        self.high_level.update(level)
        self.sensor_open = bool(any_sensor_open)

    @property
    def lines(self):
        """IR0..IR3 levels."""
        return [self.overpressure.out, self.overtemp.out,
                self.high_level.out, self.sensor_open]


class StatusBuffer:
    """Read-only 74LS244 at port B0h.

    bit0 OVP comparator, bit1 OVT, bit2 HH-level, bit3 sensor-open,
    bit6 master relay energised (8085 SOD), bit7 E-stop pressed.
    """

    def __init__(self, source):
        self.source = source      # callable returning the status byte

    def read(self, reg):
        return self.source() & 0xFF

    def write(self, reg, value):
        pass                      # input-only buffer: writes go nowhere
