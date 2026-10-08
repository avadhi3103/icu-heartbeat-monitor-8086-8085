// Bedside patient monitor screen, drawn on a 2D canvas (used as the texture
// of the 3D monitor and as the enlarged on-screen monitor).
//
// The numbers, rhythm type and alarm come from the 8086 / 8085 outputs; this
// file only DRAWS them: it turns the heart rate and rhythm into a sweeping
// ECG trace, a pulse (SpO2) wave and a breathing wave.

const W = 1024, H = 640;
const SWEEP_SECONDS = 6;               // time for a trace to cross the screen
const C = {
  bg: "#05080d", grid: "#0d1a22", ecg: "#39ff6a", spo2: "#ffe53b", resp: "#39e7ff",
  bp: "#ff4b4b", text: "#cfe3ee", dim: "#5f7a88",
};
const ALARM_NAMES = [["HR", 0x01], ["BP", 0x02], ["SpO2", 0x04], ["RESP", 0x08], ["RHYTHM", 0x10]];
const RHYTHM_TEXT = ["SINUS RHYTHM", "SINUS TACHY", "SINUS BRADY", "IRREGULAR", "ASYSTOLE"];

function gauss(t, mu, sigma, amp) {
  const d = (t - mu) / sigma;
  return amp * Math.exp(-0.5 * d * d);
}

class Trace {
  constructor(n) { this.buf = new Float32Array(n).fill(NaN); this.pos = 0; }
  push(v) { this.buf[this.pos] = v; this.pos = (this.pos + 1) % this.buf.length; }
}

export class BedsideMonitor {
  constructor(canvas) {
    this.canvas = canvas;
    canvas.width = W;
    canvas.height = H;
    this.ctx = canvas.getContext("2d");
    this.vitals = { HR: 0, SYS: 0, DIA: 0, MAP: 0, SPO2: 0, RR: 0, RHYTHM: 0 };
    this.alarm = { level: 0, bits: 0, count: 0 };
    this.vent = false;
    this.t = 0;                         // waveform time, seconds
    this.beats = [];                    // times of recent R waves
    this.nextBeat = 0.5;
    this.breathPhase = 0;
    this.breathValue = 0;
    this.lastBeat = -10;
    this.ecg = new Trace(600);
    this.pleth = new Trace(600);
    this.resp = new Trace(600);
    this.sampleAcc = 0;
    this.records = [];                  // vitals record table
    this.recordTimer = 0;
    this.clock = 0;                     // simulated seconds since start
    this.fibPhase = Math.random() * 10;
  }

  setData(vitals, alarm, vent) {
    this.vitals = vitals;
    this.alarm = alarm;
    this.vent = vent;
  }

  /** Advance the waveforms by dt seconds. Returns true if a heart beat (R wave) happened. */
  update(dt) {
    const v = this.vitals;
    let beat = false;
    this.t += dt;
    this.clock += dt;

    // --- heart beats: interval from the heart rate the 8086 reported
    const asystole = v.RHYTHM === 4 || v.HR === 0;
    if (asystole) {
      this.nextBeat = this.t + 0.3;
    } else if (this.t >= this.nextBeat) {
      this.beats.push(this.t);
      if (this.beats.length > 6) this.beats.shift();
      this.lastBeat = this.t;
      beat = true;
      let interval = 60 / Math.max(v.HR, 1);
      if (v.RHYTHM === 3) interval *= 0.65 + Math.random() * 0.7;    // irregular
      this.nextBeat = this.t + interval;
    }

    // --- breathing: from the respiration rate the 8086 reported
    if (v.RR > 0) this.breathPhase = (this.breathPhase + dt * v.RR / 60) % 1;
    this.breathValue = v.RR > 0 ? this.breathShape(this.breathPhase) : 0;

    // --- sample the traces at 100 Hz into the sweep buffers
    this.sampleAcc += dt;
    const step = SWEEP_SECONDS / this.ecg.buf.length;
    while (this.sampleAcc >= step) {
      this.sampleAcc -= step;
      const ts = this.t - this.sampleAcc;
      this.ecg.push(this.ecgAt(ts, asystole));
      this.pleth.push(this.plethAt(ts));
      this.resp.push(v.RR > 0 ? this.breathValue : 0);
    }

    // --- vitals record every 10 s
    this.recordTimer += dt;
    if (this.recordTimer >= 10) {
      this.recordTimer = 0;
      this.records.unshift({ t: this.clock, ...v });
      this.records.length = Math.min(this.records.length, 3);
    }
    return beat;
  }

