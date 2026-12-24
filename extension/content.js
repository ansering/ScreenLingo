'use strict';

(() => {
  if (globalThis.ScreenLingoAttached) return;
  globalThis.ScreenLingoAttached = true;

  /** @typedef {{text:string,startMs:number,endMs:number}} Line */
  /** @typedef {{name:string,cues:Line[]}} Imported */
  /** @typedef {{video:number,source:string,sourceLang:string,targetLang:string,
   * display:'both'|'original'|'translated',offsetMs:number,domain:string,terms:string,provider:string,localModel?:string,
   * waitForCaptions?:boolean,sentenceTranslation?:boolean,speechModel?:'small'|'kotoba'|'parakeet',softSpeech?:boolean,
   * sentenceSeconds?:number|null,quickSeconds?:number|null,delayMs?:number}} Settings */

  /** @type {WeakMap<HTMLVideoElement, TextTrack>} */
  const outputTracks = new WeakMap();
  // 网页增删其他语言的轨道会改变 textTracks 下标，弹窗始终按轨道对象选取。
  const trackSources = new WeakMap();
  let nextTrackId = 0;
  const panels = new Set();
  /** @type {Session|null} */
  let current = null;
  let notice = {message: '', error: false};
  let dismissError;
  let switching;

  const language = tag => tag.toLowerCase().split('-')[0];

  function tracks(video) {
    return Array.from(video.textTracks).flatMap((track, index) => {
      if (!['subtitles', 'captions'].includes(track.kind) || track === outputTracks.get(video)) return [];
      const label = [track.label, track.language].filter(Boolean).join(' · ') || '字幕轨 ' + (index + 1);
      if (!trackSources.has(track)) trackSources.set(track, 'track:' + nextTrackId++);
      return [{track, source:trackSources.get(track), label}];
    });
  }

  function bestVideo(videos) {
    let best = -1, score = -1;
    videos.forEach((video, i) => {
      const rect = video.getBoundingClientRect();
      const area = rect.width * rect.height;
      const playing = !video.paused && !video.ended;
      const value = (playing ? 1e9 : 0) + area;
      if (value > score) { best = i; score = value; }
    });
    return best;
  }

  function state() {
    const activeProvider = current && current.settings.display !== 'original' &&
      current.sourceLang !== language(current.settings.targetLang) ? current.settings.provider : '';
    return {...notice, active: Boolean(current), activeProvider, hidden: Boolean(current?.hidden),
      editable: Boolean(current?.lines?.length)};
  }

  function notify(message, error = false) {
    notice = {message, error};
    for (const panel of panels) panel.postMessage({type: 'status', ...state()});
  }

  // The toolbar normally closes before the first network response arrives.
  function showApiError(video, message) {
    const host = document.createElement('div');
    host.id = 'screenlingo-api-error';
    const root = host.attachShadow({mode:'open'});
    const style = document.createElement('style');
    style.textContent = ':host{all:initial;position:fixed;inset:16px 0 auto;z-index:2147483647;' +
      'box-sizing:border-box;margin:auto;width:fit-content;max-width:min(90vw,460px);pointer-events:none;' +
      'font:500 13px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei UI",sans-serif;' +
      'color:#fecaca;background:rgba(24,14,16,.92);border:1px solid rgba(248,113,113,.35);' +
      'backdrop-filter:blur(10px);padding:9px 14px;border-radius:7px;box-shadow:0 8px 24px rgba(0,0,0,.38)}';
    const alert = document.createElement('span');
    alert.setAttribute('role', 'alert');
    alert.textContent = 'ScreenLingo 已停止字幕。' + message;
    root.append(style, alert);
    const remove = ScreenLingoOriginal.mountNotice(video, host);
    dismissError = () => {
      clearTimeout(timer);
      remove();
      dismissError = null;
    };
    const timer = setTimeout(dismissError, 8000);
  }

  function scan(panel) {
    const videos = Array.from(document.querySelectorAll('video'));
    const selected = current ? videos.indexOf(current.video) : bestVideo(videos);
    const list = videos.map((video, i) => {
      const info = [video.paused ? '暂停' : '播放中'];
      if (video.videoWidth) info.push(video.videoWidth + ' × ' + video.videoHeight);
      if (Number.isFinite(video.duration)) {
        info.push(Math.floor(video.duration / 60) + '分' + Math.floor(video.duration % 60) + '秒');
      }
      return {
        title: '视频 ' + (i + 1) + ' · ' + info.join(' · '),
        tracks: tracks(video).map(({source, label, track}) => ({source, label, lang:language(track.language)})),
        filename: current?.video === video ? current.file?.name : ''
      };
    });
    const settings = current && {...current.settings, video: selected};
    const message = notice.message || (!videos.length ? '当前页面没有视频，加载完成后可重新扫描。' :
      list[selected].tracks.length ? '已发现字幕，开启后将使用播放器的时间轴。' : '未发现字幕，请导入文件或手动选择听写方式。');
    panel.postMessage({type:'snapshot', ...state(), message, selected, settings, videos:list});
    return videos;
  }

  /** @param {HTMLVideoElement} video @param {Settings} settings */
  function chooseTrack(video, settings) {
    const all = tracks(video);
    if (settings.source !== 'auto') return all.find(t => settings.source === t.source);
    const inLanguage = lang =>
      (lang === 'zh-Hans' && all.find(t => t.track.language.toLowerCase() === 'zh-hans')) ||
      all.find(t => language(t.track.language) === language(lang));
    return (settings.display !== 'original' && inLanguage(settings.targetLang)) ||
      inLanguage(settings.sourceLang) || all.find(t => t.track.mode === 'showing') || all[0];
  }

  // HTML <track> 在 disabled 时通常还未下载。hidden 触发标准加载，不让原文重复显示。
  async function readTrack(video, track, signal) {
    const element = Array.from(video.querySelectorAll('track')).find(el => el.track === track);
    track.mode = 'hidden';
    if (element && element.readyState < HTMLTrackElement.LOADED) {
      await new Promise(resolve => {
        element.addEventListener('load', resolve, {once:true, signal});
        element.addEventListener('error', resolve, {once:true, signal});
        signal.addEventListener('abort', resolve, {once:true});
      });
    }
    if (signal.aborted) return;
    if (element?.readyState === HTMLTrackElement.ERROR) throw new Error('网页字幕加载失败，请检查字幕权限或导入文件。');
    if (element && !track.cues.length) throw new Error('轨道没有可读取的字幕，请选择其他轨道或导入文件。');
  }

  function clearTrack(track) {
    track.mode = 'hidden';
    for (const cue of Array.from(track.cues)) track.removeCue(cue);
    track.mode = 'disabled';
  }

  function checkMedia(video, source) {
    if (!video.currentSrc || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
      throw new Error('请先加载视频并播放到要听写的位置。');
    }
    if (!Number.isFinite(video.duration)) throw new Error('听写目前支持可定位的点播视频。');
    if (source === 'live' && video.playbackRate !== 1) {
      throw new Error('当前音画听写目前支持 1 倍速，请切回原速或选择原片听写。');
    }
    const media = new URL(video.currentSrc);
    if (!/^https?:$/.test(location.protocol) || !isSecureContext || video.mediaKeys ||
        (media.origin !== location.origin && video.crossOrigin === null)) {
      throw new Error(source === 'mp4' ? '此视频不支持 MP4 原片听写，请选择授权的 MP4 直链或导入字幕。' :
        '此视频不支持同页听写，请使用获准访问的 HTTPS 视频或导入字幕。');
    }
    // 原片模式由浏览器直接读取 MP4 的音频数据，无需提取任何视频帧。
    if (source === 'mp4') return;
    // 核验播放器实际解码的帧，覆盖源地址经重定向跳转至无授权 CDN 的情况。
    const ctx = new OffscreenCanvas(1, 1).getContext('2d');
    ctx.drawImage(video, 0, 0, 1, 1);
    try {
      ctx.getImageData(0, 0, 1, 1);
    } catch {
      throw new Error('当前视频未授权读取音画，请改用字幕文件。');
    }
  }

  // 模型冷启动可能持续一两分钟。这里只放等待控件，不创建音频图、画布或媒体流。
  function showPreparation(video, cancel) {
    const host = document.createElement('div');
    host.id = 'screenlingo-preparing';
    const root = host.attachShadow({mode:'open'});
    function add(tag, id, parent = root) {
      const el = document.createElement(tag);
      el.id = id;
      parent.append(el);
      return el;
    }
    add('style', 'sl-css').textContent = `
      :host {
        all: initial; position: fixed; z-index: 2147483646; display: grid; place-items: center;
        overflow: hidden; container-type: size; color-scheme: dark;
        background: rgba(9, 9, 11, .52); color: #f4f4f5;
        font: 500 13px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei UI", sans-serif;
      }
      #sl-wait {
        box-sizing: border-box; width: min(90%, 310px); padding: 18px 18px 15px;
        display: grid; gap: 8px; justify-items: center; text-align: center;
        border: 1px solid rgba(255, 255, 255, .12); border-radius: 8px;
        background: rgba(18, 18, 22, .9);
        backdrop-filter: blur(14px); box-shadow: 0 12px 36px rgba(0, 0, 0, .45);
      }
      #sl-brand {
        color: #a1a1aa; font-size: 11.5px; font-weight: 600; letter-spacing: .3px;
      }
      #sl-stage { font-size: clamp(13px, 2cqw, 15px); font-weight: 600; overflow-wrap: anywhere; }
      progress {
        appearance: none; display: block; width: min(76%, 180px); height: 3px; margin: 2px 0;
      }
      progress::-webkit-progress-bar {
        border-radius: 3px;
        background: linear-gradient(90deg, rgba(255,255,255,.15) 20%, #ffffff 50%, rgba(255,255,255,.15) 80%);
        background-size: 240% 100%; animation: sweep 1.4s ease-in-out infinite;
      }
      @keyframes sweep { from { background-position: 100% 0; } to { background-position: 0 0; } }
      @media (prefers-reduced-motion: reduce) {
        progress::-webkit-progress-bar { animation: none; background-position: 50% 0; }
      }
      time { font-size: 12px; color: #a1a1aa; font-variant-numeric: tabular-nums; }
      button {
        font: inherit; font-size: 12px; font-weight: 500; color: #e4e4e7;
        border: 1px solid rgba(255, 255, 255, .16); background: rgba(255, 255, 255, .08);
        padding: 5px 14px; border-radius: 6px; cursor: pointer; margin-top: 2px;
      }
      button:hover, button:focus-visible { background: rgba(255, 255, 255, .16); color: #ffffff; }
      @container (max-height: 245px) {
        #sl-brand { display: none; }
        #sl-wait { padding: 10px 12px; gap: 5px; border-radius: 7px; }
      }
      @container (max-height: 160px) {
        progress, time { display: none; }
        button { padding-block: 3px; }
        #sl-wait { padding: 7px; }
      }
      @container (max-height: 84px) { #sl-stage { display: none; } }
    `;
    const box = add('div', 'sl-wait');
    add('div', 'sl-brand', box).textContent = 'ScreenLingo';
    const stage = add('div', 'sl-stage', box);
    stage.setAttribute('role', 'status');
    stage.textContent = '正在准备本机听写模型…';
    add('progress', 'sl-progress', box).setAttribute('aria-label', '模型准备中');
    const elapsed = add('time', 'sl-elapsed', box);
    const button = add('button', 'sl-cancel', box);
    button.type = 'button';
    button.textContent = '取消听写';
    button.onclick = cancel;
    const removeNotice = ScreenLingoOriginal.mountNotice(video, host);

    const pause = () => video.pause();
    video.addEventListener('play', pause);
    const start = performance.now();
    let frame, lastRect, lastSecond;
    function layout() {
      const rect = video.getBoundingClientRect();
      const left = Math.max(0, rect.left), top = Math.max(0, rect.top);
      const width = Math.max(0, Math.min(innerWidth, rect.right) - left);
      const height = Math.max(0, Math.min(innerHeight, rect.bottom) - top);
      const css = 'left:' + left + 'px;top:' + top + 'px;width:' + width + 'px;height:' + height + 'px';
      if (css !== lastRect) host.style.cssText = lastRect = css;
      const seconds = Math.floor((performance.now() - start) / 1000);
      if (lastSecond !== seconds) {
        elapsed.textContent = '视频已暂停 · 已等待 ' + seconds + ' 秒';
        lastSecond = seconds;
      }
      frame = requestAnimationFrame(layout);
    }
    layout();
    return {
      status(message) { stage.textContent = message; },
      close() {
        cancelAnimationFrame(frame);
        video.removeEventListener('play', pause);
        removeNotice();
      }
    };
  }

  class Session {
    /** @param {HTMLVideoElement} video @param {Settings} settings @param {Imported} file */
    constructor(video, settings, file, previous) {
      this.video = video;
      this.settings = settings;
      this.file = file;
      this.mode = ['live', 'mp4'].includes(settings.source) ? 'live' : 'text';
      // 普通 HTTP 页面也可以读取文本轨，但该环境没有 randomUUID。
      this.sessionId = previous?.sessionId ?? crypto.getRandomValues(new Uint32Array(4)).join('-');
      this.epoch = previous ? previous.epoch + 1 : 0;
      this.cache = previous?.cache ?? new Map();
      this.corrections = previous?.corrections ?? new Map();
      this.nextJob = 0;
      this.sourceLang = settings.sourceLang;
      this.hidden = previous?.hidden ?? false;
      // 首次开启原片主动播放。重新应用设置时，保留播放器或等待面板上的播放选择。
      if (settings.source === 'mp4' && previous?.settings.source === 'mp4') {
        this.mp4Autoplay = previous.live?.wantsPlayback ?? previous.mp4Autoplay;
      }
      this.abort = new AbortController();
      this.originalModes = tracks(video).map(({track}) => [track, track.mode]);
      this.on = (name, fn) => video.addEventListener(name, fn, {signal: this.abort.signal});
    }

    async start() {
      const {video, settings} = this;
      const changed = () => {
        // emptied 发生时 currentSrc 可能仍是上一集。换源后由网页决定是否播放。
        this.wasPlaying = false;
        this.stop('视频已切换，请重新扫描。');
      };
      this.on('emptied', changed);
      this.on('loadstart', changed);
      this.observer = new MutationObserver(() => { if (!video.isConnected) changed(); });
      this.observer.observe(document, {childList:true, subtree:true});
      const picked = settings.source !== 'file' && this.mode === 'text' ? chooseTrack(video, settings) : null;
      for (const [track, mode] of this.originalModes) if (mode === 'showing') track.mode = 'hidden';

      if (this.mode === 'live') {
        checkMedia(video, settings.source);
        this.wasPlaying = !video.paused && !video.ended;
        video.pause();
        // 初次准备中取消时恢复原状。原片已经开播后，停止听写也应解除字幕等待造成的暂停。
        if (settings.source === 'mp4') this.on('playing', () => { this.wasPlaying = true; });
        this.preparing = showPreparation(video, () => this.stop('已取消听写。'));
        this.open();
        return;
      }

      if (!picked && !this.file) throw new Error('未发现可读字幕，请导入文件或手动选择听写方式。');
      const source = picked?.track || this.file;
      if (!this.corrections.has(source)) this.corrections.set(source, new Map());
      this.edits = this.corrections.get(source);
      if (this.file) {
        this.lines = this.file.cues.map(line => this.edited(line)).sort((a,b) => a.startMs - b.startMs);
        this.label = this.file.name;
      } else {
        this.label = picked.label;
        const lang = language(picked.track.language);
        // 轨道语言只决定当前任务，保留 settings.sourceLang 供选轨、文件与听写使用。
        if (['en','ja','zh'].includes(lang)) this.sourceLang = lang;
        notify('读取字幕 · ' + this.label);
        await readTrack(video, picked.track, this.abort.signal);
        if (current !== this) return;
        this.watchTrack(picked.track);
      }
      this.translate = settings.display !== 'original' && this.sourceLang !== language(settings.targetLang);
      if (picked && !this.translate && !settings.offsetMs && !this.edits.size) {
        this.track = picked.track;
        this.setVisibility();
        notify(this.lines.length ? '直接显示原轨 · ' + this.label : '等候网页追加字幕…');
        return;
      }

      const key = JSON.stringify([settings.provider, settings.localModel, this.sourceLang, settings.targetLang, settings.domain, settings.terms]);
      if (!this.cache.has(key)) this.cache.set(key, new Map());
      this.translations = this.cache.get(key);
      this.prepareOutput();
      if (!this.translate) {
        this.progress();
        return;
      }
      this.on('timeupdate', () => this.schedule());
      this.on('ratechange', () => this.schedule());
      this.on('seeking', () => {
        this.epoch++;
        this.ready = false;
        this.pending = null;
      });
      this.on('seeked', () => {
        if (this.port) this.open();
      });
      this.updateQueue();
    }

    edited(line) {
      const copy = {...line, original:line.text};
      copy.text = this.edits.get(this.lineKey(copy)) ?? copy.text;
      return copy;
    }

    // 在排队翻译的同一时间范围里核对网页改动。网页推迟下一句时，
    // 原定时刻的 activeCues 为空，此时也需要撤掉旧的显示时间。
    translationWindow() {
      const now = this.video.currentTime * 1000 - this.settings.offsetMs;
      return {now, horizon:now + Math.max(1, this.video.playbackRate) * 12000};
    }

    watchTrack(track) {
      let known = new Map();
      let first, last;
      const matches = (line, cue) => line && line.raw === cue.text &&
        line.startMs === Math.round(cue.startTime * 1000) && line.endMs === Math.round(cue.endTime * 1000);
      const changed = cue => cue.track !== track || !matches(known.get(cue), cue);
      const windowChanged = () => {
        const {now, horizon} = this.translationWindow();
        for (const line of this.lines) {
          if (line.startMs > horizon) break;
          if (line.endMs > now && changed(line.cue)) return true;
        }
        return Array.from(track.activeCues).some(changed);
      };
      const sync = () => {
        if (track.mode === 'disabled') return;
        const cues = track.cues;
        if (this.lines && known.size === cues.length && first === cues[0] &&
            last === cues[cues.length - 1] && !windowChanged()) return;
        first = cues[0];
        last = cues[cues.length - 1];
        const previous = known;
        known = new Map();
        for (const cue of Array.from(cues)) {
          let line = previous.get(cue);
          if (matches(line, cue)) previous.delete(cue);
          else {
            line = this.edited({cue, raw:cue.text, startMs:Math.round(cue.startTime * 1000),
              endMs:Math.round(cue.endTime * 1000), text:cue.getCueAsHTML().textContent.trim()});
            if (line.text && line.endMs > line.startMs && this.rendered) this.draw(line);
          }
          known.set(cue, line);
        }
        for (const line of previous.values()) {
          if (this.priority === line) this.priority = null;
          if (this.rendered?.has(line)) {
            this.track.removeCue(this.rendered.get(line));
            this.rendered.delete(line);
          }
        }
        const initial = !this.lines;
        this.lines = [...known.values()].filter(line => line.text && line.endMs > line.startMs);
        if (!initial) this.updateQueue();
      };
      const {signal} = this.abort;
      sync();
      track.addEventListener('cuechange', sync, {signal});
      this.on('timeupdate', sync);
      this.video.textTracks.addEventListener('removetrack', event => {
        if (event.track === track) this.stop('网页已移除字幕轨，请重新扫描。');
      }, {signal});
    }

    updateQueue() {
      if (this.translate && !this.port && this.lines.some(c => !this.translations.has(c.text))) {
        this.open();
      } else {
        this.progress();
        if (this.translate) this.schedule();
      }
    }

    useOutputTrack() {
      this.track = outputTracks.get(this.video) || this.video.addTextTrack('subtitles', 'ScreenLingo');
      outputTracks.set(this.video, this.track);
      this.setVisibility();
      return this.track;
    }

    prepareOutput() {
      this.useOutputTrack();
      this.rendered = new Map();
      for (const line of this.lines) this.draw(line);
    }

    lineKey(line) {
      return JSON.stringify([line.startMs, line.endMs, line.original]);
    }

    inspect(index) {
      if (index === undefined) {
        const now = this.video.currentTime * 1000 - this.settings.offsetMs;
        index = this.lines.findIndex(line => line.endMs > now);
        if (index < 0) index = this.lines.length - 1;
      }
      index = Math.min(index, this.lines.length - 1);
      const {text, startMs} = this.lines[index];
      return {type: 'line', sessionId:this.sessionId, epoch:this.epoch,
        index, count:this.lines.length, text, startMs, key:this.lineKey(this.lines[index])};
    }

    correct({index, text, sessionId, epoch, key}) {
      if (sessionId !== this.sessionId || epoch !== this.epoch ||
          !this.lines[index] || this.lineKey(this.lines[index]) !== key) {
        notify('播放位置或字幕已切换，请重新选句。', true);
        return;
      }
      const line = this.lines[index];
      if (text === line.original) this.edits.delete(this.lineKey(line));
      else this.edits.set(this.lineKey(line), text);
      line.text = text;
      if (!this.rendered) {
        // 直接使用网页轨时，先建显示副本，原轨和用户文件保持不变。
        this.track.mode = 'hidden';
        this.prepareOutput();
      } else this.draw(line);
      if (this.translate && !this.translations.has(text)) {
        this.priority = line;
        if (!this.port) this.open();
        else this.schedule();
        notify('已修正第 ' + (index + 1) + ' 句，正在重新翻译…');
      } else notify('已修正第 ' + (index + 1) + ' 句，仅本次会话有效。');
    }

    draw(line) {
      const {display, offsetMs} = this.settings;
      const end = line.endMs + offsetMs;
      if (end <= 0) return;
      const translated = this.translate && this.translations.get(line.text);
      const values = [];
      if (!this.translate || display !== 'translated') values.push(line.text);
      if (translated && !values.includes(translated)) values.push(translated);
      if (!values.length) {
        if (this.rendered.has(line)) {
          this.track.removeCue(this.rendered.get(line));
          this.rendered.delete(line);
        }
        return;
      }
      const text = values.join('\n').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
      if (this.rendered.has(line)) this.rendered.get(line).text = text;
      else {
        const cue = new VTTCue(Math.max(0, line.startMs + offsetMs) / 1000, end / 1000, text);
        this.rendered.set(line, cue);
        this.track.addCue(cue);
      }
    }

    progress() {
      if (!this.lines.length) return notify('等候网页追加字幕…');
      if (!this.translate) return notify('显示原文 · ' + this.label + ' · ' + this.lines.length + ' 句');
      const done = this.lines.filter(line => this.translations.has(line.text)).length;
      notify('已翻译 ' + done + ' / ' + this.lines.length + ' 句 · ' + this.label);
    }

    schedule() {
      if (!this.ready || this.pending || this.video.seeking) return;
      const {now, horizon} = this.translationWindow();
      const line = this.priority || this.lines.find(c => c.endMs > now && c.startMs <= horizon &&
        !this.translations.has(c.text));
      this.priority = null;
      if (!line) return;
      const {text, startMs, endMs} = line;
      const jobId = String(++this.nextJob);
      this.pending = {jobId, text};
      this.send('translate', {jobId, text, startMs, endMs});
    }

    send(type, payload = {}) {
      this.port.postMessage({...payload, type, sessionId: this.sessionId, epoch: this.epoch});
    }

    open() {
      if (!this.port) {
        this.port = chrome.runtime.connect({name: 'sl-native'});
        this.port.onMessage.addListener(reply => {
          // Terminal errors end this port's session even during a seek.
          if (current !== this || reply.sessionId !== this.sessionId) return;
          if (reply.type !== 'error' && reply.epoch !== this.epoch) return;
          this.receive(reply).catch(error => this.stop(error.message, true));
        });
        this.port.onDisconnect.addListener(() => {
          const info = chrome.runtime.lastError?.message;
          this.port = null;
          this.stop(info || '本机任务已断开，已停止字幕。', true);
        });
      }
      this.ready = false;
      const {targetLang, domain, terms, provider, display} = this.settings;
      notify(this.mode === 'live' ? '正在准备本机听写…' :
        provider ? '正在连接本机助手，准备 API 翻译…' : '准备本机翻译，首次加载可能超过 1 分钟…');
      const options = {mode:this.mode, sourceLang:this.sourceLang, targetLang, domain, terms, provider};
      if (this.settings.localModel) options.localModel = this.settings.localModel;
      if (this.mode === 'live') {
        options.originalOnly = display === 'original';
        options.waitForCaptions = this.settings.waitForCaptions;
        options.audioSource = this.settings.source;
        if (this.settings.sentenceTranslation) {
          options.sentenceTranslation = true;
          options.delayMs = this.settings.delayMs;
        }
        if (this.settings.speechModel === 'kotoba') options.kotoba = true;
        if (this.settings.speechModel === 'parakeet') options.parakeet = true;
        if (this.settings.softSpeech) options.softSpeech = true;
      }
      this.send('open', options);
    }

    async receive(reply) {
      if (reply.type === 'error') {
        if (reply.apiError) showApiError(this.video, reply.message);
        return this.stop(reply.message, true);
      }
      if (reply.type === 'status') {
        this.preparing?.status(reply.message);
        notify(reply.message);
      }
      if (reply.type === 'coverage') this.live.coverage(reply.throughMs);
      if (reply.type === 'flushed') {
        this.live.coverage(Infinity);
        notify('末段听写已完成');
      }
      if (reply.type === 'ready') {
        this.ready = true;
        if (this.mode === 'text') {
          this.progress();
          this.schedule();
        } else if (this.live) {
          this.live.ready();
        } else {
          this.preparing.close();
          this.preparing = null;
          const {source, display, offsetMs, waitForCaptions, delayMs} = this.settings;
          const options = {delayMs, display, offsetMs, wasPlaying:this.wasPlaying,
            waitForCaptions, hidden:this.hidden};
          const original = source === 'mp4';
          const player = original ? globalThis.ScreenLingoOriginal : globalThis.ScreenLingoLive;
          if (original) {
            options.track = this.useOutputTrack();
            options.autoplay = this.mp4Autoplay;
          }
          this.live = player.create(this.video, options, {
            audio: data => { if (this.ready) this.send('audio', data); },
            flush: () => { if (this.ready) this.send('flush'); },
            reset: () => {
              if (current !== this) return;
              this.epoch++;
              this.open();
            },
            status: message => { if (current === this) notify(message); },
            error: message => this.stop(message, true),
            stop: () => this.stop('已停止听写。'),
            ended: () => this.stop('播放结束，已停止听写。')
          });
          await this.live.start();
          if (current === this) this.setVisibility();
        }
      }
      if (reply.type === 'cue') {
        if (this.mode === 'live') this.live.addCue(reply);
        else if (this.pending?.jobId === reply.jobId) {
          const {text} = this.pending;
          this.pending = null;
          this.translations.set(text, reply.translation);
          for (const line of this.lines) if (line.text === text) this.draw(line);
          this.progress();
          this.schedule();
        }
      }
    }

    setVisibility() {
      if (this.track) this.track.mode = this.hidden ? 'hidden' : 'showing';
      const {display, offsetMs} = this.settings;
      this.live?.setDisplay({display, hidden:this.hidden, offsetMs});
    }

    async stop(message, error = false) {
      if (current !== this) return;
      current = null;
      this.ready = false;
      this.preparing?.close();
      this.observer.disconnect();
      this.abort.abort();
      if (this.track && this.track === outputTracks.get(this.video)) clearTrack(this.track);
      if (this.port) {
        this.send('stop');
        this.port.disconnect();
      }
      for (const [track, mode] of this.originalModes) if (track.mode !== mode) track.mode = mode;
      if (message) notify(message, error);
      const resume = this.wasPlaying && this.video.isConnected;
      if (this.live) await this.live.stop(resume);
      else if (resume) await this.video.play();
    }
  }

  async function launch(video, settings, imported) {
    dismissError?.();
    if (!video?.isConnected) {
      notify('视频已更新，请重新扫描。', true);
      return;
    }
    const previous = current?.video === video ? current : null;
    const file = settings.source === 'file' ? (imported || previous?.file) : null;
    if (settings.source === 'file' && !file) {
      notify('请重新选择字幕文件。', true);
      return;
    }
    if (previous?.mode === 'live' && previous.settings.source === settings.source &&
        (previous.settings.display === 'original') === (settings.display === 'original') &&
        ['sourceLang','targetLang','domain','terms','provider','localModel','waitForCaptions','sentenceTranslation','delayMs','speechModel','softSpeech']
          .every(k => previous.settings[k] === settings[k])) {
      previous.settings = settings;
      previous.setVisibility();
      notify('已应用听写设置。');
      return;
    }
    const begin = () => {
      const session = new Session(video, settings, file, previous);
      current = session;
      notify('正在准备字幕…');
      session.start().catch(error => session.stop(error.message, true));
    };
    // Restoring the original playhead can be asynchronous. While it finishes,
    // the last toolbar command decides what, if anything, should start.
    if (switching) {
      switching.next = begin;
      return;
    }
    if (!current) return begin();
    switching = {next:begin};
    await current.stop();
    const {next} = switching;
    switching = null;
    next?.();
  }

  function stopPlayback(message) {
    if (switching) {
      switching.next = null;
      notify(message);
    } else current?.stop(message);
  }

  chrome.runtime.onConnect.addListener(panel => {
    if (panel.name !== 'sl-popup' || panel.sender.id !== chrome.runtime.id ||
        panel.sender.url !== chrome.runtime.getURL('popup.html')) return;
    panels.add(panel);
    let videos = scan(panel);
    panel.onDisconnect.addListener(() => panels.delete(panel));
    panel.onMessage.addListener(({type, settings, file, index, line}) => {
      if (type === 'scan') {
        if (!current) notice = {message:'', error:false};
        videos = scan(panel);
      }
      if (type === 'start') launch(videos[settings.video], settings, file);
      if (type === 'inspect' && current?.lines?.length) panel.postMessage(current.inspect(index));
      if (type === 'correct' && current?.lines) current.correct(line);
      if (type === 'toggle' && current) {
        current.hidden = !current.hidden;
        current.setVisibility();
        notify(current.hidden ? '已隐藏字幕，任务继续运行。' : '已恢复字幕显示。');
      }
      if (type === 'stop') stopPlayback('已停止，已恢复网页字幕。');
    });
  });

  window.addEventListener('pagehide', () => stopPlayback('已离开网页，字幕已停止。'));
})();
