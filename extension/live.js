'use strict';

// Same-page playback in the extension's isolated world.

(() => {
  const MAX_QUEUED_FRAMES = 8;
  const MAX_CACHE_MIB = 32;
  const MIB = 1024 * 1024;

  // On the first refresh after resume Edge can report performanceTime=0.
  // That sample has an audio position but no wall-clock reference to project.
  function presentationOffset(frameTime, performanceTime) {
    return performanceTime === 0 ? 0 : (frameTime - performanceTime) / 1000;
  }

  // Capture, subtitles and delayed playback share the audio context's timeline.
  // Media position is separate: it is the original player's time at frame capture.
  class Buffer {
    constructor(player) {
      this.player = player;
      this.packets = [];
      this.frames = [];
      this.positions = new Map();
      this.bytes = 0;
      this.count = 0;
    }

    async prime() {
      const {view, hooks} = this.player;
      const {canvas} = view;
      const error = e => hooks.error('无法编解码同页画面 · ' + e.message);
      this.decoder = new VideoDecoder({output: frame => this.frames.push(frame), error});
      this.decoder.configure({codec:'vp8', optimizeForLatency:true});
      this.encoder = new VideoEncoder({
        output: packet => {
          this.packets.push(packet);
          this.bytes += packet.byteLength;
        }, error
      });
      const {width, height} = canvas;
      // The playback buffer gives the encoder time to finish every frame.
      // WebCodecs 'quality' disallows skipping input to meet bitrate or frame-rate targets.
      this.encoder.configure({codec:'vp8', width, height, framerate:30,
        bitrate:Math.max(1600000, width * height * 3), latencyMode:'quality'});
      // Startup can take seconds. Do not let the decoder hold real frames during that time.
      const first = new VideoFrame(this.player.video, {timestamp:0});
      this.encoder.encode(first, {keyFrame:true});
      first.close();
      await this.encoder.flush();
      this.packets.length = this.bytes = 0;
    }

    connect() {
      const {video, ctx, gain, options, hooks} = this.player;
      this.stream = video.captureStream();
      const track = this.stream.getVideoTracks()[0];
      if (!track || !this.stream.getAudioTracks().length) {
        throw new Error('当前视频没有可读取的完整音画轨道，请使用字幕文件。');
      }
      // requestVideoFrameCallback reads the source video directly. Keep only
      // the audio capture active instead of producing a second video feed.
      track.stop();
      this.source = ctx.createMediaStreamSource(this.stream);
      this.delay = ctx.createDelay(options.delayMs / 1000 + 1);
      this.delay.delayTime.value = options.delayMs / 1000;
      this.source.connect(this.delay).connect(gain);

      // Downmix and low-pass only the ASR branch. The worklet outputs silence.
      this.tap = new AudioWorkletNode(ctx, 'screenlingo-pcm', {
        channelCount:1, channelCountMode:'explicit', outputChannelCount:[1]
      });
      let node = this.source;
      for (const q of [.5412, 1.3066]) {
        const filter = ctx.createBiquadFilter();
        filter.type = 'lowpass';
        filter.frequency.value = 6900;
        filter.Q.value = 20 * Math.log10(q);
        node = node.connect(filter);
      }
      node.connect(this.tap).connect(ctx.destination);
      this.tap.port.onmessage = ({data}) => {
        if (data.done) return hooks.flush();
        const pcm = btoa(String.fromCharCode(...new Uint8Array(data.samples.buffer)));
        hooks.audio({startSample:data.startSample, pcm});
      };
      this.start = ctx.currentTime;
      this.capture();
    }

    capture() {
      const {video, ctx, hooks} = this.player;
      // A captured track repeats the still image while paused. Bind submissions to
      // the source player's actual presented frames, including the media time to restore.
      // Web Audio exposes paired timestamps for one output sample. Map the
      // browser's intended video presentation to that clock, even if the
      // main thread received two frames during the same audio clock tick.
      const next = (_, {mediaTime, expectedDisplayTime}) => {
        const {contextTime, performanceTime} = ctx.getOutputTimestamp();
        submit(mediaTime, contextTime + presentationOffset(expectedDisplayTime, performanceTime));
      };
      const submit = (mediaTime, captureTime) => {
        try {
          const queued = this.encoder.encodeQueueSize;
          const queueFull = queued >= MAX_QUEUED_FRAMES;
          const cacheFull = this.bytes > MAX_CACHE_MIB * MIB;
          if (queueFull || cacheFull) {
            let reason;
            if (queueFull && cacheFull) reason = '画面编码排队已满，画面缓存也已超限。请降低画质后重试。';
            else if (queueFull) reason = '画面编码排队已满。请重试，若频繁出现可降低画质。';
            else reason = '画面缓存已超限。请缩短缓冲，已调到最短可降低画质。';
            const cache = cacheFull ? `>${MAX_CACHE_MIB}` : `${(this.bytes / MIB).toFixed(1)}/${MAX_CACHE_MIB}`;
            const size = `${video.videoWidth}×${video.videoHeight}`;
            throw new Error(`${reason}\n${size} · 缓冲 ${this.player.options.delayMs / 1000} 秒 · ` +
              `排队 ${queued}/${MAX_QUEUED_FRAMES} 帧 · 缓存 ${cache} MiB`);
          }
          const timestamp = Math.round(captureTime * 1e6);
          const frame = new VideoFrame(video, {timestamp});
          this.positions.set(timestamp, mediaTime);
          this.encoder.encode(frame, {keyFrame:this.count++ % 30 === 0});
          frame.close();
          this.ticket = video.requestVideoFrameCallback(next);
        } catch (e) { hooks.error(e.message); }
      };
      // The current image was already presented before we started observing playback.
      submit(video.currentTime, ctx.getOutputTimestamp().contextTime);
    }

    draw(audioTime, displayTime) {
      // Decode ahead on the audio clock. Only the final selection among
      // decoded frames depends on the screen refresh time.
      while (this.packets.length && this.packets[0].timestamp <= audioTime + 160000) {
        const packet = this.packets.shift();
        this.bytes -= packet.byteLength;
        this.decoder.decode(packet);
      }
      let frame;
      while (this.frames.length && this.frames[0].timestamp <= displayTime) {
        frame?.close();
        frame = this.frames.shift();
      }
      if (!frame) return;
      const {canvas} = this.player.view;
      this.player.g.drawImage(frame, 0, 0, canvas.width, canvas.height);
      this.player.watched = this.positions.get(frame.timestamp);
      for (const stamp of this.positions.keys()) {
        if (stamp > frame.timestamp) break;
        this.positions.delete(stamp);
      }
      frame.close();
    }

    close() {
      if (this.ticket !== undefined) this.player.video.cancelVideoFrameCallback(this.ticket);
      this.stream?.getTracks().forEach(track => track.stop());
      if (this.tap) {
        this.tap.port.onmessage = null;
        this.tap.port.close();
        this.tap.disconnect();
        this.delay.disconnect();
        this.source.disconnect();
      }
      if (this.encoder?.state === 'configured') this.encoder.close();
      if (this.decoder?.state === 'configured') this.decoder.close();
      this.frames.forEach(frame => frame.close());
    }
  }

  class Player {
    constructor(video, options, hooks) {
      this.video = video;
      this.src = video.currentSrc;
      this.options = options;
      this.hooks = hooks;
      this.watched = video.currentTime;
      this.original = {muted:video.muted, volume:video.volume, loop:video.loop};
      // A silent source stays silent. Only an explicit unmute uses this level.
      this.lastVolume = video.volume || .5;
      this.paused = false;
      this.waiting = false;
      this.cues = [];
      this.events = new AbortController();
    }

    async start() {
      const {video, hooks} = this;
      this.view = ScreenLingoView(video, {
        toggle:() => this.toggle(), stop:hooks.stop,
        seek:seconds => { video.currentTime = seconds; },
        mute:() => this.sound(this.muted ? this.lastVolume : 0),
        volume:value => this.sound(value)
      });
      this.g = this.view.canvas.getContext('2d', {alpha:false});
      this.view.position(this.watched);
      this.view.state('正在准备同页播放器…');
      this.view.paused(false);
      this.ctx = new AudioContext({sampleRate:48000, latencyHint:'interactive'});
      await this.ctx.suspend();
      if (this.stopped) return;
      await this.ctx.audioWorklet.addModule(chrome.runtime.getURL('pcm-worklet.js'));
      if (this.stopped) return;
      this.gain = this.ctx.createGain();
      this.gain.connect(this.ctx.destination);
      this.sound(this.original.muted ? 0 : this.original.volume);
      video.muted = true;
      video.loop = false;
      const event = (name, fn) => video.addEventListener(name, fn, {signal:this.events.signal});
      event('volumechange', () => {
        if (!video.muted) {
          this.sound(video.volume);
          video.muted = true;
        }
      });
      event('seeking', () => this.reset());
      event('seeked', () => hooks.reset());
      event('ended', () => {
        if (this.buffer) this.endedAt = this.ctx.currentTime;
      });
      event('ratechange', () => {
        if (video.playbackRate !== 1) hooks.error('同页听写目前只支持 1 倍速，已恢复原播放器。');
      });
      document.addEventListener('visibilitychange', () => {
        if (document.hidden && !this.paused && this.buffer?.tap) this.pause();
      }, {signal:this.events.signal});
      this.paint();
      await this.prepare();
    }

    sound(volume) {
      this.muted = volume === 0;
      if (!this.muted) this.lastVolume = volume;
      this.gain.gain.value = volume;
      this.view.sound(this.muted, volume);
    }

    async prepare() {
      const buffer = this.buffer = new Buffer(this);
      this.view.state('正在准备同页播放器…');
      await buffer.prime();
      if (this.buffer !== buffer) return;
      this.coveredUntil = this.ctx.currentTime * 1000;
      buffer.connect();
      if (this.paused) this.view.state('已暂停，点击继续');
      else await this.resume();
    }

    // Both the browser's seek controls and the delayed progress slider reach here.
    reset() {
      this.video.pause();
      this.ctx.suspend();
      this.buffer?.close();
      this.buffer = null;
      this.endedAt = this.draining = null;
      this.started = false;
      this.waiting = false;
      this.view.wait('');
      this.cues.length = 0;
      this.view.caption([]);
      this.view.state('正在定位…');
      this.watched = this.video.currentTime;
      this.view.position(this.watched);
      this.g.clearRect(0, 0, this.view.canvas.width, this.view.canvas.height);
    }

    ready() {
      this.prepare().catch(e => { if (!this.stopped) this.hooks.error(e.message); });
    }

    pause() {
      this.paused = true;
      this.video.pause();
      this.ctx.suspend();
      this.view.paused(true);
      this.view.wait('');
      this.hooks.status('同页听写已暂停。');
    }

    // Coverage advances only after the host has delivered the translation or
    // confirmed silence. Keep user pause separate from an automatic wait.
    coverage(throughMs) {
      this.coveredUntil = throughMs;
      if (this.waiting && !this.paused && this.aheadMs() >= 180) {
        this.resume().catch(e => this.hooks.error(e.message));
      }
    }

    aheadMs() {
      // The render head reaches the speakers after the device's own output queue.
      return this.coveredUntil - (this.ctx.currentTime * 1000 - this.options.delayMs);
    }

    waitForTranslation() {
      this.waiting = true;
      this.video.pause();
      this.ctx.suspend();
      this.view.wait('等待字幕 · 就绪后继续');
      this.hooks.status('等待字幕，音画已一起暂停。');
    }

    async resume() {
      this.paused = false;
      this.view.paused(false);
      if (this.waiting && this.aheadMs() < 180) {
        this.view.wait('等待字幕 · 就绪后继续');
        this.hooks.status('等待字幕，音画已一起暂停。');
        return;
      }
      this.waiting = false;
      this.view.wait('');
      // Browsers may need a gesture inside the actual page after a long model warm-up.
      const running = this.ctx.resume();
      if (this.ctx.state === 'suspended' && !navigator.userActivation.hasBeenActive) {
        this.view.state('点击此处开始同页播放');
        this.paused = true;
        this.view.paused(true);
        this.hooks.status('请在视频上点击开始播放。');
        return;
      }
      await running;
      if (this.stopped || this.paused) return;
      if (this.endedAt == null) await this.video.play();
      this.hooks.status(this.started ? '同页听写中' : `正在缓冲约 ${this.options.delayMs / 1000} 秒音画…`);
    }

    toggle() {
      if (!this.buffer?.tap) return;
      if (!this.paused) this.pause();
      else this.resume().catch(e => this.hooks.error(e.message));
    }

    // All times from the host are 16 kHz sample-clock milliseconds, not wall time.
    addCue(cue) { this.cues.push(cue); }
    setDisplay(settings) {
      Object.assign(this.options, settings);
      this.showCue();
    }

    showCue() {
      const {hidden, display, offsetMs} = this.options;
      const now = this.target * 1000 - offsetMs;
      // A cue may include 150 ms of trailing audio context. Show the next line
      // on its own onset when the two display intervals overlap.
      while (this.cues.length && (this.cues[0].endMs <= now ||
             (this.cues.length > 1 && this.cues[1].startMs <= now))) this.cues.shift();
      const cue = this.cues[0];
      const lines = [];
      if (!hidden && cue && cue.startMs <= now) {
        // One translation stays visible across the original timed fragments, including short pauses.
        if (display !== 'translated') {
          const part = cue.parts ? cue.parts.findLast(p => p.startMs <= now) : cue;
          if (part && now < part.endMs) lines.push(part.text);
        }
        if (display !== 'original' && !lines.includes(cue.translation)) lines.push(cue.translation);
      }
      this.view.caption(lines);
    }

    paint(frameTime) {
      this.animation = requestAnimationFrame(time => this.paint(time));
      this.view.layout();
      const b = this.buffer;
      if (!b?.tap || this.paused || this.waiting || this.ctx.state !== 'running') return;
      // Freeze before the next unprocessed syllable reaches the audio device.
      if (this.options.waitForCaptions && this.aheadMs() < 60) {
        this.waitForTranslation();
        return;
      }
      const {contextTime:clock, performanceTime} = this.ctx.getOutputTimestamp();
      const target = this.target = clock - this.options.delayMs / 1000;
      const displayTime = target + presentationOffset(frameTime, performanceTime);
      b.draw(Math.round(target * 1e6), Math.round(displayTime * 1e6));
      if (target < b.start) {
        this.view.state('缓冲音画 · ' + Math.ceil(b.start - target) + ' 秒');
      } else if (!this.started) {
        this.started = true;
        this.view.state('');
        this.hooks.status(`同页听写中 · 音画同步延迟 ${this.options.delayMs / 1000} 秒`);
      }
      this.view.position(this.watched);
      this.showCue();
      if (this.endedAt != null) {
        // Let the captured track deliver its final packets before requesting the last phrase.
        if (!this.draining && clock >= this.endedAt + .2) {
          b.tap.port.postMessage('flush');
          this.draining = true;
        }
        if (target >= this.endedAt + .25) {
          this.finished = true;
          this.hooks.ended();
        }
      }
    }

    async stop() {
      this.stopped = true;
      this.events.abort();
      cancelAnimationFrame(this.animation);
      const {video, original} = this;
      this.buffer?.close();
      this.buffer = null;
      this.gain?.disconnect();
      this.view?.close();
      const sameSource = video.isConnected && video.currentSrc === this.src;
      // Stop a detached source before restoring its sound. A new episode on
      // a connected element owns its own play/pause state and position.
      if (!video.isConnected || sameSource) video.pause();
      // Reapplying listening settings starts at the visible position. Wait for
      // that frame before the next session checks readyState and captures it.
      let restored;
      if (sameSource && !this.finished) {
        restored = new Promise(resolve => video.addEventListener('seeked', resolve, {once:true}));
        video.currentTime = this.watched;
      }
      Object.assign(video, original);
      if (this.ctx) await this.ctx.close();
      if (restored) await restored;
      if (sameSource && !this.finished && this.options.wasPlaying && !this.paused) await video.play();
    }
  }

  globalThis.ScreenLingoLive = {create:(video, options, hooks) => new Player(video, options, hooks)};
})();
