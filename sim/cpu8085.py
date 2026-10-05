"""Intel 8085A emulator: full documented instruction set, flags and interrupts.

Registers   A, B, C, D, E, H, L, SP, PC; flags S Z AC P CY
            (PSW low byte = S Z 0 AC 0 P 1 CY, the 8080-compatible layout)
Interrupts  TRAP   0024h  non-maskable, edge AND level sensitive
            RST7.5 003Ch  rising-edge flip-flop, maskable (SIM M7.5)
            RST6.5 0034h  level, maskable
            RST5.5 002Ch  level, maskable
            INTR          level, RST n opcode supplied by the device
            Priority TRAP > 7.5 > 6.5 > 5.5 > INTR. Acknowledging any of them
            resets the IE flip-flop. EI takes effect after the NEXT
            instruction (so "EI / RET" returns before a pending interrupt).
SIM (A):    D7 SOD  D6 SDE  D5 x  D4 R7.5  D3 MSE  D2 M7.5  D1 M6.5  D0 M5.5
RIM (A):    D7 SID  D6 I7.5 D5 I6.5  D4 I5.5  D3 IE  D2 M7.5  D1 M6.5  D0 M5.5
Timing      every instruction is charged its standard 8085 T-states; run(n)
            executes until n T-states (3000 per ms at 3 MHz) have elapsed and
            carries any overshoot into the next call.

Speed-up (cycle exact): the tight delay idiom "Lx: DCR r / JNZ Lx" is
executed in bulk when no interrupt can be accepted before the slice ends.
Inputs only change between run() calls, so the result (registers, flags,
T-states, interrupt timing) is identical to stepping each instruction.
"""

S, Z, AC, P, CY = 0x80, 0x40, 0x10, 0x04, 0x01
B_, C_, D_, E_, H_, L_, M_, A_ = range(8)

PARITY = [0] * 256
SZP = [0] * 256
for _v in range(256):
    PARITY[_v] = P if bin(_v).count("1") % 2 == 0 else 0
    SZP[_v] = (_v & S) | (Z if _v == 0 else 0) | PARITY[_v]

UNDOCUMENTED = {0x08, 0x10, 0x18, 0x28, 0x38, 0xCB, 0xD9, 0xDD, 0xED, 0xFD}


class IllegalOpcode(Exception):
    pass


