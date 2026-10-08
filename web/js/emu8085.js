// Intel 8085 emulator for the browser: all 246 documented opcodes, flags
// S Z AC P CY, standard T-states. A port of sim/cpu8085.py; the tests check
// that both give identical results for the alarm program.

const S = 0x80, Z = 0x40, AC = 0x10, P = 0x04, CY = 0x01;
const SZP = new Uint8Array(256);
for (let v = 0; v < 256; v++) {
  let ones = 0;
  for (let b = v; b; b >>= 1) ones += b & 1;
  SZP[v] = (v & S) | (v === 0 ? Z : 0) | (ones % 2 === 0 ? P : 0);
}
const UNDOCUMENTED = new Set([0x08, 0x10, 0x18, 0x28, 0x38, 0xCB, 0xD9, 0xDD, 0xED, 0xFD]);
const B = 0, C = 1, D = 2, E = 3, H = 4, L = 5, M = 6, A = 7;

export class Cpu8085 {
  constructor() {
    this.mem = new Uint8Array(0x10000);
    this.r = new Uint8Array(8);      // B C D E H L (M unused) A
    this.f = 0x02;
    this.sp = 0;
    this.pc = 0;
    this.cycles = 0;
    this.halted = false;
    this.ie = false;
    this.sod = 0;
    this.sid = 0;
    this.m75 = this.m65 = this.m55 = true;
    this.rst75ff = false;
  }

  load(bytes, addr = 0) { this.mem.set(bytes, addr); }

  get hl() { return (this.r[H] << 8) | this.r[L]; }
  pair(i) { return i === 3 ? this.sp : (this.r[2 * i] << 8) | this.r[2 * i + 1]; }
  setPair(i, v) {
    v &= 0xFFFF;
    if (i === 3) this.sp = v;
    else { this.r[2 * i] = v >> 8; this.r[2 * i + 1] = v & 0xFF; }
  }

  fetch() { const v = this.mem[this.pc]; this.pc = (this.pc + 1) & 0xFFFF; return v; }
  fetch16() { const lo = this.fetch(); return lo | (this.fetch() << 8); }
  push(v) {
    this.sp = (this.sp - 1) & 0xFFFF; this.mem[this.sp] = (v >> 8) & 0xFF;
    this.sp = (this.sp - 1) & 0xFFFF; this.mem[this.sp] = v & 0xFF;
  }
  pop() {
    const lo = this.mem[this.sp], hi = this.mem[(this.sp + 1) & 0xFFFF];
    this.sp = (this.sp + 2) & 0xFFFF;
    return lo | (hi << 8);
  }
  get(i) { return i === M ? this.mem[this.hl] : this.r[i]; }
  set(i, v) { if (i === M) this.mem[this.hl] = v & 0xFF; else this.r[i] = v & 0xFF; }

  alu(op, b) {
    const a = this.r[A], cy = this.f & CY;
    if (op <= 1) {                                         // ADD, ADC
      const c = op === 1 ? cy : 0, res = a + b + c;
      const ac = (a & 0xF) + (b & 0xF) + c > 0xF ? AC : 0;
      this.f = SZP[res & 0xFF] | ac | (res > 0xFF ? CY : 0) | 0x02;
      this.r[A] = res;
    } else if (op === 2 || op === 3 || op === 7) {         // SUB, SBB, CMP
      const c = op === 3 ? cy : 0, res = a - b - c;
      const ac = (a & 0xF) + ((~b) & 0xF) + (1 - c) > 0xF ? AC : 0;
      this.f = SZP[res & 0xFF] | ac | (res < 0 ? CY : 0) | 0x02;
      if (op !== 7) this.r[A] = res;
    } else if (op === 4) { const res = a & b; this.f = SZP[res] | AC | 0x02; this.r[A] = res; }
    else if (op === 5) { const res = a ^ b; this.f = SZP[res] | 0x02; this.r[A] = res; }
    else { const res = a | b; this.f = SZP[res] | 0x02; this.r[A] = res; }
  }

  cond(cc) {
    const f = this.f;
    switch (cc) {
      case 0: return !(f & Z); case 1: return !!(f & Z);
      case 2: return !(f & CY); case 3: return !!(f & CY);
      case 4: return !(f & P); case 5: return !!(f & P);
      case 6: return !(f & S); default: return !!(f & S);
    }
  }

  /** Execute one instruction; returns its T-states. */
  step() {
    if (this.halted) return 4;
    const op = this.fetch();
    let t = this.exec(op);
    this.cycles += t;
    return t;
  }

