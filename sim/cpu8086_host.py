"""8086 execution host built on Unicorn (UC_ARCH_X86, UC_MODE_16 = real mode).

Memory map (1 MB physical):
    00000h-003FFh  interrupt vector table (filled in by the 8086 program)
    10000h         code + data, CS = DS = ES = 1000h, program assembled at org 0
    9000h:FFFEh    stack (SS = 9000h, SP = FFFEh)

IN / OUT instructions are trapped with UC_HOOK_INSN and routed to sim.bus.Bus.

Timing: a 5 MHz 8086 is assumed and 5,000 instructions are treated as 1 ms.
(A real 8086 averages well over one clock per instruction, so this is an
approximation; all control timing in the program comes from the 8254, so the
approximation only affects how fast busy-wait loops run.)

Interrupts
----------
On real hardware the CPU samples NMI and INTR at the end of each instruction.
Here they are sampled at slice boundaries by sim.system.System, which calls
`nmi()` or `intr()`. Both perform the 8086 interrupt sequence:

    push FLAGS; push CS; push IP; IF = 0; TF = 0;
    IP = word [0000:type*4]; CS = word [0000:type*4 + 2]

For INTR the vector TYPE comes from the 8259 through the INTA bus cycles:

    +---------------------- two-cycle INTA bus sequence ----------------------+
    | INTA #1: the 8086 pulses INTA (LOCK asserted). The 8259 freezes its     |
    |          priority logic, sets the ISR bit of the highest pending        |
    |          request and clears the matching IRR bit. Data bus floats.      |
    | INTA #2: the 8086 pulses INTA again; the 8259 drives the 8-bit type     |
    |          number (ICW2 T7-T3 + IR level) onto D0-D7, which the CPU reads |
    |          and multiplies by 4 to index the IVT.                          |
    +-------------------------------------------------------------------------+
    `intr()` reproduces this by calling pic.inta() (which does both steps of
    the 8259 side and returns the type), then running the sequence above.

Software interrupts (INT n) and the divide-error exception (type 0) are
raised inside Unicorn, which reports them through UC_HOOK_INTR without
touching the IVT; the hook performs the same sequence so INT 60h and type 0
vector through the IVT exactly as on an 8086.
"""

import ctypes

from unicorn import (Uc, UcError, UC_ARCH_X86, UC_MODE_16, UC_HOOK_INSN,
                     UC_HOOK_INTR, UC_PROT_ALL)
from unicorn.x86_const import (
    UC_X86_INS_IN, UC_X86_INS_OUT,
    UC_X86_REG_AX, UC_X86_REG_BX, UC_X86_REG_CX, UC_X86_REG_DX,
    UC_X86_REG_SI, UC_X86_REG_DI, UC_X86_REG_BP, UC_X86_REG_SP,
    UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SS,
    UC_X86_REG_IP, UC_X86_REG_EFLAGS,
)

CODE_SEG = 0x1000
STACK_SEG = 0x9000
STACK_TOP = 0xFFFE
MEM_SIZE = 0x110000          # 1 MB + HMA so segment:offset wrap never faults
INSTR_PER_MS = 5000          # 5 MHz, ~1 instruction per clock (see docstring)

FLAG_TF = 0x0100
FLAG_IF = 0x0200

REGS = {
    "AX": UC_X86_REG_AX, "BX": UC_X86_REG_BX, "CX": UC_X86_REG_CX, "DX": UC_X86_REG_DX,
    "SI": UC_X86_REG_SI, "DI": UC_X86_REG_DI, "BP": UC_X86_REG_BP, "SP": UC_X86_REG_SP,
    "CS": UC_X86_REG_CS, "DS": UC_X86_REG_DS, "ES": UC_X86_REG_ES, "SS": UC_X86_REG_SS,
    "IP": UC_X86_REG_IP, "FLAGS": UC_X86_REG_EFLAGS,
}


