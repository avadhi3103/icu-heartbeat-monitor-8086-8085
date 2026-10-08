// Monitor sounds (Web Audio): a beep for every heart beat whose pitch follows
// SpO2 like a real pulse oximeter, alarm tones, and the flat-line tone.

export class MonitorAudio {
  constructor() {
    this.enabled = false;
    this.ctx = null;
    this.alarmTimer = 0;
    this.flat = null;
  }

  enable(on) {
    this.enabled = on;
    if (on && !this.ctx) this.ctx = new AudioContext();
    if (this.ctx) (on ? this.ctx.resume() : this.ctx.suspend());
  }

  tone(freq, dur, gain = 0.08, when = 0) {
    if (!this.enabled || !this.ctx) return;
    const t = this.ctx.currentTime + when;
    const o = this.ctx.createOscillator(), g = this.ctx.createGain();
    o.type = "sine";
    o.frequency.value = freq;
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(gain, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g).connect(this.ctx.destination);
    o.start(t);
    o.stop(t + dur + 0.02);
  }

  beat(spo2) {
    const f = spo2 > 0 ? 440 + Math.max(0, spo2 - 70) * 14 : 440;   // lower pitch = lower SpO2
    this.tone(f, 0.09);
  }

  /** Called every frame: alarm pattern from the 8085 alarm level. */
  update(dt, level, asystole) {
    if (!this.enabled || !this.ctx) return;
    // continuous flat-line tone in asystole
    if (asystole && !this.flat) {
      const o = this.ctx.createOscillator(), g = this.ctx.createGain();
      o.frequency.value = 960;
      g.gain.value = 0.05;
      o.connect(g).connect(this.ctx.destination);
      o.start();
      this.flat = { o, g };
    } else if (!asystole && this.flat) {
      this.flat.o.stop();
      this.flat = null;
    }
    this.alarmTimer -= dt;
    if (level === 0 || this.alarmTimer > 0) return;
    if (level === 2) {                       // high priority: 3 + 2 fast beeps
      [0, 0.15, 0.3, 0.6, 0.75].forEach((w) => this.tone(1046, 0.12, 0.1, w));
      this.alarmTimer = 2.5;
    } else {                                 // medium priority: 3 slower beeps
      [0, 0.25, 0.5].forEach((w) => this.tone(698, 0.18, 0.07, w));
      this.alarmTimer = 6;
    }
  }

  stopAll() {
    if (this.flat) { this.flat.o.stop(); this.flat = null; }
  }
}