  exec(op) {
    const hi = op >> 6, mid = (op >> 3) & 7, lo = op & 7, r = this.r;
    if (UNDOCUMENTED.has(op)) throw new Error(`8085 undocumented opcode ${op.toString(16)}h`);
    if (hi === 1) {
      if (op === 0x76) { this.halted = true; return 5; }              // HLT
      this.set(mid, this.get(lo)); return mid === M || lo === M ? 7 : 4; // MOV
    }
    if (hi === 2) { this.alu(mid, this.get(lo)); return lo === M ? 7 : 4; }
    if (hi === 0) {
      switch (lo) {
        case 4: { const v = (this.get(mid) + 1) & 0xFF; this.set(mid, v);
          this.f = SZP[v] | ((v & 0xF) === 0 ? AC : 0) | (this.f & CY) | 0x02; return mid === M ? 10 : 4; }
        case 5: { const v = (this.get(mid) - 1) & 0xFF; this.set(mid, v);
          this.f = SZP[v] | ((v & 0xF) === 0xF ? 0 : AC) | (this.f & CY) | 0x02; return mid === M ? 10 : 4; }
        case 6: this.set(mid, this.fetch()); return mid === M ? 10 : 7;
        case 1:
          if (mid & 1) { const res = this.hl + this.pair(mid >> 1);            // DAD
            this.f = (this.f & ~CY) | (res > 0xFFFF ? CY : 0); this.setPair(2, res); return 10; }
          this.setPair(mid >> 1, this.fetch16()); return 10;                   // LXI
        case 3: { const rp = mid >> 1; this.setPair(rp, this.pair(rp) + (mid & 1 ? -1 : 1)); return 6; }
      }
      switch (op) {
        case 0x00: return 4;
        case 0x02: case 0x12: this.mem[this.pair(op >> 4)] = r[A]; return 7;
        case 0x0A: case 0x1A: r[A] = this.mem[this.pair(op >> 4)]; return 7;
        case 0x22: { const a = this.fetch16(); this.mem[a] = r[L]; this.mem[(a + 1) & 0xFFFF] = r[H]; return 16; }
        case 0x2A: { const a = this.fetch16(); r[L] = this.mem[a]; r[H] = this.mem[(a + 1) & 0xFFFF]; return 16; }
        case 0x32: this.mem[this.fetch16()] = r[A]; return 13;
        case 0x3A: r[A] = this.mem[this.fetch16()]; return 13;
        case 0x07: { const c = r[A] >> 7; r[A] = (r[A] << 1) | c; this.f = (this.f & ~CY) | c; return 4; }
        case 0x0F: { const c = r[A] & 1; r[A] = (r[A] >> 1) | (c << 7); this.f = (this.f & ~CY) | c; return 4; }
        case 0x17: { const a = r[A]; r[A] = (a << 1) | (this.f & CY); this.f = (this.f & ~CY) | (a >> 7); return 4; }
        case 0x1F: { const a = r[A]; r[A] = (a >> 1) | ((this.f & CY) << 7); this.f = (this.f & ~CY) | (a & 1); return 4; }
        case 0x27: {                                                           // DAA
          const a = r[A]; let corr = 0, cy = this.f & CY;
          if ((a & 0xF) > 9 || this.f & AC) corr |= 0x06;
          if (a > 0x99 || cy) { corr |= 0x60; cy = CY; }
          const ac = (a & 0xF) + (corr & 0xF) > 0xF ? AC : 0;
          r[A] = a + corr; this.f = SZP[r[A]] | ac | cy | 0x02; return 4;
        }
        case 0x2F: r[A] = ~r[A]; return 4;
        case 0x37: this.f |= CY; return 4;
        case 0x3F: this.f ^= CY; return 4;
        case 0x20:                                                             // RIM
          r[A] = (this.sid << 7) | (this.rst75ff ? 0x40 : 0) | (this.ie ? 8 : 0) |
                 (this.m75 ? 4 : 0) | (this.m65 ? 2 : 0) | (this.m55 ? 1 : 0); return 4;
        case 0x30: {                                                           // SIM
          const a = r[A];
          if (a & 0x08) { this.m75 = !!(a & 4); this.m65 = !!(a & 2); this.m55 = !!(a & 1); }
          if (a & 0x10) this.rst75ff = false;
          if (a & 0x40) this.sod = a >> 7;
          return 4;
        }
      }
    }
    // hi === 3
    switch (lo) {
      case 0: if (this.cond(mid)) { this.pc = this.pop(); return 12; } return 6;          // Rcc
      case 2: { const a = this.fetch16(); if (this.cond(mid)) { this.pc = a; return 10; } return 7; }
      case 4: { const a = this.fetch16(); if (this.cond(mid)) { this.push(this.pc); this.pc = a; return 18; } return 9; }
      case 6: this.alu(mid, this.fetch()); return 7;
      case 7: this.push(this.pc); this.pc = op & 0x38; return 12;                         // RST
      case 1: if (!(mid & 1)) { const rp = mid >> 1, v = this.pop();                     // POP
                if (rp === 3) { r[A] = v >> 8; this.f = (v & 0xD5) | 2; } else this.setPair(rp, v); return 10; }
              break;
      case 5: if (!(mid & 1)) { const rp = mid >> 1;                                       // PUSH
                this.push(rp === 3 ? (r[A] << 8) | (this.f & 0xD5) | 2 : this.pair(rp)); return 12; }
              break;
    }
    switch (op) {
      case 0xC3: this.pc = this.fetch16(); return 10;
      case 0xC9: this.pc = this.pop(); return 10;
      case 0xCD: { const a = this.fetch16(); this.push(this.pc); this.pc = a; return 18; }
      case 0xD3: this.fetch(); return 10;                    // OUT (no devices on this 8085)
      case 0xDB: this.fetch(); r[A] = 0xFF; return 10;       // IN: floating bus
      case 0xE3: { const l = this.mem[this.sp], h = this.mem[(this.sp + 1) & 0xFFFF];
        this.mem[this.sp] = r[L]; this.mem[(this.sp + 1) & 0xFFFF] = r[H]; r[L] = l; r[H] = h; return 16; }
      case 0xE9: this.pc = this.hl; return 6;
      case 0xEB: { let t = r[D]; r[D] = r[H]; r[H] = t; t = r[E]; r[E] = r[L]; r[L] = t; return 4; }
      case 0xF3: this.ie = false; return 4;
      case 0xF9: this.sp = this.hl; return 6;
      case 0xFB: this.ie = true; return 4;
    }
    throw new Error(`8085 opcode ${op.toString(16)}h not handled`);
  }

  runUntilHalt(limit = 100000) {
    this.halted = false;
    const start = this.cycles;
    let n = 0;
    while (!this.halted) {
      if (++n > limit) throw new Error("8085 program did not reach HLT");
      this.step();
    }
    return this.cycles - start;
  }
}
