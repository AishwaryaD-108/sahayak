// Short non-speech sounds so blind and low-literacy users know what is happening without reading.
export class Earcons {
  constructor(ctx) {
    this.ctx = ctx;
  }

  tone(freq, start, dur, type = "sine", gain = 0.18) {
    const t = this.ctx.currentTime + start;
    const o = this.ctx.createOscillator();
    const g = this.ctx.createGain();
    o.type = type;
    o.frequency.setValueAtTime(freq, t);
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(gain, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g).connect(this.ctx.destination);
    o.start(t);
    o.stop(t + dur + 0.02);
  }

  start() { this.tone(523, 0, 0.12); this.tone(784, 0.12, 0.18); }        // rising: listening
  stop() { this.tone(784, 0, 0.12); this.tone(523, 0.12, 0.18); }         // falling: ended
  success() { this.tone(523, 0, 0.12); this.tone(659, 0.1, 0.12); this.tone(784, 0.2, 0.25); }
  attention() { this.tone(880, 0, 0.1); this.tone(880, 0.16, 0.1); }      // keypad / camera needed
  warning() { this.tone(220, 0, 0.25, "square", 0.12); this.tone(180, 0.3, 0.35, "square", 0.12); }
  key() { this.tone(1200, 0, 0.04, "sine", 0.08); }
  error() { this.tone(300, 0, 0.15, "triangle"); this.tone(250, 0.17, 0.2, "triangle"); }
}
