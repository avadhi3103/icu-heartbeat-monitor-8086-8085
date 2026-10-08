// Intel 8086 emulator (real mode, integer instruction set) for the browser.
//
// Runs the machine code produced by NASM from asm8086/vitals.asm. Supports the
// whole 8086 one-byte opcode map except I/O (IN/OUT), interrupts (INT/INTO),
// ESC and WAIT, which the program does not need; an unsupported opcode throws.
// The tests run every input combination here and on Unicorn (a real x86
// emulator) and require identical memory results.

const FLAG = { CF: 0x0001, PF: 0x0004, AF: 0x0010, ZF: 0x0040, SF: 0x0080,
               TF: 0x0100, IF: 0x0200, DF: 0x0400, OF: 0x0800 };

const PARITY = new Uint8Array(256);
for (let i = 0; i < 256; i++) {
  let b = 0;
  for (let v = i; v; v >>= 1) b ^= v & 1;
  PARITY[i] = b ? 0 : 1;
}

export const REG16 = ["AX", "CX", "DX", "BX", "SP", "BP", "SI", "DI"];
export const SEGS = ["ES", "CS", "SS", "DS"];

export class Cpu8086 {
  constructor() {
    this.mem = new Uint8Array(0x100000);
    this.r = new Uint16Array(8);          // AX CX DX BX SP BP SI DI
    this.s = new Uint16Array(4);          // ES CS SS DS
    this.ip = 0;
    this.flags = 0x0002;
    this.halted = false;
    this.instructions = 0;
  }

  // -------------------------------------------------------------- memory
  lin(seg, off) { return ((seg << 4) + (off & 0xFFFF)) & 0xFFFFF; }
  rb(seg, off) { return this.mem[this.lin(seg, off)]; }
  rw(seg, off) { return this.rb(seg, off) | (this.rb(seg, off + 1) << 8); }
  wb(seg, off, v) { this.mem[this.lin(seg, off)] = v & 0xFF; }
  ww(seg, off, v) { this.wb(seg, off, v); this.wb(seg, off + 1, v >> 8); }
  load(seg, off, bytes) { this.mem.set(bytes, this.lin(seg, off)); }

  fetch8() { const v = this.rb(this.s[1], this.ip); this.ip = (this.ip + 1) & 0xFFFF; return v; }
  fetch16() { const v = this.rw(this.s[1], this.ip); this.ip = (this.ip + 2) & 0xFFFF; return v; }
  fetchS8() { const v = this.fetch8(); return v & 0x80 ? v - 256 : v; }

  push(v) { this.r[4] = (this.r[4] - 2) & 0xFFFF; this.ww(this.s[2], this.r[4], v); }
  pop() { const v = this.rw(this.s[2], this.r[4]); this.r[4] = (this.r[4] + 2) & 0xFFFF; return v; }

  // ----------------------------------------------------------- registers
  get8(i) { return i < 4 ? this.r[i] & 0xFF : this.r[i - 4] >> 8; }
  set8(i, v) {
    v &= 0xFF;
    if (i < 4) this.r[i] = (this.r[i] & 0xFF00) | v;
    else this.r[i - 4] = (this.r[i - 4] & 0x00FF) | (v << 8);
  }
  getR(w, i) { return w ? this.r[i] : this.get8(i); }
  setR(w, i, v) { if (w) this.r[i] = v & 0xFFFF; else this.set8(i, v); }

  flag(f) { return (this.flags & f) !== 0; }
  setFlag(f, on) { if (on) this.flags |= f; else this.flags &= ~f; }

