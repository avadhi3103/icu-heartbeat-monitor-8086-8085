"""Board-level wiring: CPU host, peripherals and the 1 ms time-slice scheduler."""

from sim.bus import Bus
from sim.cpu8086_host import Cpu8086Host, INSTR_PER_MS
from sim.eventlog import EventLog
from sim.periph.adc0809 import ADC0809
from sim.periph.dac import DACLatch
from sim.periph.pic8259 import PIC8259
from sim.periph.pit8254 import PIT8254
from sim.periph.ppi8255 import PPI8255
from tools import build

SUB_SLICES = 10                               # 10 x 500 instructions = 1 ms
SUB_INSTR = INSTR_PER_MS // SUB_SLICES
SUB_US = 1000 // SUB_SLICES
PIT_CLK_PER_MS = 100                          # CLK0 = 100 kHz


class System:
    def __init__(self, ctrl_bin=build.CTRL_BIN):
        self.time_ms = 0
        self.log = EventLog()
        self.log.clock = lambda: self.time_ms
        self.bus = Bus(self.log)

        # 8255-A process I/O, ADC0809, DACs
        self.ppiA = PPI8255("8255-A")
        self.ppiB = PPI8255("8255-B")
        self.adc = ADC0809()
        self.dac_inlet = DACLatch("inlet")
        self.dac_outlet = DACLatch("outlet")
        self.buttons = 0                       # PC5-PC7 levels
        self.ppiA.pins_a = lambda: self.adc.data          # OE tied high
        self.ppiA.pins_c = self._ppiA_port_c_pins
        self.ppiA.on_c = self._ppiA_port_c_out

        # 8259 PIC and 8254 PIT; OUT0 drives IR4
        self.pic = PIC8259(self.log)
        self.pit = PIT8254()
        self.pit.counters[0].on_out = lambda level: self.pic.set_irq(4, level)
        self.estop = False                     # E-stop line (1 = pressed)
        self._estop_prev = False

        self.bus.attach(0x20, self.pic, 2, "8259")
        self.bus.attach(0x40, self.pit, 4, "8254")
        self.bus.attach(0x80, self.ppiA, 4, "8255-A")
        self.bus.attach(0xA0, self.ppiB, 4, "8255-B")
        self.bus.attach(0x90, self.dac_inlet, 1, "DAC-inlet")
        self.bus.attach(0x92, self.dac_outlet, 1, "DAC-outlet")

        with open(ctrl_bin, "rb") as f:
            self.cpu = Cpu8086Host(self.bus, f.read(), self.log)
        self.symbols = build.parse_map()

    # ---------------------------------------------------------------- wiring
    def _ppiA_port_c_pins(self):
        return (self.adc.eoc << 4) | (self.buttons & 0xE0) | 0x0F

    def _ppiA_port_c_out(self, value):
        self.adc.set_pins(value & 0x07, (value >> 3) & 1)

    # -------------------------------------------------------------- stepping
    def step_ms(self):
        """One 1 ms slice: 5000 instructions, then hardware, then interrupts."""
        for _ in range(SUB_SLICES):
            self.cpu.run(SUB_INSTR)
            self.adc.advance(SUB_US)
        self.time_ms += 1
        self.pit.clock(0, PIT_CLK_PER_MS)
        self.service_interrupts()

    def service_interrupts(self):
        """Sample NMI (rising edge, ignores IF), then INTR (needs IF = 1)."""
        if self.estop and not self._estop_prev:
            self.cpu.nmi()
        self._estop_prev = self.estop
        self.cpu.intr(self.pic)

    def run_ms(self, ms):
        for _ in range(ms):
            self.step_ms()

    # ------------------------------------------------------------ inspection
    def sym(self, name):
        return self.symbols[name]

    def ram(self, name, n=1):
        data = self.cpu.read(0x1000, self.symbols[name], n)
        return data[0] if n == 1 else data