  breathShape(phase) {
    if (this.vent) {                                  // ventilator: square-ish pressure wave
      if (phase < 0.08) return phase / 0.08;
      if (phase < 0.33) return 1;
      if (phase < 0.43) return 1 - (phase - 0.33) / 0.1;
      return 0;
    }
    return 0.5 - 0.5 * Math.cos(2 * Math.PI * phase); // spontaneous breathing
  }

  ecgAt(t, asystole) {
    const noise = (Math.random() - 0.5) * 0.02;
    if (asystole) return noise;
    let y = noise;
    const irregular = this.vitals.RHYTHM === 3;
    if (irregular) {                                  // fibrillation-like baseline, no P waves
      y += 0.04 * Math.sin(t * 37 + this.fibPhase) + 0.03 * Math.sin(t * 53);
    }
    for (const b of this.beats) {
      const d = t - b;
      if (d < -0.25 || d > 0.6) continue;
      if (!irregular) y += gauss(d, -0.16, 0.025, 0.12);           // P
      y += gauss(d, -0.03, 0.010, -0.12);                          // Q
      y += gauss(d, 0.0, 0.012, 1.0);                              // R
      y += gauss(d, 0.03, 0.012, -0.28);                           // S
      y += gauss(d, 0.24, 0.045, 0.28);                            // T
    }
    return y;
  }

  plethAt(t) {
    if (this.vitals.SPO2 === 0) return (Math.random() - 0.5) * 0.01;
    let y = 0;
    for (const b of this.beats) {
      const d = t - b;
      if (d < 0 || d > 1.2) continue;
      y += gauss(d, 0.22, 0.07, 1.0) + gauss(d, 0.45, 0.06, 0.35);   // upstroke + dicrotic wave
    }
    return y;
  }

  // ------------------------------------------------------------------ draw
  draw() {
    const g = this.ctx, v = this.vitals, a = this.alarm;
    g.fillStyle = C.bg;
    g.fillRect(0, 0, W, H);

    // header bar + alarm banner (alarm decided by the 8085)
    g.fillStyle = "#0b141c";
    g.fillRect(0, 0, W, 48);
    g.font = "bold 22px Consolas, monospace";
    g.fillStyle = C.dim;
    g.fillText("BED 3   ICU   ADULT", 16, 32);
    const mins = Math.floor(this.clock / 60), secs = Math.floor(this.clock % 60);
    g.fillStyle = C.text;
    g.textAlign = "right";
    g.fillText(`${String(13 + Math.floor(mins / 60) % 24).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}:${String(secs).padStart(2, "0")}`, W - 16, 32);
    g.textAlign = "left";
    if (a.level > 0) {
      const blink = a.level === 2 ? Math.floor(this.clock * 2.5) % 2 === 0 : true;
      const names = ALARM_NAMES.filter(([, bit]) => a.bits & bit).map(([n]) => n).join("  ");
      g.fillStyle = a.level === 2 ? (blink ? "#e0161b" : "#7a0b0e") : "#e5b012";
      g.fillRect(250, 6, 460, 36);
      g.fillStyle = a.level === 2 ? "#fff" : "#111";
      g.textAlign = "center";
      g.fillText(`${a.level === 2 ? "!!! ALARM" : "! WARNING"}  ${names}`, 480, 32);
      g.textAlign = "left";
    } else {
      g.fillStyle = "#1e7f3a";
      g.fillText("ALL VITALS NORMAL", 380, 32);
    }

    // waveform area
    const left = 12, right = 690;
    this.drawGrid(left, 56, right - left, 432);
    this.drawTrace(this.ecg, C.ecg, left, 64, right - left, 150, 1.25, 0.65);
    this.drawTrace(this.pleth, C.spo2, left, 224, right - left, 110, 1.4, 0.9);
    this.drawTrace(this.resp, C.resp, left, 350, right - left, 120, 1.0, 0.9);
    g.font = "18px Consolas, monospace";
    g.fillStyle = C.ecg;
    g.fillText("II   x1   25 mm/s", left + 6, 80);
    g.fillStyle = C.ecg;
    g.fillText(RHYTHM_TEXT[v.RHYTHM] || "", left + 260, 80);
    g.fillStyle = C.spo2;
    g.fillText("Pleth", left + 6, 240);
    g.fillStyle = C.resp;
    g.fillText(this.vent ? "Resp (ventilator)" : "Resp", left + 6, 366);

    // vitals record table
    this.drawTable(left, 494, right - left, 140);

    // parameter boxes on the right
    const x0 = 700, w = W - x0 - 8;
    const beatGlow = this.t - this.lastBeat < 0.15;
    this.box(x0, 56, w, 150, C.ecg, "HR", "bpm", v.HR === 0 && v.RHYTHM === 4 ? "0" : String(v.HR),
      (beatGlow ? "♥" : "") + "  50-120");
    const bp = v.SYS === 0 ? "--/--" : `${v.SYS}/${v.DIA}`;
    this.box(x0, 212, w, 136, C.bp, "NIBP", "mmHg", bp, v.SYS === 0 ? "MAP --" : `MAP (${v.MAP})`, 66);
    this.box(x0, 354, w, 136, C.spo2, "SpO2", "%", v.SPO2 === 0 ? "---" : String(v.SPO2), "92-100");
    this.box(x0, 496, w, 138, C.resp, "RR", this.vent ? "rpm VENT" : "rpm", String(v.RR), "10-25");
  }