  // ------------------------------------------------------------- ModRM
  modrm() {
    const b = this.fetch8();
    const m = { mod: b >> 6, reg: (b >> 3) & 7, rm: b & 7, ea: 0, seg: 3 };
    if (m.mod === 3) return m;
    let ea, seg = 3;
    switch (m.rm) {
      case 0: ea = this.r[3] + this.r[6]; break;               // [BX+SI]
      case 1: ea = this.r[3] + this.r[7]; break;               // [BX+DI]
      case 2: ea = this.r[5] + this.r[6]; seg = 2; break;      // [BP+SI]
      case 3: ea = this.r[5] + this.r[7]; seg = 2; break;      // [BP+DI]
      case 4: ea = this.r[6]; break;                           // [SI]
      case 5: ea = this.r[7]; break;                           // [DI]
      case 6:
        if (m.mod === 0) { ea = this.fetch16(); break; }       // [disp16]
        ea = this.r[5]; seg = 2; break;                        // [BP+disp]
      default: ea = this.r[3];                                 // [BX]
    }
    if (m.mod === 1) ea += this.fetchS8();
    else if (m.mod === 2) ea += this.fetch16();
    m.ea = ea & 0xFFFF;
    m.seg = this.segOverride !== null ? this.segOverride : seg;
    return m;
  }
  readRM(m, w) {
    if (m.mod === 3) return this.getR(w, m.rm);
    const seg = this.s[m.seg];
    return w ? this.rw(seg, m.ea) : this.rb(seg, m.ea);
  }
  writeRM(m, w, v) {
    if (m.mod === 3) { this.setR(w, m.rm, v); return; }
    const seg = this.s[m.seg];
    if (w) this.ww(seg, m.ea, v); else this.wb(seg, m.ea, v);
  }
  dataSeg(def = 3) { return this.s[this.segOverride !== null ? this.segOverride : def]; }

  // --------------------------------------------------------------- flags
  szp(w, res) {
    const mask = w ? 0xFFFF : 0xFF;
    res &= mask;
    this.setFlag(FLAG.ZF, res === 0);
    this.setFlag(FLAG.SF, (res & (w ? 0x8000 : 0x80)) !== 0);
    this.setFlag(FLAG.PF, PARITY[res & 0xFF] === 1);
    return res;
  }

  alu(op, a, b, w) {
    const mask = w ? 0xFFFF : 0xFF, sign = w ? 0x8000 : 0x80;
    let res, c;
    switch (op) {
      case 0: case 2: {                                         // ADD, ADC
        c = op === 2 && this.flag(FLAG.CF) ? 1 : 0;
        res = a + b + c;
        this.setFlag(FLAG.CF, res > mask);
        this.setFlag(FLAG.AF, ((a ^ b ^ res) & 0x10) !== 0);
        this.setFlag(FLAG.OF, ((a ^ res) & (b ^ res) & sign) !== 0);
        return this.szp(w, res);
      }
      case 3: case 5: case 7: {                                 // SBB, SUB, CMP
        c = op === 3 && this.flag(FLAG.CF) ? 1 : 0;
        res = a - b - c;
        this.setFlag(FLAG.CF, res < 0);
        this.setFlag(FLAG.AF, ((a ^ b ^ res) & 0x10) !== 0);
        this.setFlag(FLAG.OF, ((a ^ b) & (a ^ res) & sign) !== 0);
        return this.szp(w, res);
      }
      default: {                                                // OR, AND, XOR
        res = op === 1 ? a | b : op === 4 ? a & b : a ^ b;
        this.setFlag(FLAG.CF, false);
        this.setFlag(FLAG.OF, false);
        this.setFlag(FLAG.AF, false);
        return this.szp(w, res);
      }
    }
  }

  incdec(v, w, dec) {
    const sign = w ? 0x8000 : 0x80, mask = w ? 0xFFFF : 0xFF;
    const res = (dec ? v - 1 : v + 1) & mask;
    this.setFlag(FLAG.OF, dec ? v === sign : res === sign);
    this.setFlag(FLAG.AF, dec ? (v & 0xF) === 0 : (res & 0xF) === 0);
    return this.szp(w, res);                                    // CF unchanged
  }

