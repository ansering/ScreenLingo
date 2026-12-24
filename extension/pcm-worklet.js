// Listening stays stereo. Only this branch receives filtered mono at 48 kHz.
class ScreenLingoPCM extends AudioWorkletProcessor {
  constructor() {
    super();
    this.data = new Int16Array(2048);
    this.count = 0;
    this.port.onmessage = () => {
      if (this.count) this.send();
      this.port.postMessage({done: true});
      this.done = true;
    };
  }

  send() {
    const samples = this.data.slice(0, this.count);
    this.port.postMessage({startSample: this.start, samples}, [samples.buffer]);
    this.start += this.count;
    this.count = 0;
  }

  process(inputs, outputs) {
    if (this.done) return false;
    const input = inputs[0][0];
    // Anchor a seek once, then count samples across render quanta, including pause/resume.
    if (this.start === undefined) {
      this.start = Math.ceil(currentFrame / 3);
      this.phase = this.start * 3 - currentFrame;
    }
    const frames = outputs[0][0].length;
    for (; this.phase < frames; this.phase += 3) {
      const i = this.phase;
      const value = input ? input[i] : 0;
      this.data[this.count++] = Math.round(Math.max(-1, Math.min(1, value)) * 32767);
      if (this.count === this.data.length) this.send();
    }
    this.phase -= frames;
    return true;
  }
}
registerProcessor('screenlingo-pcm', ScreenLingoPCM);
