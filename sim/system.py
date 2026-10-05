"""Board-level wiring: CPU host, peripherals and the 1 ms time-slice scheduler."""

from sim.bus import Bus
from sim.cpu8086_host import Cpu8086Host, INSTR_PER_MS
from sim.eventlog import EventLog
from sim.periph.adc0809 import ADC0809
from sim.periph.dac import DACLatch
from sim.periph.ppi8255 import PPI8255
from tools import build

SUB_SLICES = 10                               # 10 x 500 instructions = 1 ms
SUB_INSTR = INSTR_PER_MS // SUB_SLICES
SUB_US = 1000 // SUB_SLICES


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
        for _ in range(SUB_SLICES):
            self.cpu.run(SUB_INSTR)
            self.adc.advance(SUB_US)
        self.time_ms += 1

    def run_ms(self, ms):
        for _ in range(ms):
            self.step_ms()

    # ------------------------------------------------------------ inspection
    def sym(self, name):
        return self.symbols[name]

    def ram(self, name, n=1):
        data = self.cpu.read(0x1000, self.symbols[name], n)
        return data[0] if n == 1 else data