  cond(cc) {
    const f = (x) => this.flag(x);
    switch (cc >> 1) {
      case 0: return f(FLAG.OF) !== !!(cc & 1);                         // JO / JNO
      case 1: return f(FLAG.CF) !== !!(cc & 1);                         // JB / JAE
      case 2: return f(FLAG.ZF) !== !!(cc & 1);                         // JE / JNE
      case 3: return (f(FLAG.CF) || f(FLAG.ZF)) !== !!(cc & 1);         // JBE / JA
      case 4: return f(FLAG.SF) !== !!(cc & 1);                         // JS / JNS
      case 5: return f(FLAG.PF) !== !!(cc & 1);                         // JP / JNP
      case 6: return (f(FLAG.SF) !== f(FLAG.OF)) !== !!(cc & 1);        // JL / JGE
      default: return ((f(FLAG.SF) !== f(FLAG.OF)) || f(FLAG.ZF)) !== !!(cc & 1); // JLE / JG
    }
  }

  shift(op, v, count, w) {
    const bits = w ? 16 : 8, mask = w ? 0xFFFF : 0xFF, sign = w ? 0x8000 : 0x80;
    if (count === 0) return v;
    let cf = this.flag(FLAG.CF);
    for (let i = 0; i < count; i++) {
      switch (op) {
        case 0: cf = (v & sign) !== 0; v = ((v << 1) | (cf ? 1 : 0)) & mask; break;      // ROL
        case 1: cf = (v & 1) !== 0; v = (v >> 1) | (cf ? sign : 0); break;                // ROR
        case 2: { const c = cf; cf = (v & sign) !== 0; v = ((v << 1) | (c ? 1 : 0)) & mask; break; } // RCL
        case 3: { const c = cf; cf = (v & 1) !== 0; v = (v >> 1) | (c ? sign : 0); break; }           // RCR
        case 4: case 6: cf = (v & sign) !== 0; v = (v << 1) & mask; break;                // SHL/SAL
        case 5: cf = (v & 1) !== 0; v >>= 1; break;                                       // SHR
        default: cf = (v & 1) !== 0; v = (v >> 1) | (v & sign); break;                    // SAR
      }
    }
    this.setFlag(FLAG.CF, cf);
    if (op >= 4) this.szp(w, v);
    const msb = (v & sign) !== 0;
    if (op === 0 || op === 2 || op === 4 || op === 6) this.setFlag(FLAG.OF, msb !== cf);
    else if (op === 1 || op === 3) this.setFlag(FLAG.OF, msb !== ((v & (sign >> 1)) !== 0));
    else if (op === 5) this.setFlag(FLAG.OF, count === 1 ? ((v << 1) & sign) !== 0 : false);
    else this.setFlag(FLAG.OF, false);
    void bits;
    return v;
  }