class Cpu8085:
    def __init__(self):
        self.mem = bytearray(0x10000)
        self.r = [0] * 8              # B C D E H L (index 6 = M, unused) A
        self.f = 0x02
        self.sp = 0
        self.pc = 0
        self.cycles = 0               # total T-states executed
        self.budget = 0
        self.halted = False
        self.io_in = lambda port: 0xFF
        self.io_out = lambda port, value: None
        self.on_interrupt = None      # callback(name, vector)
        self.on_sod = None            # callback(level)
        self.fast_loops = True        # bulk-execute DCR/JNZ delay loops
        self.reset()
        self._build()

    def reset(self):
        self.pc = 0
        self.halted = False
        self.ie = False
        self.ei_shadow = False
        self.m75 = self.m65 = self.m55 = True     # RESET masks all RST inputs
        self.rst75_ff = False
        self._rst75_line = False
        self.rst65 = False
        self.rst55 = False
        self.trap_line = False
        self.trap_ff = False
        self.ie_before_trap = False
        self._trap_rim = False
        self.intr = False
        self.intr_opcode = 0xFF       # RST 7 if a device supplies nothing else
        self.sid = 0
        self.sod = 0

    # -------------------------------------------------------------- pins
    def set_rst75(self, level):
        if level and not self._rst75_line:
            self.rst75_ff = True      # set by the rising edge, even while masked
        self._rst75_line = bool(level)

    def set_trap(self, level):
        if level and not self.trap_line:
            self.trap_ff = True
        self.trap_line = bool(level)
        if not level:
            self.trap_ff = False      # level-sensitive too: must still be high

    def load(self, image, address=0):
        self.mem[address:address + len(image)] = image

    # --------------------------------------------------------- registers
    @property
    def a(self):
        return self.r[A_]

    @property
    def hl(self):
        return (self.r[H_] << 8) | self.r[L_]

    def pair(self, i):
        """0 = BC, 1 = DE, 2 = HL, 3 = SP."""
        if i == 3:
            return self.sp
        return (self.r[2 * i] << 8) | self.r[2 * i + 1]

    def set_pair(self, i, v):
        v &= 0xFFFF
        if i == 3:
            self.sp = v
        else:
            self.r[2 * i] = v >> 8
            self.r[2 * i + 1] = v & 0xFF

    def flag(self, mask):
        return bool(self.f & mask)

    # ------------------------------------------------------------ memory
    def _fetch(self):
        v = self.mem[self.pc]
        self.pc = (self.pc + 1) & 0xFFFF
        return v

    def _fetch16(self):
        lo = self.mem[self.pc]
        hi = self.mem[(self.pc + 1) & 0xFFFF]
        self.pc = (self.pc + 2) & 0xFFFF
        return lo | (hi << 8)

    def _push(self, v):
        self.sp = (self.sp - 1) & 0xFFFF
        self.mem[self.sp] = (v >> 8) & 0xFF
        self.sp = (self.sp - 1) & 0xFFFF
        self.mem[self.sp] = v & 0xFF

    def _pop(self):
        lo = self.mem[self.sp]
        hi = self.mem[(self.sp + 1) & 0xFFFF]
        self.sp = (self.sp + 2) & 0xFFFF
        return lo | (hi << 8)

    def _get(self, i):
        return self.mem[self.hl] if i == M_ else self.r[i]

    def _set(self, i, v):
        if i == M_:
            self.mem[self.hl] = v & 0xFF
        else:
            self.r[i] = v & 0xFF

    # ------------------------------------------------------- ALU helpers
    def _alu(self, op, b):
        a = self.r[A_]
        cy = self.f & CY
        if op == 0 or op == 1:                         # ADD / ADC
            c = cy if op == 1 else 0
            res = a + b + c
            ac = AC if (a & 0xF) + (b & 0xF) + c > 0xF else 0
            self.f = SZP[res & 0xFF] | ac | (CY if res > 0xFF else 0) | 0x02
            self.r[A_] = res & 0xFF
        elif op == 2 or op == 3 or op == 7:            # SUB / SBB / CMP
            c = cy if op == 3 else 0
            res = a - b - c
            # 8085 subtracts by adding the two's complement: AC is the carry
            # out of bit 3 of  a + ~b + (1 - c)
            ac = AC if (a & 0xF) + ((~b) & 0xF) + (1 - c) > 0xF else 0
            self.f = SZP[res & 0xFF] | ac | (CY if res < 0 else 0) | 0x02
            if op != 7:
                self.r[A_] = res & 0xFF
        elif op == 4:                                  # ANA: CY = 0, AC = 1 on 8085
            res = a & b
            self.f = SZP[res] | AC | 0x02
            self.r[A_] = res
        elif op == 5:                                  # XRA
            res = a ^ b
            self.f = SZP[res] | 0x02
            self.r[A_] = res
        else:                                          # ORA
            res = a | b
            self.f = SZP[res] | 0x02
            self.r[A_] = res

    def _cond(self, cc):
        f = self.f
        return (
            not f & Z, bool(f & Z), not f & CY, bool(f & CY),
            not f & P, bool(f & P), not f & S, bool(f & S),
        )[cc]

    # ----------------------------------------------------- interrupts
    def _accept(self, name, vector, tstates=12):
        self._push(self.pc)
        self.pc = vector
        self.ie = False
        self.halted = False
        self.cycles += tstates
        self.budget -= tstates
        if self.on_interrupt:
            self.on_interrupt(name, vector)

    def _check_interrupts(self):
        if self.trap_ff and self.trap_line:
            self.trap_ff = False
            self.ie_before_trap = self.ie
            self._trap_rim = True
            self._accept("TRAP", 0x0024)
            return True
        if not self.ie or self.ei_shadow:
            return False
        if self.rst75_ff and not self.m75:
            self.rst75_ff = False
            self._accept("RST7.5", 0x003C)
            return True
        if self.rst65 and not self.m65:
            self._accept("RST6.5", 0x0034)
            return True
        if self.rst55 and not self.m55:
            self._accept("RST5.5", 0x002C)
            return True
        if self.intr and (self.intr_opcode & 0xC7) == 0xC7:
            self._accept("INTR", self.intr_opcode & 0x38, tstates=12)
            return True
        return False

    def interrupt_pending(self):
        """True if an interrupt would be accepted at the next boundary."""
        if self.trap_ff and self.trap_line:
            return True
        if not self.ie or self.ei_shadow:
            return False
        return ((self.rst75_ff and not self.m75) or (self.rst65 and not self.m65)
                or (self.rst55 and not self.m55) or self.intr)

    # ---------------------------------------------------------- running
    def run(self, tstates):
        """Execute until `tstates` more T-states have elapsed."""
        self.budget += tstates
        mem = self.mem
        table = self._table
        while self.budget > 0:
            if self._check_interrupts():
                continue
            if self.halted:
                self.cycles += self.budget
                self.budget = 0
                break
            pc = self.pc
            op = mem[pc]
            if self.fast_loops and (op & 0xC7) == 0x05 and op != 0x35 and not self.ei_shadow \
                    and mem[(pc + 1) & 0xFFFF] == 0xC2 \
                    and (mem[(pc + 2) & 0xFFFF] | (mem[(pc + 3) & 0xFFFF] << 8)) == pc:
                if self._fast_dcr_loop((op >> 3) & 7):
                    continue
            self.ei_shadow = False
            self.pc = (pc + 1) & 0xFFFF
            t = table[op](op)
            self.cycles += t
            self.budget -= t

    def step(self):
        """Execute exactly one instruction (or interrupt acknowledge)."""
        before = self.cycles
        if not self._check_interrupts() and not self.halted:
            op = self._fetch()
            self.ei_shadow = False
            self.cycles += self._table[op](op)
        return self.cycles - before

    def _fast_dcr_loop(self, reg):
        """Bulk-execute DCR r / JNZ back (14 T per iteration while r stays > 0)."""
        if self.interrupt_pending():
            return False
        n = self.r[reg] or 256
        k = min(n - 1, self.budget // 14)
        if k <= 0:
            return False
        v = (self.r[reg] - k) & 0xFF
        self.r[reg] = v
        self.f = SZP[v] | (0 if (v & 0x0F) == 0x0F else AC) | (self.f & CY) | 0x02
        self.cycles += 14 * k
        self.budget -= 14 * k
        return True

    # ------------------------------------------------- opcode table
    def _build(self):
        t = [self._illegal] * 256
        for op in range(256):
            hi, mid, lo = op >> 6, (op >> 3) & 7, op & 7
            if op in UNDOCUMENTED:
                continue
            if hi == 1:
                t[op] = self._hlt if op == 0x76 else self._mov
            elif hi == 2:
                t[op] = self._alu_r
            elif hi == 0:
                if lo == 4:
                    t[op] = self._inr
                elif lo == 5:
                    t[op] = self._dcr
                elif lo == 6:
                    t[op] = self._mvi
                elif lo == 1:
                    t[op] = self._dad if mid & 1 else self._lxi
                elif lo == 3:
                    t[op] = self._dcx if mid & 1 else self._inx
            else:
                if lo == 0:
                    t[op] = self._rcc
                elif lo == 2:
                    t[op] = self._jcc
                elif lo == 4:
                    t[op] = self._ccc
                elif lo == 6:
                    t[op] = self._alu_i
                elif lo == 7:
                    t[op] = self._rst
                elif lo == 1 and not mid & 1:
                    t[op] = self._pop_op
                elif lo == 5 and not mid & 1:
                    t[op] = self._push_op
        singles = {
            0x00: self._nop, 0x02: self._stax, 0x12: self._stax, 0x0A: self._ldax,
            0x1A: self._ldax, 0x07: self._rlc, 0x0F: self._rrc, 0x17: self._ral,
            0x1F: self._rar, 0x20: self._rim, 0x30: self._sim, 0x22: self._shld,
            0x2A: self._lhld, 0x32: self._sta, 0x3A: self._lda, 0x27: self._daa,
            0x2F: self._cma, 0x37: self._stc, 0x3F: self._cmc, 0xC3: self._jmp,
            0xC9: self._ret, 0xCD: self._call, 0xD3: self._out, 0xDB: self._in,
            0xE3: self._xthl, 0xE9: self._pchl, 0xEB: self._xchg, 0xF3: self._di,
            0xF9: self._sphl, 0xFB: self._ei,
        }
        for op, fn in singles.items():
            t[op] = fn
        self._table = t

    # ------------------------------------------------ instruction bodies
    def _illegal(self, op):
        raise IllegalOpcode(f"8085 illegal/undocumented opcode {op:02X}h at {self.pc - 1:04X}h")

    def _nop(self, op):
        return 4

    def _hlt(self, op):
        self.halted = True
        return 5

    def _mov(self, op):
        d, s = (op >> 3) & 7, op & 7
        self._set(d, self._get(s))
        return 7 if (d == M_ or s == M_) else 4

    def _mvi(self, op):
        d = (op >> 3) & 7
        self._set(d, self._fetch())
        return 10 if d == M_ else 7

    def _lxi(self, op):
        self.set_pair(op >> 4, self._fetch16())
        return 10

    def _inx(self, op):
        rp = op >> 4
        self.set_pair(rp, self.pair(rp) + 1)
        return 6

    def _dcx(self, op):
        rp = op >> 4
        self.set_pair(rp, self.pair(rp) - 1)
        return 6

    def _dad(self, op):
        res = self.hl + self.pair(op >> 4)
        self.f = (self.f & ~CY & 0xFF) | (CY if res > 0xFFFF else 0)
        self.set_pair(2, res)
        return 10

    def _inr(self, op):
        d = (op >> 3) & 7
        v = (self._get(d) + 1) & 0xFF
        self._set(d, v)
        self.f = SZP[v] | (AC if (v & 0x0F) == 0 else 0) | (self.f & CY) | 0x02
        return 10 if d == M_ else 4

    def _dcr(self, op):
        d = (op >> 3) & 7
        v = (self._get(d) - 1) & 0xFF
        self._set(d, v)
        self.f = SZP[v] | (0 if (v & 0x0F) == 0x0F else AC) | (self.f & CY) | 0x02
        return 10 if d == M_ else 4

    def _alu_r(self, op):
        s = op & 7
        self._alu((op >> 3) & 7, self._get(s))
        return 7 if s == M_ else 4

    def _alu_i(self, op):
        self._alu((op >> 3) & 7, self._fetch())
        return 7

    def _stax(self, op):
        self.mem[self.pair(op >> 4)] = self.r[A_]
        return 7

    def _ldax(self, op):
        self.r[A_] = self.mem[self.pair(op >> 4)]
        return 7

    def _sta(self, op):
        self.mem[self._fetch16()] = self.r[A_]
        return 13

    def _lda(self, op):
        self.r[A_] = self.mem[self._fetch16()]
        return 13

    def _shld(self, op):
        addr = self._fetch16()
        self.mem[addr] = self.r[L_]
        self.mem[(addr + 1) & 0xFFFF] = self.r[H_]
        return 16

    def _lhld(self, op):
        addr = self._fetch16()
        self.r[L_] = self.mem[addr]
        self.r[H_] = self.mem[(addr + 1) & 0xFFFF]
        return 16

    def _xchg(self, op):
        r = self.r
        r[D_], r[H_] = r[H_], r[D_]
        r[E_], r[L_] = r[L_], r[E_]
        return 4

    def _xthl(self, op):
        lo, hi = self.mem[self.sp], self.mem[(self.sp + 1) & 0xFFFF]
        self.mem[self.sp], self.mem[(self.sp + 1) & 0xFFFF] = self.r[L_], self.r[H_]
        self.r[L_], self.r[H_] = lo, hi
        return 16

    def _sphl(self, op):
        self.sp = self.hl
        return 6

    def _pchl(self, op):
        self.pc = self.hl
        return 6

    def _rlc(self, op):
        a = self.r[A_]
        c = a >> 7
        self.r[A_] = ((a << 1) | c) & 0xFF
        self.f = (self.f & ~CY & 0xFF) | c
        return 4

    def _rrc(self, op):
        a = self.r[A_]
        c = a & 1
        self.r[A_] = (a >> 1) | (c << 7)
        self.f = (self.f & ~CY & 0xFF) | c
        return 4

    def _ral(self, op):
        a = self.r[A_]
        self.r[A_] = ((a << 1) | (self.f & CY)) & 0xFF
        self.f = (self.f & ~CY & 0xFF) | (a >> 7)
        return 4

    def _rar(self, op):
        a = self.r[A_]
        self.r[A_] = (a >> 1) | ((self.f & CY) << 7)
        self.f = (self.f & ~CY & 0xFF) | (a & 1)
        return 4

    def _daa(self, op):
        a = self.r[A_]
        corr = 0
        cy = self.f & CY
        if (a & 0x0F) > 9 or self.f & AC:
            corr |= 0x06
        if a > 0x99 or cy:
            corr |= 0x60
            cy = CY
        ac = AC if (a & 0x0F) + (corr & 0x0F) > 0x0F else 0
        a = (a + corr) & 0xFF
        self.r[A_] = a
        self.f = SZP[a] | ac | cy | 0x02
        return 4

    def _cma(self, op):
        self.r[A_] ^= 0xFF
        return 4

    def _stc(self, op):
        self.f |= CY
        return 4

    def _cmc(self, op):
        self.f ^= CY
        return 4

    def _jmp(self, op):
        self.pc = self._fetch16()
        return 10

    def _jcc(self, op):
        addr = self._fetch16()
        if self._cond((op >> 3) & 7):
            self.pc = addr
            return 10
        return 7

    def _call(self, op):
        addr = self._fetch16()
        self._push(self.pc)
        self.pc = addr
        return 18

    def _ccc(self, op):
        addr = self._fetch16()
        if self._cond((op >> 3) & 7):
            self._push(self.pc)
            self.pc = addr
            return 18
        return 9

    def _ret(self, op):
        self.pc = self._pop()
        return 10

    def _rcc(self, op):
        if self._cond((op >> 3) & 7):
            self.pc = self._pop()
            return 12
        return 6

    def _rst(self, op):
        self._push(self.pc)
        self.pc = op & 0x38
        return 12

    def _push_op(self, op):
        rp = (op >> 4) & 3
        if rp == 3:
            self._push((self.r[A_] << 8) | ((self.f & 0xD5) | 0x02))
        else:
            self._push(self.pair(rp))
        return 12

    def _pop_op(self, op):
        rp = (op >> 4) & 3
        v = self._pop()
        if rp == 3:
            self.r[A_] = v >> 8
            self.f = (v & 0xD5) | 0x02
        else:
            self.set_pair(rp, v)
        return 10

    def _in(self, op):
        self.r[A_] = self.io_in(self._fetch()) & 0xFF
        return 10

    def _out(self, op):
        self.io_out(self._fetch(), self.r[A_])
        return 10

    def _ei(self, op):
        self.ie = True
        self.ei_shadow = True        # enabled after the following instruction
        return 4

    def _di(self, op):
        self.ie = False
        return 4

    def _rim(self, op):
        ie = self.ie_before_trap if self._trap_rim else self.ie
        self._trap_rim = False
        self.r[A_] = ((self.sid & 1) << 7 | int(self.rst75_ff) << 6 | int(self.rst65) << 5
                      | int(self.rst55) << 4 | int(ie) << 3 | int(self.m75) << 2
                      | int(self.m65) << 1 | int(self.m55))
        return 4

    def _sim(self, op):
        a = self.r[A_]
        if a & 0x08:                  # MSE: mask set enable
            self.m75 = bool(a & 0x04)
            self.m65 = bool(a & 0x02)
            self.m55 = bool(a & 0x01)
        if a & 0x10:                  # R7.5: reset the RST 7.5 flip-flop
            self.rst75_ff = False
        if a & 0x40:                  # SDE: serial data enable -> latch SOD
            sod = (a >> 7) & 1
            if sod != self.sod:
                self.sod = sod
                if self.on_sod:
                    self.on_sod(sod)
        return 4