  drawGrid(x, y, w, h) {
    const g = this.ctx;
    g.strokeStyle = C.grid;
    g.lineWidth = 1;
    g.beginPath();
    for (let gx = x; gx <= x + w; gx += 28) { g.moveTo(gx, y); g.lineTo(gx, y + h); }
    for (let gy = y; gy <= y + h; gy += 28) { g.moveTo(x, gy); g.lineTo(x + w, gy); }
    g.stroke();
  }

  drawTrace(tr, color, x, y, w, h, scale, base) {
    const g = this.ctx, n = tr.buf.length;
    g.strokeStyle = color;
    g.lineWidth = 2.6;
    g.shadowColor = color;
    g.shadowBlur = 6;
    g.beginPath();
    let pen = false;
    for (let i = 0; i < n; i++) {
      const gap = (i - tr.pos + n) % n;
      const val = tr.buf[i];
      if (gap < 12 || Number.isNaN(val)) { pen = false; continue; }   // sweep gap ahead of the cursor
      const px = x + (i / n) * w;
      const py = y + h * base - val * h * 0.55 * scale;
      if (!pen) { g.moveTo(px, py); pen = true; } else g.lineTo(px, py);
    }
    g.stroke();
    g.shadowBlur = 0;
  }

  box(x, y, w, h, color, label, unit, value, sub, size = 92) {
    const g = this.ctx;
    g.strokeStyle = "#1c2b36";
    g.lineWidth = 2;
    g.strokeRect(x, y, w, h);
    g.fillStyle = color;
    g.font = "bold 22px Consolas, monospace";
    g.fillText(label, x + 10, y + 28);
    g.font = "16px Consolas, monospace";
    g.fillStyle = C.dim;
    g.fillText(unit, x + 10, y + 50);
    g.textAlign = "right";
    g.fillStyle = color;
    g.font = `bold ${size}px Consolas, monospace`;
    g.fillText(value, x + w - 12, y + h - 30);
    g.font = "18px Consolas, monospace";
    g.fillText(sub, x + w - 12, y + h - 8);
    g.textAlign = "left";
  }

  drawTable(x, y, w, h) {
    const g = this.ctx;
    g.strokeStyle = "#2a3c48";
    g.lineWidth = 1;
    g.strokeRect(x, y, w, h);
    const cols = ["Time", "HR", "NIBP", "MAP", "SpO2", "RR"];
    const cw = w / cols.length;
    g.font = "bold 17px Consolas, monospace";
    g.fillStyle = C.text;
    g.fillText("Vitals record", x + 8, y + 22);
    g.font = "16px Consolas, monospace";
    g.fillStyle = C.dim;
    cols.forEach((c, i) => g.fillText(c, x + 8 + i * cw, y + 46));
    g.fillStyle = C.text;
    this.records.forEach((r, row) => {
      const mins = Math.floor(r.t / 60), secs = Math.floor(r.t % 60);
      const cells = [`${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`, r.HR,
        r.SYS ? `${r.SYS}/${r.DIA}` : "--", r.SYS ? r.MAP : "--", r.SPO2 || "--", r.RR];
      cells.forEach((c, i) => g.fillText(String(c), x + 8 + i * cw, y + 72 + row * 24));
    });
  }
}
