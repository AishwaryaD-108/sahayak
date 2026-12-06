// Mic capture: downsample to 16 kHz mono PCM16 in ~40 ms chunks, and report loudness (RMS).
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.phase = 0;
    this.acc = 0;
    this.n = 0;
    this.out = new Int16Array(640); // 40 ms at 16 kHz
    this.len = 0;
    this.sq = 0;
    this.count = 0;
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const x = ch[i];
      this.sq += x * x;
      this.count++;
      // Boxcar low-pass + fractional decimation (good enough for speech).
      this.acc += x;
      this.n++;
      this.phase += 1;
      if (this.phase >= this.ratio) {
        this.phase -= this.ratio;
        let s = this.acc / this.n;
        this.acc = 0;
        this.n = 0;
        s = Math.max(-1, Math.min(1, s));
        this.out[this.len++] = s < 0 ? s * 0x8000 : s * 0x7fff;
        if (this.len === this.out.length) {
          const rms = Math.sqrt(this.sq / Math.max(1, this.count));
          const buf = this.out.slice(0).buffer;
          this.port.postMessage({ pcm: buf, rms }, [buf]);
          this.len = 0;
          this.sq = 0;
          this.count = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("capture-processor", CaptureProcessor);