class Cpu8086Host:
    def __init__(self, bus, image, log=None):
        self.bus = bus
        self.log = log
        self.instructions = 0                  # total instructions executed
        self.last_vector = None                # last hardware interrupt type serviced
        self.uc = uc = Uc(UC_ARCH_X86, UC_MODE_16)
        uc.mem_map(0, MEM_SIZE, UC_PROT_ALL)
        uc.mem_write(CODE_SEG * 16, bytes(image))
        uc.reg_write(UC_X86_REG_CS, CODE_SEG)
        uc.reg_write(UC_X86_REG_DS, CODE_SEG)
        uc.reg_write(UC_X86_REG_ES, CODE_SEG)
        uc.reg_write(UC_X86_REG_SS, STACK_SEG)
        uc.reg_write(UC_X86_REG_SP, STACK_TOP)
        uc.reg_write(UC_X86_REG_IP, 0)
        uc.reg_write(UC_X86_REG_EFLAGS, 0x0002)
        uc.hook_add(UC_HOOK_INSN, self._hook_in, None, 1, 0, UC_X86_INS_IN)
        uc.hook_add(UC_HOOK_INSN, self._hook_out, None, 1, 0, UC_X86_INS_OUT)
        uc.hook_add(UC_HOOK_INTR, self._hook_intr)
        # Fast register reads straight through the C API: run() needs CS:IP
        # before every sub-slice and the binding's reg_read is comparatively slow.
        try:
            from unicorn.unicorn_py3.unicorn import uclib
            self._uc_reg_read = uclib.uc_reg_read
            self._uch = uc._uch
            self._regbuf = ctypes.c_uint64(0)
            self._regbuf_ref = ctypes.byref(self._regbuf)
        except (ImportError, AttributeError):
            self._uc_reg_read = None

    def _rd(self, reg):
        if self._uc_reg_read is None:
            return self.uc.reg_read(reg)
        self._regbuf.value = 0
        self._uc_reg_read(self._uch, reg, self._regbuf_ref)
        return self._regbuf.value

    # ------------------------------------------------------------------ I/O
    def _hook_in(self, uc, port, size, user_data):
        lo = self.bus.io_read(port)
        if size == 1:
            return lo
        hi = self.bus.io_read(port + 1)        # word IN: high byte is an odd port
        return lo | (hi << 8)

    def _hook_out(self, uc, port, size, value, user_data):
        self.bus.io_write(port, value & 0xFF)
        if size != 1:
            self.bus.io_write(port + 1, (value >> 8) & 0xFF)

    # ---------------------------------------------------- software interrupts
    def _hook_intr(self, uc, intno, user_data):
        ip = uc.reg_read(UC_X86_REG_IP)
        if intno == 0:
            # Divide error. The 8086 pushes the address of the instruction
            # AFTER the DIV/IDIV/AAM (80286+ push the faulting address).
            cs = uc.reg_read(UC_X86_REG_CS)
            ip = (ip + self._insn_length(cs, ip)) & 0xFFFF
            if self.log:
                self.log.add("HOST", "8086 divide error -> type 0")
        self._interrupt_sequence(intno, ip)

    def _insn_length(self, cs, ip):
        """Length of a DIV/IDIV (F6/F7 /6 /7) or AAM (D4 ib), with prefixes."""
        code = self.uc.mem_read(cs * 16 + ip, 8)
        n = 0
        while code[n] in (0x26, 0x2E, 0x36, 0x3E, 0xF0, 0xF2, 0xF3):
            n += 1
        op = code[n]
        if op == 0xD4:
            return n + 2
        modrm = code[n + 1]
        mod, rm = modrm >> 6, modrm & 7
        length = n + 2
        if mod == 0 and rm == 6:
            length += 2
        elif mod == 1:
            length += 1
        elif mod == 2:
            length += 2
        return length

    # ------------------------------------------------------ interrupt sequence
    def _push(self, value):
        uc = self.uc
        ss = uc.reg_read(UC_X86_REG_SS)
        sp = (uc.reg_read(UC_X86_REG_SP) - 2) & 0xFFFF
        uc.reg_write(UC_X86_REG_SP, sp)
        uc.mem_write(ss * 16 + sp, (value & 0xFFFF).to_bytes(2, "little"))

    def _interrupt_sequence(self, vtype, return_ip=None):
        """push FLAGS, CS, IP; clear IF/TF; CS:IP <- IVT[type]."""
        uc = self.uc
        flags = uc.reg_read(UC_X86_REG_EFLAGS) & 0xFFFF
        cs = uc.reg_read(UC_X86_REG_CS)
        ip = uc.reg_read(UC_X86_REG_IP) if return_ip is None else return_ip
        self._push(flags)
        self._push(cs)
        self._push(ip)
        uc.reg_write(UC_X86_REG_EFLAGS, flags & ~(FLAG_IF | FLAG_TF))
        vec = uc.mem_read(vtype * 4, 4)
        new_ip = vec[0] | (vec[1] << 8)
        new_cs = vec[2] | (vec[3] << 8)
        uc.reg_write(UC_X86_REG_CS, new_cs)
        uc.reg_write(UC_X86_REG_IP, new_ip)

    @property
    def interrupts_enabled(self):
        return bool(self._rd(UC_X86_REG_EFLAGS) & FLAG_IF)

    def nmi(self):
        """Type-2 non-maskable interrupt: taken regardless of IF."""
        self._interrupt_sequence(2)
        self.last_vector = 2
        if self.log:
            self.log.add("HOST", "NMI -> type 02h (IVT 0008h)")

    def intr(self, pic):
        """Service INTR if the 8259 asserts INT and IF = 1. Returns the type or None."""
        if not pic.int_line or not self.interrupts_enabled:
            return None
        vtype = pic.inta()                     # both INTA cycles, see docstring
        self._interrupt_sequence(vtype)
        self.last_vector = vtype
        if self.log:
            self.log.add("HOST", f"INTA -> type {vtype:02X}h (IVT {vtype * 4:04X}h)")
        return vtype

    # ---------------------------------------------------------------- running
    def run(self, count=INSTR_PER_MS):
        """Execute `count` instructions starting at CS:IP."""
        begin = (self._rd(UC_X86_REG_CS) << 4) + (self._rd(UC_X86_REG_IP) & 0xFFFF)
        self.uc.emu_start(begin, MEM_SIZE + 1, 0, count)   # Unicorn wants a linear address
        self.instructions += count

    # ------------------------------------------------------------- inspection
    def regs(self):
        return {name: self.uc.reg_read(rid) & 0xFFFF for name, rid in REGS.items()}

    def reg(self, name):
        return self.uc.reg_read(REGS[name]) & 0xFFFF

    def read(self, seg, off, n):
        return bytes(self.uc.mem_read(seg * 16 + off, n))

    def read_byte(self, off, seg=CODE_SEG):
        return self.uc.mem_read(seg * 16 + off, 1)[0]

    def read_word(self, off, seg=CODE_SEG):
        b = self.uc.mem_read(seg * 16 + off, 2)
        return b[0] | (b[1] << 8)

    def write(self, seg, off, data):
        addr = seg * 16 + off
        self.uc.mem_write(addr, bytes(data))
        try:                                   # drop any translated code there
            self.uc.ctl_remove_cache(addr, addr + len(data))
        except (AttributeError, UcError):
            pass
