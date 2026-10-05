"""Intel 8259A Programmable Interrupt Controller (single, 8086 mode).

Chip A0 = 0 (CPU port 20h): ICW1, OCW2, OCW3 writes; IRR/ISR reads
Chip A0 = 1 (CPU port 22h): ICW2, ICW3, ICW4, OCW1 writes; IMR reads

Modelled exactly:
  * IRR - set by a rising edge on IRn (edge mode) or by the level (LTIM = 1)
  * IMR - OCW1, masks requests from reaching the priority resolver
  * ISR - set on INTA, cleared by EOI
  * fully nested priority: IR0 highest ... IR7 lowest. INT is asserted only
    for an unmasked request whose priority is HIGHER than every bit in ISR,
    so a lower or equal request stays pending in IRR until EOI.
Whether the CPU actually accepts INT depends on its IF flag; a safety ISR that
never executes STI therefore can't be interrupted by a higher IRQ either.
"""


class PIC8259:
    def __init__(self, log=None):
        self.log = log
        self.irr = 0
        self.isr = 0
        self.imr = 0xFF
        self.lines = 0                 # current IR pin levels
        self.icw = [None, None, None, None]
        self.base = 0x08               # ICW2 T7-T3
        self.ltim = False              # level-triggered mode
        self.single = True
        self.icw4_needed = False
        self.aeoi = False
        self.expect = 0                # next ICW expected (0 = initialised)
        self.read_isr = False          # OCW3 RIS
        self.last_type = None          # vector of the most recent INTA
        self.ready = False

    # ------------------------------------------------------------- IR inputs
    def set_irq(self, n, level):
        bit = 1 << n
        old = bool(self.lines & bit)
        if level:
            self.lines |= bit
            if self.ltim or not old:   # edge mode: only a 0 -> 1 transition latches
                self.irr |= bit
        else:
            self.lines &= ~bit
            if self.ltim:
                self.irr &= ~bit

    def pulse_irq(self, n):
        """Low-to-high edge on IRn (e.g. 8254 OUT0 returning high)."""
        self.set_irq(n, 0)
        self.set_irq(n, 1)

    # ------------------------------------------------------ priority resolver
    @staticmethod
    def _highest(bits):
        for i in range(8):
            if bits & (1 << i):
                return i
        return None

    @property
    def int_line(self):
        if not self.ready:
            return False
        req = self._highest(self.irr & ~self.imr & 0xFF)
        if req is None:
            return False
        svc = self._highest(self.isr)
        return svc is None or req < svc   # fully nested: strictly higher priority

    def inta(self):
        """Both INTA pulses: set ISR, clear IRR, return the vector type."""
        req = self._highest(self.irr & ~self.imr & 0xFF)
        if req is None:
            req = 7                        # spurious interrupt -> IR7
        else:
            self.irr &= ~(1 << req)
            if not self.aeoi:
                self.isr |= (1 << req)
        vtype = (self.base & 0xF8) | req
        self.last_type = vtype
        return vtype

    # ------------------------------------------------------------ bus access
    def read(self, a0):
        if a0 & 1:
            return self.imr
        return self.isr if self.read_isr else self.irr

    def write(self, a0, value):
        value &= 0xFF
        if (a0 & 1) == 0:
            if value & 0x10:               # ICW1 (D4 = 1)
                self.icw = [value, None, None, None]
                self.ltim = bool(value & 0x08)
                self.single = bool(value & 0x02)
                self.icw4_needed = bool(value & 0x01)
                self.imr = 0
                self.isr = 0
                self.irr = 0 if not self.ltim else self.lines
                self.read_isr = False
                self.aeoi = False
                self.ready = False
                self.expect = 2
            elif value & 0x08:             # OCW3 (D4 = 0, D3 = 1)
                if value & 0x02:           # RR: select IRR/ISR for reads
                    self.read_isr = bool(value & 0x01)
            else:                          # OCW2 (D4 = 0, D3 = 0)
                self._ocw2(value)
            return
        # A0 = 1
        if self.expect == 2:
            self.icw[1] = value
            self.base = value & 0xF8
            self.expect = 3 if not self.single else (4 if self.icw4_needed else 0)
        elif self.expect == 3:
            self.icw[2] = value
            self.expect = 4 if self.icw4_needed else 0
        elif self.expect == 4:
            self.icw[3] = value
            self.aeoi = bool(value & 0x02)
            self.expect = 0
        else:
            self.imr = value               # OCW1
        if self.expect == 0:
            self.ready = True

    def _ocw2(self, value):
        cmd = value >> 5                   # R SL EOI
        if cmd == 0b001:                   # non-specific EOI
            n = self._highest(self.isr)
            if n is not None:
                self.isr &= ~(1 << n)
                self._log_eoi(n)
        elif cmd == 0b011:                 # specific EOI
            n = value & 7
            self.isr &= ~(1 << n)
            self._log_eoi(n)

    def _log_eoi(self, n):
        if self.log:
            self.log.add("HOST", f"EOI IR{n} (ISR={self.isr:08b})")
