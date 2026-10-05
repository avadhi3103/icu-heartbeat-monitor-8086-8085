"""Board-level wiring: CPU hosts, peripherals, plant and the 1 ms scheduler.

Signal path
    plant -> transmitters -> ADC0809 -> 8255-A PA -> 8086
    8086 -> 8255-A PB / DAC latches -> (master relay) -> actuators -> plant
    trip comparators -> 8259 IR0-IR3 -> 8086 INTR;  8254 OUT0 -> IR4
    E-stop -> 8086 NMI and 8085 TRAP (and 8085 SID, status buffer bit 7)
    8086 PB7 heartbeat -> 8085 RST 7.5;  8085 SOD -> master power relay

One call to step_ms() = 1 ms of simulated time:
    1. present the plant's transmitter voltages to the ADC
    2. run the 8086 for 5000 instructions in 10 sub-slices of 500; the ADC is
       advanced 100 us after each sub-slice (EOC timing)
    3. advance the plant 1 ms with the actuators the relay lets through
    4. update the trip comparators -> 8259 IR0-IR3
    5. clock the 8254 (100 clocks at 100 kHz) -> OUT0 -> 8259 IR4
    6. run the 8085 watchdog for 3000 T-states (3 MHz)
    7. NMI on an E-stop rising edge, then INTR/INTA if IF = 1
"""

from sim.bus import Bus
from sim.cpu8085 import Cpu8085
from sim.cpu8086_host import Cpu8086Host, INSTR_PER_MS
from sim.eventlog import EventLog
from sim.periph.adc0809 import ADC0809
from sim.periph.comparators import StatusBuffer, TripComparators
from sim.periph.dac import DACLatch
from sim.periph.pic8259 import PIC8259
from sim.periph.pit8254 import PIT8254
from sim.periph.ppi8255 import PPI8255
from sim.plant import Actuators, Plant
from tools import build
from tools.asm8085 import read_symbols

SUB_SLICES = 10                               # 10 x 500 instructions = 1 ms
SUB_INSTR = INSTR_PER_MS // SUB_SLICES
SUB_US = 1000 // SUB_SLICES
PIT_CLK_PER_MS = 100                          # CLK0 = 100 kHz
T_STATES_PER_MS = 3000                        # 8085 at 3 MHz
BUTTON_HOLD_MS = 200                          # a "press" holds the line this long
BUTTONS = {"START": 0x20, "STOP": 0x40, "RESET": 0x80}
MODES = {0: "IDLE", 1: "RUN", 2: "TRIPPED", 3: "ESTOP"}
EVENTS = {
    0x01: "BOOT", 0x02: "START", 0x03: "STOP", 0x04: "RESET accepted",
    0x05: "RESET REFUSED (fault still present)",
    0x10: "TRIP overpressure (IRQ0)", 0x11: "TRIP overtemperature (IRQ1)",
    0x12: "TRIP high-high level (IRQ2)", 0x13: "TRIP sensor open circuit (IRQ3)",
    0x14: "TRIP ADC EOC timeout", 0x20: "E-STOP (NMI)", 0x21: "DIVIDE ERROR (type 0)",
    0x30: "WARNING temperature > 90 C", 0x31: "WARNING pressure > 5 bar",
    0x32: "WARNING level < 20 %", 0x33: "WARNING level > 85 %",
}


