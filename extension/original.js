'use strict';

// MP4 mode leaves the original video, audio, playback rate and controls in charge.
// Only the chosen audio track is decoded ahead of play for speech recognition.
(() => {
  const RATE = 16000;
  const BLOCK = 2048;
  const WINDOW = BLOCK * 16;  // 2.048 s per offline render
  // Leave three media windows for a spoken phrase. Reserve the next
  // three in playback time, so a faster video still leaves time to translate.
  const PHRASE = WINDOW * 3;
  const TRANSLATION = WINDOW * 3;

  // Native video fullscreen sits above the document, including fixed elements.
  // A manual popover puts the current notice and its buttons in that same top layer.
  function mountNotice(video, host) {
    document.documentElement.append(host);
    // In Chromium native video fullscreen still delivers the pointer to the
    // video under the visible popover. Only its on-screen controls own clicks.
    const activate = event => {
      for (const button of host.shadowRoot.querySelectorAll('button')) {
        const r = button.getBoundingClientRect();
        if (r.left <= event.clientX && event.clientX < r.right &&
            r.top <= event.clientY && event.clientY < r.bottom) {
          event.preventDefault();
          event.stopPropagation();
          button.click();
          return;
        }
      }
    };
    const place = () => {
      if (document.fullscreenElement?.contains(video)) {
        host.popover = 'manual';
        host.showPopover();
        video.addEventListener('click', activate, true);
      } else {
        host.removeAttribute('popover');
        video.removeEventListener('click', activate, true);
      }
    };
    place();
    document.addEventListener('fullscreenchange', place);
    return () => {
      document.removeEventListener('fullscreenchange', place);
      video.removeEventListener('click', activate, true);
      host.remove();
    };
  }

  function progress(video, toggle, stop) {
    const host = document.createElement('div');
    host.id = 'screenlingo-mp4';
    const root = host.attachShadow({mode:'open'});
    root.innerHTML = `
      <style>
        :host {
          all: initial; position: fixed; z-index: 2147483646; display: flex;
          justify-content: center; pointer-events: none; container-type: inline-size; color-scheme: dark;
          font: 500 13px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei UI", sans-serif;
          color: #f4f4f5;
        }
        :host([hidden]) { display: none; }
        div {
          display: flex; align-items: center; gap: 6px; padding: 5px 6px 5px 12px;
          max-width: calc(100% - 32px); pointer-events: auto;
          border: 1px solid rgba(255, 255, 255, .12); border-radius: 7px; backdrop-filter: blur(12px);
          background: rgba(15, 15, 18, .86); box-shadow: 0 6px 20px rgba(0, 0, 0, .38);
        }
        span { margin-right: 4px; font-variant-numeric: tabular-nums; }
        button {
          flex: none; font: inherit; font-size: 12px; font-weight: 500; cursor: pointer;
          padding: 4px 10px; border-radius: 5px;
          background: rgba(255, 255, 255, .1); border: 1px solid rgba(255, 255, 255, .1); color: #e4e4e7;
        }
        #sl-pause { color: #09090b; background: #ffffff; border-color: #ffffff; font-weight: 600; }
        #sl-pause:hover { background: #e4e4e7; border-color: #e4e4e7; }
        #sl-stop:hover { color: #fca5a5; background: rgba(239, 68, 68, .2); border-color: rgba(239, 68, 68, .35); }
        button:focus-visible { outline: 2px solid #ffffff; outline-offset: 1px; }
        @container (max-width: 400px) {
          div { padding: 4px 5px 4px 9px; font-size: 12px; border-radius: 6px; }
          button { padding: 3px 8px; font-size: 11.5px; }
        }
      </style>
      <div>
        <span id="sl-status" role="status"></span>
        <button id="sl-pause" type="button">暂停</button>
        <button id="sl-stop" type="button">停止</button>
      </div>`;
    const label = root.querySelector('#sl-status');
    const button = root.querySelector('#sl-pause');
    button.onclick = toggle;
    root.querySelector('#sl-stop').onclick = stop;
    const close = mountNotice(video, host);
    return {
      show(text, autoplay) {
        host.hidden = !text;
        if (!text) return;
        const r = video.getBoundingClientRect();
        host.style.cssText = 'left:' + r.left + 'px;top:' + (r.top + 12) + 'px;width:' + r.width + 'px';
        if (label.textContent !== text) label.textContent = text;
        const action = autoplay ? '暂停' : '继续';
        if (button.textContent !== action) button.textContent = action;
      },
      close
    };
  }

  // Independent resampling on the source timeline preserves initial silence,
  // AAC presentation timestamps and gaps. No samples reach the speakers here.
  async function samples(sink, begin, end) {
    const ctx = new OfflineAudioContext(1, end - begin, RATE);
    const left = begin / RATE;
    for await (const {buffer, timestamp} of sink.buffers(left, end / RATE)) {
      const node = ctx.createBufferSource();
      node.buffer = buffer;
      node.connect(ctx.destination);
      node.start(Math.max(0, timestamp - left), Math.max(0, left - timestamp));
    }
    const data = (await ctx.startRendering()).getChannelData(0);
    const pcm = new Int16Array(data.length);
    for (let i = 0; i < data.length; i++) {
      pcm[i] = Math.round(Math.max(-1, Math.min(1, data[i])) * 32767);
    }
    return pcm;
  }

  const escape = text => text.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');

  class Original {
    constructor(video, options, hooks) {
      this.video = video;
      this.options = options;
      this.hooks = hooks;
      this.track = options.track;
      this.lines = [];
      this.events = new AbortController();
      this.autoplay = options.autoplay ?? true;
      this.gate = 'loading';
      this.coveredUntil = 0;
      this.origin = video.currentTime;
    }

    async start() {
      const {video, hooks} = this;
      this.view = progress(video, () => {
        this.autoplay = !this.autoplay;
        if (!this.gate && this.autoplay) this.play();
      }, hooks.stop);
      this.view.show('正在读取 MP4 音轨…', this.autoplay);
      const on = (name, fn) => video.addEventListener(name, fn, {signal:this.events.signal});
      on('play', () => {
        if (this.gate) {
          this.autoplay = true;
          video.pause();
        } else {
          this.view.show('');
        }
      });
      on('ended', hooks.ended);
      const {Input, MP4, AudioBufferSink, UrlSource} = globalThis.Mediabunny;
      this.input = new Input({
        formats:[MP4],
        source:new UrlSource(video.currentSrc, {
          // Keep the current read plus the library's sequential prefetch.
          // An 8 MiB cache re-fetched earlier ranges on the 30-minute MP4.
          maxCacheSize:24 * 1024 * 1024, parallelism:1, getRetryDelay:() => null
        })
      });
      const track = await this.input.getPrimaryAudioTrack();
      if (!track || !await track.canDecode()) throw new Error('此 MP4 没有可解码的音轨，请导入字幕。');
      this.sink = new AudioBufferSink(track);
      if (this.stopped) return;
      // Before the sink exists no audio has been sent. Start at the latest settled position.
      on('seeking', () => this.reset());
      on('seeked', () => hooks.reset());
      this.tick();
      if (!video.seeking) this.ready();
    }

    get wantsPlayback() {
      return this.gate ? this.autoplay : !this.video.paused;
    }

    reset() {
      this.autoplay = this.wantsPlayback;
      this.video.pause();
      this.run = null;
      this.gate = 'seeking';
      this.lines.length = 0;
      for (const cue of Array.from(this.track.cues)) this.track.removeCue(cue);
      this.view.show('正在定位音轨…', this.autoplay);
    }

    ready() {
      this.origin = this.video.currentTime;
      this.coveredUntil = this.origin * 1000;
      this.gate = 'startup';
      this.releaseAt = performance.now() + this.options.delayMs;
      this.run = {next:Math.round(this.origin * RATE), end:Math.round(this.video.duration * RATE)};
      this.hooks.status('正在准备原片字幕 · 约 5 秒');
      this.pump(this.run);
    }

    canRead(run) {
      const {currentTime, playbackRate} = this.video;
      const ahead = PHRASE + TRANSLATION * Math.max(1, playbackRate);
      return run.next < run.end && run.next + WINDOW <= currentTime * RATE + ahead + 1;
    }

    async pump(run) {
      run.busy = true;
      try {
        while (this.run === run && this.canRead(run)) {
          const end = Math.min(run.next + WINDOW, run.end);
          const pcm = await samples(this.sink, run.next, end);
          if (this.run !== run) return;
          for (let offset = 0; offset < pcm.length; offset += BLOCK) {
            const bytes = new Uint8Array(pcm.buffer, offset * 2, Math.min(BLOCK, pcm.length-offset) * 2);
            this.hooks.audio({startSample:run.next + offset, pcm:btoa(String.fromCharCode(...bytes))});
          }
          run.next = end;
        }
        if (run.next === run.end) this.hooks.flush();
      } catch (error) {
        if (this.run === run) this.hooks.error('读取 MP4 音轨失败 · ' + error.message);
      } finally {
        run.busy = false;
      }
    }

    coverage(ms) {
      if (this.run) this.coveredUntil = ms;
    }

    play() {
      this.view.show('');
      this.hooks.status('正在原片听写 · 跟随原播放器倍速');
      this.video.play().catch(error => {
        if (error.name === 'NotAllowedError') {
          this.autoplay = false;
          this.view.show('浏览器需要点击后播放', false);
        } else if (this.run && !this.gate) this.hooks.error(error.message);
      });
    }

    tick() {
      this.animation = requestAnimationFrame(() => this.tick());
      const {run, video} = this;
      if (!run) return;
      if (!run.busy && this.canRead(run)) {
        this.pump(run);
      }
      const ahead = this.coveredUntil - video.currentTime * 1000;
      if (this.gate === 'startup') {
        const remaining = this.releaseAt - performance.now();
        if (remaining > 0) {
          this.view.show('准备原片字幕 · ' + Math.ceil(remaining/1000) + ' 秒', this.autoplay);
          return;
        }
      }
      // Keep the opt-in pause and resume margins in wall time. The reader
      // and native cues stay in media time, even across playback rate changes.
      if (!this.gate && !video.paused && this.options.waitForCaptions && ahead < 60 * video.playbackRate) {
        this.autoplay = true;
        this.gate = 'waiting';
        video.pause();
        this.hooks.status('等待字幕，原播放器已暂停。');
      }
      if (!this.gate) return;
      if (this.options.waitForCaptions && ahead < 180 * video.playbackRate) {
        this.gate = 'waiting';
        this.view.show('等待字幕 · 就绪后继续', this.autoplay);
        return;
      }
      this.gate = '';
      if (this.autoplay) this.play();
      else {
        this.view.show('');
        this.hooks.status('原片已暂停，点击视频继续。');
      }
    }

    addCue(line) {
      if (!this.run) return;
      this.lines.push(line);
      this.write(line);
    }

    write(line) {
      const {display, offsetMs} = this.options;
      const end = (line.endMs + offsetMs) / 1000;
      if (end <= 0) return;
      const rows = [];
      if (display !== 'translated') rows.push(line.text);
      if (display !== 'original' && !rows.includes(line.translation)) rows.push(line.translation);
      const start = Math.max(0, (line.startMs + offsetMs) / 1000);
      this.track.addCue(new VTTCue(start, end, escape(rows.join('\n'))));
    }

    setDisplay(settings) {
      const rewrite = settings.display !== this.options.display || settings.offsetMs !== this.options.offsetMs;
      Object.assign(this.options,settings);
      this.track.mode = settings.hidden ? 'hidden' : 'showing';
      if (rewrite) {
        for (const cue of Array.from(this.track.cues)) this.track.removeCue(cue);
        this.lines.forEach(line => this.write(line));
      }
    }

    async stop(resume = this.options.wasPlaying) {
      this.stopped = true;
      this.events.abort();
      cancelAnimationFrame(this.animation);
      this.run = null;
      this.input?.dispose();
      this.view?.close();
      if (resume && this.gate && this.autoplay) await this.video.play();
    }
  }
  globalThis.ScreenLingoOriginal = {mountNotice, create:(video, options, hooks) => new Original(video,options,hooks)};
})();
