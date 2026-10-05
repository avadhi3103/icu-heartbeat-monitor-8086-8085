"""Intel 8254 Programmable Interval Timer.

Chip registers: 0, 1, 2 = counters, 3 = control word.
Control word: SC1 SC0 | RW1 RW0 | M2 M1 M0 | BCD
    RW = 00 counter latch, 01 LSB only, 10 MSB only, 11 LSB then MSB

Mode 2 (rate generator) is modelled clock by clock:
  * writing the control word sets OUT high;
  * the count N is loaded on the CLK pulse after it has been written;
  * the counter decrements on each CLK; when it reaches 1, OUT goes LOW for
    one clock period; on the next CLK the counter reloads N and OUT returns
    HIGH. The period is therefore exactly N clocks.
Mode 0 (interrupt on terminal count) and a simplified mode 3 (square wave)
are also provided; the other modes fall back to mode-0 behaviour.
"""


class Counter:
    def __init__(self, index):
        self.index = index
        self.mode = 0
        self.rw = 3
        self.bcd = False
        self.reload = 0           # N as written (0 means 65536)
        self.ce = 0               # counting element
        self.out = True
        self.pending_load = False
        self.armed = False        # a count has been written
        self.write_lsb_next = True
        self._lsb = 0
        self.latched = None
        self.read_lsb_next = True
        self._half_left = 0       # mode 3 bookkeeping
        self.on_out = None        # callback(level)

    def _set_out(self, level):
        if level != self.out:
            self.out = level
            if self.on_out:
                self.on_out(level)

    # -------------------------------------------------------------- program
    def control(self, value):
        rw = (value >> 4) & 3
        if rw == 0:                           # counter latch command
            self.latched = self.ce
            self.read_lsb_next = True
            return
        self.rw = rw
        self.mode = (value >> 1) & 7
        if self.mode > 5:
            self.mode &= 3                    # 6, 7 alias modes 2, 3
        self.bcd = bool(value & 1)
        self.armed = False
        self.write_lsb_next = True
        self._set_out(self.mode != 0)         # mode 0: OUT low; others: high

    def write(self, value):
        if self.rw == 1:
            self._load(value)
        elif self.rw == 2:
            self._load(value << 8)
        elif self.write_lsb_next:
            self._lsb = value
            self.write_lsb_next = False
            if self.mode == 0:
                self._set_out(False)
        else:
            self.write_lsb_next = True
            self._load(self._lsb | (value << 8))

    def _load(self, n):
        self.reload = n & 0xFFFF
        self.pending_load = True
        self.armed = True
        if self.mode == 0:
            self._set_out(False)

    def read(self):
        val = self.latched if self.latched is not None else self.ce
        if self.rw == 2 or (self.rw == 3 and not self.read_lsb_next):
            byte = (val >> 8) & 0xFF
            self.read_lsb_next = True
            self.latched = None
        else:
            byte = val & 0xFF
            if self.rw == 3:
                self.read_lsb_next = False
            else:
                self.latched = None
        return byte

    # ---------------------------------------------------------------- clock
    @property
    def n(self):
        return self.reload if self.reload else 0x10000

    def clock(self, pulses=1):
        """Apply `pulses` CLK pulses (batched where nothing happens)."""
        while pulses > 0:
            if not self.armed:
                return
            if self.pending_load:
                self.ce = self.n & 0xFFFF
                self.pending_load = False
                self._half_left = (self.n + 1) // 2
                pulses -= 1
                if self.mode in (2, 3):
                    self._set_out(True)
                continue
            if self.mode == 2:
                if self.ce == 1:              # OUT was low for this clock
                    self.ce = self.n & 0xFFFF
                    self._set_out(True)
                    pulses -= 1
                    continue
                cur = self.ce if self.ce else 0x10000
                k = min(pulses, cur - 1)      # clocks until the count reaches 1
                self.ce = (cur - k) & 0xFFFF
                pulses -= k
                if self.ce == 1:
                    self._set_out(False)
            elif self.mode == 3:
                # simplified square wave: CE counts the clocks left in the
                # current half period (high = ceil(N/2), low = floor(N/2))
                if self._half_left <= 0:
                    self._half_left = (self.n + 1) // 2
                k = min(pulses, self._half_left)
                self._half_left -= k
                pulses -= k
                if self._half_left == 0:
                    self._set_out(not self.out)
                    self._half_left = (self.n + 1) // 2 if self.out else self.n // 2
                self.ce = self._half_left & 0xFFFF
            else:                             # mode 0 (and fallback)
                cur = self.ce if self.ce else 0x10000
                k = min(pulses, cur)
                cur -= k
                pulses -= k
                self.ce = cur & 0xFFFF
                if cur == 0:
                    self._set_out(True)
                    self.ce = 0xFFFF
                    pulses = 0                # count continues; OUT stays high


class PIT8254:
    def __init__(self):
        self.counters = [Counter(i) for i in range(3)]

    def read(self, reg):
        if reg < 3:
            return self.counters[reg].read()
        return 0xFF

    def write(self, reg, value):
        if reg < 3:
            self.counters[reg].write(value)
            return
        sc = value >> 6
        if sc == 3:                          # read-back command (not modelled)
            return
        self.counters[sc].control(value)

    def clock(self, index, pulses):
        self.counters[index].clock(pulses)
