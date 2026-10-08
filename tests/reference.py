"""Reference runners used by the tests.

* Vitals8086 runs build/vitals.bin on Unicorn (a real x86 CPU emulator).
* Alarm8085 runs build/alarm.bin on sim/cpu8085.py.
Both follow the same protocol as the browser (web/js/machine.js): write the
inputs, start at address 0, run until HLT, read the outputs.
"""

from unicorn import Uc, UC_ARCH_X86, UC_MODE_16
from unicorn.x86_const import (UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_ES,
                               UC_X86_REG_IP, UC_X86_REG_SS, UC_X86_REG_SP)

from sim.cpu8085 import Cpu8085
from tools import build
from tools.asm8085 import read_symbols

SEG = 0x1000
BASE = SEG * 16
ORGANS = ("HEART", "LUNG", "KIDNEY", "LIVER", "BRAIN")
OUTPUTS = ("HR", "SYS", "DIA", "MAP", "SPO2", "RR", "RHYTHM")


class Vitals8086:
    def __init__(self):
        self.sym = build.parse_map()
        with open(build.VITALS_BIN, "rb") as f:
            image = f.read()
        self.uc = Uc(UC_ARCH_X86, UC_MODE_16)
        self.uc.mem_map(0, 0x110000)
        self.uc.mem_write(BASE, image)

    def run(self, heart=0, lung=0, kidney=0, liver=0, brain=0, vent=0):
        uc, s = self.uc, self.sym
        for name, level in zip(ORGANS, (heart, lung, kidney, liver, brain)):
            uc.mem_write(BASE + s["IN_" + name], bytes([level]))
        uc.mem_write(BASE + s["IN_VENT"], bytes([vent]))
        for reg in (UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SS):
            uc.reg_write(reg, SEG)
        uc.reg_write(UC_X86_REG_SP, 0xFFFE)
        uc.reg_write(UC_X86_REG_IP, 0)
        uc.emu_start(BASE, BASE + s["DONE"], 0, 100000)   # stop at the HLT
        assert uc.reg_read(UC_X86_REG_IP) == s["DONE"], "program did not reach HLT"
        return self.outputs()

    def outputs(self):
        return {n: self.uc.mem_read(BASE + self.sym["OUT_" + n], 1)[0] for n in OUTPUTS}

    def data_block(self):
        """Inputs, outputs and state 0F00h-0F4Fh (compared with the JS emulator)."""
        return bytes(self.uc.mem_read(BASE + 0x0F00, 0x50))

    def settle(self, seconds=40, **inputs):
        out = None
        for _ in range(seconds):
            out = self.run(**inputs)
        return out


class Alarm8085:
    def __init__(self):
        self.sym = read_symbols(build.ALARM_BIN[:-4] + ".sym")
        with open(build.ALARM_BIN, "rb") as f:
            self.image = f.read()
        self.cpu = Cpu8085()
        self.cpu.load(self.image)

    def run(self, vitals):
        c, s = self.cpu, self.sym
        for name in OUTPUTS:
            c.mem[s[name]] = vitals[name]
        c.pc = 0
        c.halted = False
        steps = 0
        while not c.halted:
            c.step()
            steps += 1
            assert steps < 10000, "8085 program did not reach HLT"
        return {"LEVEL": c.mem[s["ALEVEL"]], "BITS": c.mem[s["ABITS"]],
                "COUNT": c.mem[s["ACOUNT"]]}
