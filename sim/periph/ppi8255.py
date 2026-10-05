"""Intel 8255A Programmable Peripheral Interface (mode 0 + BSR).

Chip registers (chip A1 A0): 0 = port A, 1 = port B, 2 = port C, 3 = control.

Control word, D7 = 1 (mode set):
    D6 D5  group A mode (00 = mode 0)
    D4     port A        1 = input
    D3     port C upper  1 = input
    D2     group B mode  (0 = mode 0)
    D1     port B        1 = input
    D0     port C lower  1 = input
  A mode-set clears every output latch to 0 (as the real chip does).

Control word, D7 = 0 (Bit Set/Reset, port C only):
    D3 D2 D1  bit number (0..7)
    D0        1 = set, 0 = reset

External pins are supplied by the system through `pins_a`, `pins_b` and
`pins_c` callables; output changes are reported through the `on_*` callbacks.
"""


class PPI8255:
    def __init__(self, name="8255"):
        self.name = name
        self.control = 0x9B           # reset state: all ports input, mode 0
        self.latch = [0, 0, 0]        # output latches A, B, C
        self.pins_a = lambda: 0xFF    # external input levels
        self.pins_b = lambda: 0xFF
        self.pins_c = lambda: 0xFF
        self.on_a = None              # callbacks(value) when an output latch changes
        self.on_b = None
        self.on_c = None
        self.mode_errors = 0

    # --- direction helpers -------------------------------------------------
    @property
    def a_input(self):
        return bool(self.control & 0x10)

    @property
    def b_input(self):
        return bool(self.control & 0x02)

    @property
    def cu_input(self):
        return bool(self.control & 0x08)

    @property
    def cl_input(self):
        return bool(self.control & 0x01)

    def c_output_mask(self):
        mask = 0
        if not self.cu_input:
            mask |= 0xF0
        if not self.cl_input:
            mask |= 0x0F
        return mask

    # --- bus interface ------------------------------------------------------
    def read(self, reg):
        if reg == 0:
            return self.pins_a() if self.a_input else self.latch[0]
        if reg == 1:
            return self.pins_b() if self.b_input else self.latch[1]
        if reg == 2:
            out_mask = self.c_output_mask()
            return (self.latch[2] & out_mask) | (self.pins_c() & ~out_mask & 0xFF)
        return 0xFF                    # control register is write-only

    def write(self, reg, value):
        value &= 0xFF
        if reg == 0:
            self._set_latch(0, value)
        elif reg == 1:
            self._set_latch(1, value)
        elif reg == 2:
            self._set_latch(2, value)
        else:
            self._write_control(value)

    def _write_control(self, value):
        if value & 0x80:                               # mode-set word
            if value & 0x64:                           # group A/B mode != 0
                self.mode_errors += 1                  # only mode 0 is modelled
            self.control = value
            for i in range(3):                         # mode set clears outputs
                self._set_latch(i, 0, force=True)
        else:                                          # BSR word
            bit = (value >> 1) & 0x07
            new = self.latch[2]
            if value & 1:
                new |= (1 << bit)
            else:
                new &= ~(1 << bit) & 0xFF
            self._set_latch(2, new)

    def _set_latch(self, idx, value, force=False):
        old = self.latch[idx]
        self.latch[idx] = value
        if old != value or force:
            cb = (self.on_a, self.on_b, self.on_c)[idx]
            if cb is not None:
                cb(self.output_value(idx))

    def output_value(self, idx):
        """Level actually driven on the pins of a port (inputs float high)."""
        if idx == 0:
            return 0xFF if self.a_input else self.latch[0]
        if idx == 1:
            return 0xFF if self.b_input else self.latch[1]
        mask = self.c_output_mask()
        return (self.latch[2] & mask) | (~mask & 0xFF)