  group3(m, w) {
    const v = this.readRM(m, w);
    switch (m.reg) {
      case 0: case 1: this.alu(4, v, w ? this.fetch16() : this.fetch8(), w); return;   // TEST imm
      case 2: this.writeRM(m, w, ~v); return;                                         // NOT
      case 3: { const res = this.alu(5, 0, v, w); this.writeRM(m, w, res);            // NEG
                this.setFlag(FLAG.CF, v !== 0); return; }
      case 4: {                                                                       // MUL
        if (w) { const p = this.r[0] * v; this.r[0] = p & 0xFFFF; this.r[2] = (p >>> 16) & 0xFFFF;
                 const hi = this.r[2] !== 0; this.setFlag(FLAG.CF, hi); this.setFlag(FLAG.OF, hi); }
        else { const p = (this.r[0] & 0xFF) * v; this.r[0] = p & 0xFFFF;
               const hi = (p >> 8) !== 0; this.setFlag(FLAG.CF, hi); this.setFlag(FLAG.OF, hi); }
        return;
      }
      case 5: {                                                                       // IMUL
        if (w) { const a = (this.r[0] << 16) >> 16, b = (v << 16) >> 16, p = a * b;
                 this.r[0] = p & 0xFFFF; this.r[2] = (p >> 16) & 0xFFFF;
                 const ov = p !== ((p << 16) >> 16); this.setFlag(FLAG.CF, ov); this.setFlag(FLAG.OF, ov); }
        else { const a = ((this.r[0] & 0xFF) << 24) >> 24, b = (v << 24) >> 24, p = a * b;
               this.r[0] = p & 0xFFFF;
               const ov = p !== ((p << 24) >> 24); this.setFlag(FLAG.CF, ov); this.setFlag(FLAG.OF, ov); }
        return;
      }
      case 6: {                                                                       // DIV
        if (v === 0) throw new Error("8086 divide error");
        if (w) { const n = this.r[2] * 65536 + this.r[0], q = Math.floor(n / v);
                 if (q > 0xFFFF) throw new Error("8086 divide error");
                 this.r[0] = q; this.r[2] = n % v; }
        else { const n = this.r[0], q = Math.floor(n / v);
               if (q > 0xFF) throw new Error("8086 divide error");
               this.r[0] = ((n % v) << 8) | q; }
        return;
      }
      default: {                                                                      // IDIV
        if (v === 0) throw new Error("8086 divide error");
        if (w) { const n = ((this.r[2] << 16) | this.r[0]), d = (v << 16) >> 16;
                 const q = Math.trunc(n / d), rem = n - q * d;
                 if (q > 32767 || q < -32768) throw new Error("8086 divide error");
                 this.r[0] = q & 0xFFFF; this.r[2] = rem & 0xFFFF; }
        else { const n = (this.r[0] << 16) >> 16, d = (v << 24) >> 24;
               const q = Math.trunc(n / d), rem = n - q * d;
               if (q > 127 || q < -128) throw new Error("8086 divide error");
               this.r[0] = ((rem & 0xFF) << 8) | (q & 0xFF); }
      }
    }
  }

  // String instructions (one element; REP handled by the caller)
  string(op, w) {
    const d = this.flag(FLAG.DF) ? -(w ? 2 : 1) : (w ? 2 : 1);
    const src = this.dataSeg(3), es = this.s[0];
    const rd = (seg, off) => w ? this.rw(seg, off) : this.rb(seg, off);
    switch (op) {
      case 0xA4: case 0xA5: if (w) this.ww(es, this.r[7], rd(src, this.r[6])); else this.wb(es, this.r[7], rd(src, this.r[6]));
        this.r[6] += d; this.r[7] += d; return;
      case 0xA6: case 0xA7: this.alu(7, rd(src, this.r[6]), rd(es, this.r[7]), w); this.r[6] += d; this.r[7] += d; return;
      case 0xAA: case 0xAB: if (w) this.ww(es, this.r[7], this.r[0]); else this.wb(es, this.r[7], this.r[0]); this.r[7] += d; return;
      case 0xAC: case 0xAD: this.setR(w, 0, rd(src, this.r[6])); this.r[6] += d; return;
      default: this.alu(7, this.getR(w, 0), rd(es, this.r[7]), w); this.r[7] += d;   // SCAS
    }
  }

  // ----------------------------------------------------------- execution
  step() {
    if (this.halted) return;
    this.segOverride = null;
    let rep = 0;
    let op = this.fetch8();
    for (;;) {                                         // prefixes
      if (op === 0x26 || op === 0x2E || op === 0x36 || op === 0x3E) this.segOverride = (op >> 3) & 3;
      else if (op === 0xF2 || op === 0xF3) rep = op;
      else if (op !== 0xF0) break;                     // LOCK: ignored
      op = this.fetch8();
    }
    this.instructions++;
    this.exec(op, rep);
  }