class System:
    def __init__(self, ctrl_bin=build.CTRL_BIN, plant=None, wd_bin=build.WD_BIN):
        self.time_ms = 0
        self.log = EventLog()
        self.log.clock = lambda: self.time_ms
        self.bus = Bus(self.log)
        self.plant = plant or Plant()
        self.comparators = TripComparators()
        self.relay = False                     # master power relay (8085 SOD)
        self.estop = False                     # E-stop line (1 = pressed)
        self._estop_prev = False
        self.buttons = 0                       # PC5-PC7 levels
        self._button_release = {}
        self.hung = False

        # 8255-A process I/O, ADC0809, DACs
        self.ppiA = PPI8255("8255-A")
        self.ppiB = PPI8255("8255-B")
        self.adc = ADC0809()
        self.dac_inlet = DACLatch("inlet")
        self.dac_outlet = DACLatch("outlet")
        self.ppiA.pins_a = lambda: self.adc.data          # OE tied high
        self.ppiA.pins_c = self._ppiA_port_c_pins
        self.ppiA.on_c = self._ppiA_port_c_out

        # 8259 PIC and 8254 PIT; OUT0 drives IR4
        self.pic = PIC8259(self.log)
        self.pit = PIT8254()
        self.pit.counters[0].on_out = lambda level: self.pic.set_irq(4, level)
        self.status = StatusBuffer(self._status_byte)

        self.bus.attach(0x20, self.pic, 2, "8259")
        self.bus.attach(0x40, self.pit, 4, "8254")
        self.bus.attach(0x80, self.ppiA, 4, "8255-A")
        self.bus.attach(0x90, self.dac_inlet, 1, "DAC-inlet")
        self.bus.attach(0x92, self.dac_outlet, 1, "DAC-outlet")
        self.bus.attach(0xA0, self.ppiB, 4, "8255-B")
        self.bus.attach(0xB0, self.status, 1, "status")

        with open(ctrl_bin, "rb") as f:
            self.cpu = Cpu8086Host(self.bus, f.read(), self.log)
        self.symbols = build.parse_map()
        self._log_seen = 0

        # 8085 safety watchdog: independent CPU with its own program
        self.wd = Cpu8085()
        with open(wd_bin, "rb") as f:
            self.wd.load(f.read())
        self.wd_symbols = read_symbols(wd_bin[:-4] + ".sym")
        self.wd.on_interrupt = self._wd_interrupt
        self.wd.on_sod = self._wd_sod
        self.last_heartbeat_ms = None          # last RST 7.5 acknowledged by the 8085
        self.relay_drop_ms = None

    # ---------------------------------------------------------------- wiring
    def _ppiA_port_c_pins(self):
        return (self.adc.eoc << 4) | (self.buttons & 0xE0) | 0x0F

    def _ppiA_port_c_out(self, value):
        self.adc.set_pins(value & 0x07, (value >> 3) & 1)

    def _status_byte(self):
        v = 0
        for bit, line in enumerate(self.comparators.lines):
            if line:
                v |= 1 << bit
        if self.relay:
            v |= 0x40
        if self.estop:
            v |= 0x80
        return v

    @property
    def port_b(self):
        return self.ppiA.output_value(1)

    def actuators(self):
        """Actuator states as driven by the latches AND powered by the relay."""
        pb = self.port_b
        on = self.relay
        return Actuators(
            pump=on and bool(pb & 0x01),
            heater=on and bool(pb & 0x02),
            cooling=on and bool(pb & 0x04),
            relief=on and bool(pb & 0x10),
            inlet=self.dac_inlet.value if on else 0,
            outlet=self.dac_outlet.value if on else 0,
            powered=on,
        )

    # -------------------------------------------------------------- stepping
    def step_ms(self):
        """One 1 ms slice (see module docstring for the order)."""
        self.adc.inputs = self.plant.transmitter_voltages()
        for _ in range(SUB_SLICES):
            self.cpu.run(SUB_INSTR)
            self.adc.advance(SUB_US)
        self.time_ms += 1

        self.plant.step(0.001, self.actuators())
        p = self.plant
        self.comparators.update(p.P, p.T, p.L, bool(p.faults.sensor_open))
        for irq, line in enumerate(self.comparators.lines):
            self.pic.set_irq(irq, line)
        self.pit.clock(0, PIT_CLK_PER_MS)
        self.step_watchdog()
        self.service_interrupts()
        self._update_buttons()
        self.drain_8086_log()

    def step_watchdog(self):
        """Present the wires to the 8085 and run it for 1 ms (3000 T-states)."""
        wd = self.wd
        wd.set_rst75(bool(self.port_b & 0x80))      # PB7 heartbeat -> RST 7.5
        wd.set_trap(self.estop)                     # E-stop -> TRAP
        wd.sid = 1 if self.estop else 0             # E-stop -> SID (read by RIM)
        wd.run(T_STATES_PER_MS)
        self.relay = bool(wd.sod)                   # SOD -> master power relay

    def _wd_interrupt(self, name, vector):
        if name == "RST7.5":
            self.last_heartbeat_ms = self.time_ms
        else:
            self.log.add("8085", f"{name} acknowledged -> vector {vector:04X}h")
            self.log.add("HOST", f"TRAP -> 8085 vector {vector:04X}h")

    def _wd_sod(self, level):
        if level:
            self.log.add("8085", "SOD = 1: master relay ENERGISED")
        else:
            self.relay_drop_ms = self.time_ms
            self.log.add("8085", "SOD = 0: master relay DROPPED, actuators de-energised")

    def wd_ram(self, name):
        return self.wd.mem[self.wd_symbols[name]]

    def service_interrupts(self):
        """Sample NMI (rising edge, ignores IF), then INTR (needs IF = 1)."""
        if self.estop and not self._estop_prev:
            self.cpu.nmi()
        self._estop_prev = self.estop
        self.cpu.intr(self.pic)

    def run_ms(self, ms):
        for _ in range(ms):
            self.step_ms()

    def run_until(self, predicate, limit_ms):
        """Step until predicate() is true; returns elapsed ms or None."""
        for i in range(limit_ms):
            if predicate():
                return i
            self.step_ms()
        return i + 1 if predicate() else None

    # --------------------------------------------------------------- operator
    def press(self, name, hold_ms=BUTTON_HOLD_MS):
        self.buttons |= BUTTONS[name]
        self._button_release[name] = self.time_ms + hold_ms
        self.log.add("HOST", f"button {name} pressed")

    def _update_buttons(self):
        for name, t in list(self._button_release.items()):
            if self.time_ms >= t:
                self.buttons &= ~BUTTONS[name]
                del self._button_release[name]

    def set_estop(self, pressed):
        if pressed != self.estop:
            self.log.add("HOST", "E-STOP pressed" if pressed else "E-STOP released")
        self.estop = pressed

    def inject_hang(self):
        """Overwrite MAIN_LOOP with EB FE (JMP $): the main loop stops dead."""
        self.cpu.write(0x1000, self.sym("MAIN_LOOP"), b"\xEB\xFE")
        self.hung = True
        self.log.add("HOST", f"FAULT: 8086 hang injected (JMP $ at 1000:{self.sym('MAIN_LOOP'):04X})")

    # ------------------------------------------------------------ inspection
    def sym(self, name):
        return self.symbols[name]

    def ram(self, name, n=1):
        data = self.cpu.read(0x1000, self.symbols[name], n)
        return data[0] if n == 1 else data

    def ram_word(self, name):
        return self.cpu.read_word(self.symbols[name])

    @property
    def mode(self):
        return MODES.get(self.ram("MODE"), "?")

    def display_digits(self):
        """Decode the raw 8255-B segment bits back to text (for GUI/tests)."""
        seg = [0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F]
        out = ""
        for i in range(3):
            pat = self.ppiB.output_value(i) & 0x7F
            out += " " if pat == 0 else (str(seg.index(pat)) if pat in seg else "?")
        return out

    def drain_8086_log(self):
        """Copy new entries of the 8086 INT 60h ring buffer into the merged log."""
        count = self.ram_word("LOG_COUNT")
        new = (count - self._log_seen) & 0xFFFF
        if not new:
            return
        n = self.symbols["LOG_ENTRIES"]
        head = self.ram("LOG_HEAD")
        base = self.symbols["LOG_BUF"]
        for i in range(min(new, n)):
            slot = (head - min(new, n) + i) % n
            code, mode, lo, hi = self.cpu.read(0x1000, base + slot * 4, 4)
            text = EVENTS.get(code, f"event {code:02X}h")
            self.log.add("8086", f"[tick {lo | hi << 8}] {text} (mode {MODES.get(mode, mode)})")
        self._log_seen = count
