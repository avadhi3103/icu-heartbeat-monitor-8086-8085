// The two processors and the shared "mailbox" memory between them.
//
// Every second:
//   1. organ levels + ventilator switch -> 8086 input bytes (1000:0F00)
//   2. 8086 starts at 1000:0000 and runs vitals.asm until HLT
//   3. its output bytes (1000:0F10..) are copied into 8085 memory at 2000h
//   4. 8085 starts at 0000h and runs alarm.asm until HLT
//   5. the monitor shows the 8086 outputs and the 8085 alarm bytes
// Nothing here decides anything about the patient: that is all in assembly.

import { Cpu8086 } from "./emu8086.js";
import { Cpu8085 } from "./emu8085.js";
import { ALARM_8085, SYM_8085, SYM_8086, VITALS_8086 } from "./firmware.js";

export const ORGANS = ["HEART", "LUNG", "KIDNEY", "LIVER", "BRAIN"];
export const OUTPUTS = ["HR", "SYS", "DIA", "MAP", "SPO2", "RR", "RHYTHM"];
export const RHYTHMS = ["Normal sinus rhythm", "Sinus tachycardia", "Sinus bradycardia",
                        "Irregular rhythm", "ASYSTOLE"];
export const SEG = 0x1000;

export class Machine {
  constructor() {
    this.cpu86 = new Cpu8086();
    this.cpu86.load(SEG, 0, VITALS_8086);
    this.cpu85 = new Cpu8085();
    this.cpu85.load(ALARM_8085, 0);
    this.sym86 = SYM_8086;
    this.sym85 = SYM_8085;
    this.samples = 0;
    this.last = null;
  }

  /** levels: {HEART: 0..3, ...}, vent: 0/1 -> {vitals, alarm, ...} */
  sample(levels, vent) {
    const c = this.cpu86, s = this.sym86;
    ORGANS.forEach((name) => c.wb(SEG, s["IN_" + name], levels[name] | 0));
    c.wb(SEG, s.IN_VENT, vent ? 1 : 0);
    c.s.fill(SEG);                       // CS = DS = ES = SS = 1000h
    c.r[4] = 0xFFFE;                     // SP
    c.ip = 0;
    const n86 = c.runUntilHalt();

    const vitals = {};
    OUTPUTS.forEach((name) => { vitals[name] = c.rb(SEG, s["OUT_" + name]); });

    const a = this.cpu85, t = this.sym85;
    OUTPUTS.forEach((name) => { a.mem[t[name]] = vitals[name]; });   // mailbox copy
    a.pc = 0;
    const t85 = a.runUntilHalt();
    const alarm = { level: a.mem[t.ALEVEL], bits: a.mem[t.ABITS], count: a.mem[t.ACOUNT] };

    this.samples++;
    this.last = { vitals, alarm, n86, t85 };
    return this.last;
  }

  /** 8086 data block 1000:0F00..0F4F (inputs, outputs, state) for the tests/debug view. */
  dataBlock() {
    const base = (SEG << 4) + 0x0F00;
    return this.cpu86.mem.slice(base, base + 0x50);
  }
}