  exec(op, rep) {
    const r = this.r;
    if (op < 0x40 && (op & 7) < 6) {                   // ALU forms
      const alu = op >> 3, form = op & 7, w = op & 1;
      if (form < 4) {
        const m = this.modrm();
        if (form < 2) {                                // rm, reg
          const res = this.alu(alu, this.readRM(m, w), this.getR(w, m.reg), w);
          if (alu !== 7) this.writeRM(m, w, res);
        } else {                                       // reg, rm
          const res = this.alu(alu, this.getR(w, m.reg), this.readRM(m, w), w);
          if (alu !== 7) this.setR(w, m.reg, res);
        }
      } else {                                         // AL/AX, imm
        const res = this.alu(alu, this.getR(w, 0), w ? this.fetch16() : this.fetch8(), w);
        if (alu !== 7) this.setR(w, 0, res);
      }
      return;
    }
    if (op >= 0x40 && op < 0x50) { const i = op & 7; r[i] = this.incdec(r[i], 1, op >= 0x48); return; }
    if (op >= 0x50 && op < 0x58) { const v = op === 0x54 ? r[4] - 2 : r[op & 7]; this.push(v); return; }
    if (op >= 0x58 && op < 0x60) { r[op & 7] = this.pop(); return; }
    if (op >= 0x70 && op < 0x80) { const d = this.fetchS8(); if (this.cond(op & 15)) this.ip = (this.ip + d) & 0xFFFF; return; }
    if (op >= 0x91 && op < 0x98) { const i = op & 7, t = r[0]; r[0] = r[i]; r[i] = t; return; }
    if (op >= 0xB0 && op < 0xB8) { this.set8(op & 7, this.fetch8()); return; }
    if (op >= 0xB8 && op < 0xC0) { r[op & 7] = this.fetch16(); return; }
    if (op >= 0xA4 && op <= 0xAF && op !== 0xA8 && op !== 0xA9) {
      const w = op & 1;
      if (!rep) { this.string(op, w); return; }
      const cmp = op === 0xA6 || op === 0xA7 || op === 0xAE || op === 0xAF;
      while (r[1] !== 0) {
        this.string(op, w);
        r[1]--;
        if (cmp && this.flag(FLAG.ZF) !== (rep === 0xF3)) break;
      }
      return;
    }

    switch (op) {
      case 0x06: case 0x0E: case 0x16: case 0x1E: this.push(this.s[op >> 3]); return;
      case 0x07: case 0x17: case 0x1F: this.s[op >> 3] = this.pop(); return;
      case 0x27: case 0x2F: {                          // DAA / DAS
        let al = r[0] & 0xFF; const sub = op === 0x2F; const oldCF = this.flag(FLAG.CF), oldAL = al;
        let cf = false;
        if ((al & 0x0F) > 9 || this.flag(FLAG.AF)) { al = sub ? al - 6 : al + 6; this.setFlag(FLAG.AF, true); cf = oldCF || al > 0xFF || al < 0; }
        else this.setFlag(FLAG.AF, false);
        if (oldAL > 0x99 || oldCF) { al = sub ? al - 0x60 : al + 0x60; cf = true; }
        this.setFlag(FLAG.CF, cf); this.set8(0, al); this.szp(0, al & 0xFF); return;
      }
      case 0x37: case 0x3F: {                          // AAA / AAS
        if ((r[0] & 0x0F) > 9 || this.flag(FLAG.AF)) {
          const al = op === 0x37 ? (r[0] & 0xFF) + 6 : (r[0] & 0xFF) - 6;
          const ah = ((r[0] >> 8) + (op === 0x37 ? 1 : -1)) & 0xFF;
          r[0] = (ah << 8) | (al & 0x0F); this.setFlag(FLAG.AF, true); this.setFlag(FLAG.CF, true);
        } else { r[0] &= 0xFF0F; this.setFlag(FLAG.AF, false); this.setFlag(FLAG.CF, false); }
        return;
      }
      case 0x80: case 0x81: case 0x82: case 0x83: {    // group 1: ALU rm, imm
        const w = op & 1, m = this.modrm();
        const a = this.readRM(m, w);
        let b = op === 0x81 ? this.fetch16() : this.fetch8();
        if (op === 0x83 && b & 0x80) b |= 0xFF00;      // sign-extended imm8
        const res = this.alu(m.reg, a, b, w);
        if (m.reg !== 7) this.writeRM(m, w, res);
        return;
      }
      case 0x84: case 0x85: { const w = op & 1, m = this.modrm(); this.alu(4, this.readRM(m, w), this.getR(w, m.reg), w); return; }
      case 0x86: case 0x87: { const w = op & 1, m = this.modrm(); const a = this.readRM(m, w);
        this.writeRM(m, w, this.getR(w, m.reg)); this.setR(w, m.reg, a); return; }
      case 0x88: case 0x89: { const w = op & 1, m = this.modrm(); this.writeRM(m, w, this.getR(w, m.reg)); return; }
      case 0x8A: case 0x8B: { const w = op & 1, m = this.modrm(); this.setR(w, m.reg, this.readRM(m, w)); return; }
      case 0x8C: { const m = this.modrm(); this.writeRM(m, 1, this.s[m.reg & 3]); return; }
      case 0x8D: { const m = this.modrm(); r[m.reg] = m.ea; return; }
      case 0x8E: { const m = this.modrm(); this.s[m.reg & 3] = this.readRM(m, 1); return; }
      case 0x8F: { const m = this.modrm(); this.writeRM(m, 1, this.pop()); return; }
      case 0x90: return;
      case 0x98: r[0] = (r[0] & 0x80) ? (r[0] | 0xFF00) : (r[0] & 0x00FF); return;   // CBW
      case 0x99: r[2] = (r[0] & 0x8000) ? 0xFFFF : 0; return;                        // CWD
      case 0x9A: { const ip = this.fetch16(), cs = this.fetch16(); this.push(this.s[1]); this.push(this.ip);
        this.s[1] = cs; this.ip = ip; return; }
      case 0x9C: this.push(this.flags | 0xF002); return;
      case 0x9D: this.flags = (this.pop() & 0x0FD5) | 0x0002; return;
      case 0x9E: this.flags = (this.flags & 0xFF00) | ((r[0] >> 8) & 0xD5) | 0x02; return;
      case 0x9F: r[0] = (r[0] & 0x00FF) | ((this.flags & 0xFF) << 8); return;
      case 0xA0: this.set8(0, this.rb(this.dataSeg(), this.fetch16())); return;
      case 0xA1: r[0] = this.rw(this.dataSeg(), this.fetch16()); return;
      case 0xA2: this.wb(this.dataSeg(), this.fetch16(), r[0]); return;
      case 0xA3: this.ww(this.dataSeg(), this.fetch16(), r[0]); return;
      case 0xA8: this.alu(4, r[0] & 0xFF, this.fetch8(), 0); return;
      case 0xA9: this.alu(4, r[0], this.fetch16(), 1); return;
      case 0xC2: { const n = this.fetch16(); this.ip = this.pop(); r[4] += n; return; }
      case 0xC3: this.ip = this.pop(); return;
      case 0xC4: case 0xC5: { const m = this.modrm(), seg = this.s[m.seg];
        r[m.reg] = this.rw(seg, m.ea); this.s[op === 0xC4 ? 0 : 3] = this.rw(seg, m.ea + 2); return; }
      case 0xC6: case 0xC7: { const w = op & 1, m = this.modrm(); this.writeRM(m, w, w ? this.fetch16() : this.fetch8()); return; }
      case 0xCA: { const n = this.fetch16(); this.ip = this.pop(); this.s[1] = this.pop(); r[4] += n; return; }
      case 0xCB: this.ip = this.pop(); this.s[1] = this.pop(); return;
      case 0xCF: this.ip = this.pop(); this.s[1] = this.pop(); this.flags = (this.pop() & 0x0FD5) | 2; return;
      case 0xD0: case 0xD1: case 0xD2: case 0xD3: {
        const w = op & 1, m = this.modrm();
        const count = op < 0xD2 ? 1 : r[1] & 0xFF;
        this.writeRM(m, w, this.shift(m.reg, this.readRM(m, w), count, w));
        return;
      }
      case 0xD4: { const base = this.fetch8(); if (!base) throw new Error("8086 divide error");
        const al = r[0] & 0xFF; r[0] = (Math.floor(al / base) << 8) | (al % base); this.szp(0, r[0] & 0xFF); return; }
      case 0xD5: { const base = this.fetch8(); const al = ((r[0] >> 8) * base + (r[0] & 0xFF)) & 0xFF;
        r[0] = al; this.szp(0, al); return; }
      case 0xD7: this.set8(0, this.rb(this.dataSeg(), r[3] + (r[0] & 0xFF))); return;   // XLAT
      case 0xE0: case 0xE1: case 0xE2: {               // LOOPNZ / LOOPZ / LOOP
        const d = this.fetchS8(); r[1]--;
        const z = this.flag(FLAG.ZF);
        const go = r[1] !== 0 && (op === 0xE2 || (op === 0xE1 ? z : !z));
        if (go) this.ip = (this.ip + d) & 0xFFFF;
        return;
      }
      case 0xE3: { const d = this.fetchS8(); if (r[1] === 0) this.ip = (this.ip + d) & 0xFFFF; return; }
      case 0xE8: { const d = this.fetch16(); this.push(this.ip); this.ip = (this.ip + d) & 0xFFFF; return; }
      case 0xE9: { const d = this.fetch16(); this.ip = (this.ip + d) & 0xFFFF; return; }
      case 0xEA: { const ip = this.fetch16(), cs = this.fetch16(); this.ip = ip; this.s[1] = cs; return; }
      case 0xEB: { const d = this.fetchS8(); this.ip = (this.ip + d) & 0xFFFF; return; }
      case 0xF4: this.halted = true; return;
      case 0xF5: this.flags ^= FLAG.CF; return;
      case 0xF6: case 0xF7: this.group3(this.modrm(), op & 1); return;
      case 0xF8: this.setFlag(FLAG.CF, false); return;
      case 0xF9: this.setFlag(FLAG.CF, true); return;
      case 0xFA: this.setFlag(FLAG.IF, false); return;
      case 0xFB: this.setFlag(FLAG.IF, true); return;
      case 0xFC: this.setFlag(FLAG.DF, false); return;
      case 0xFD: this.setFlag(FLAG.DF, true); return;
      case 0xFE: case 0xFF: {
        const w = op & 1, m = this.modrm();
        switch (m.reg) {
          case 0: case 1: this.writeRM(m, w, this.incdec(this.readRM(m, w), w, m.reg === 1)); return;
          case 2: { const t = this.readRM(m, 1); this.push(this.ip); this.ip = t; return; }   // CALL near rm
          case 3: { const seg = this.s[m.seg]; this.push(this.s[1]); this.push(this.ip);
                    this.ip = this.rw(seg, m.ea); this.s[1] = this.rw(seg, m.ea + 2); return; }
          case 4: this.ip = this.readRM(m, 1); return;                                       // JMP near rm
          case 5: { const seg = this.s[m.seg]; this.ip = this.rw(seg, m.ea); this.s[1] = this.rw(seg, m.ea + 2); return; }
          case 6: this.push(this.readRM(m, 1)); return;
        }
        break;
      }
    }
    throw new Error(`8086 opcode ${op.toString(16).toUpperCase()}h not supported at ` +
                    `${this.s[1].toString(16)}:${((this.ip - 1) & 0xFFFF).toString(16)}`);
  }

  /** Run until HLT (or the step limit). Returns the number of instructions. */
  runUntilHalt(limit = 200000) {
    const start = this.instructions;
    this.halted = false;
    while (!this.halted) {
      if (this.instructions - start > limit) throw new Error("8086 program did not reach HLT");
      this.step();
    }
    return this.instructions - start;
  }

  regs() {
    const o = {};
    REG16.forEach((n, i) => { o[n] = this.r[i]; });
    SEGS.forEach((n, i) => { o[n] = this.s[i]; });
    o.IP = this.ip;
    o.FLAGS = this.flags;
    return o;
  }
}
