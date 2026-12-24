'use strict';

// Controls and captions are scoped to this player's shadow root.

globalThis.ScreenLingoView = function (video, actions, storage = chrome.storage.local) {
  const host = document.createElement('div');
  host.id = 'screenlingo-live';
  const root = host.attachShadow({mode: 'open'});
  const el = (tag, id, parent = root) => {
    const node = document.createElement(tag);
    node.id = 'sl-' + id;
    parent.append(node);
    return node;
  };
  el('style', 'css').textContent = `
    :host {
      all: initial; position: fixed; display: block; isolation: isolate; z-index: 2147483646;
      color: #f4f4f5; background: #09090b; overflow: hidden; container-type: size; color-scheme: dark;
      font: 500 13px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei UI", sans-serif;
    }
    :host(:fullscreen) { height: 100% !important; width: 100% !important; inset: 0 !important; }
    * { box-sizing: border-box; }
    canvas { width: 100%; height: 100%; display: block; object-fit: contain; background: #09090b; }
    #sl-caption {
      position: absolute; bottom: max(13%, 68px); inset-inline: 4%; text-align: center;
      font-weight: 600; line-height: 1.38; white-space: pre-line; text-wrap: balance; overflow-wrap: anywhere;
      font-size: calc(clamp(13px, 2.24cqw, 31px) * var(--sl-scale, 1));
      pointer-events: none; color: #ffffff; text-shadow: 0 1px 2px rgba(0,0,0,.9);
    }
    #sl-caption span {
      display: table; margin: 2px auto; border-radius: 4px;
      padding: .12em .48em; background: rgba(9, 9, 11, .76);
      backdrop-filter: blur(4px);
    }
    #sl-caption span:first-child:not(:last-child) { font-size: .8em; font-weight: 500; color: #d4d4d8; }
    #sl-caption span + span { color: #ffffff; }
    #sl-wait {
      position: absolute; top: 14px; left: 50%; transform: translateX(-50%);
      border-radius: 6px; background: rgba(15, 15, 18, .86); color: #f4f4f5;
      border: 1px solid rgba(255, 255, 255, .12); backdrop-filter: blur(10px);
      padding: 5px 12px; font-size: clamp(12px, 1.4cqw, 14px);
      box-shadow: 0 4px 16px rgba(0, 0, 0, .35); pointer-events: none; white-space: nowrap;
    }
    #sl-wait:empty, #sl-state:has(#sl-message:empty) { display: none; }
    #sl-state {
      position: absolute; inset: 0; display: grid; place-items: center;
      padding-bottom: min(12cqh, 32px);
      background: rgba(9, 9, 11, .45);
    }
    #sl-message {
      text-align: center; min-width: min(86%, 260px); padding: clamp(12px, 3.5cqh, 20px) 22px;
      background: rgba(18, 18, 22, .9); color: #f4f4f5;
      border: 1px solid rgba(255, 255, 255, .12); border-radius: 8px;
      backdrop-filter: blur(14px); box-shadow: 0 12px 36px rgba(0, 0, 0, .45);
      font-size: clamp(13px, 2cqw, 15px); font-weight: 500; font-variant-numeric: tabular-nums;
    }
    #sl-message::before {
      display: block; content: "ScreenLingo"; color: #a1a1aa;
      font-size: 11.5px; font-weight: 600; letter-spacing: .3px; margin-bottom: 5px;
    }
    #sl-controls {
      position: absolute; inset: auto 12px 12px; margin-inline: auto; max-width: 1280px;
      display: flex; align-items: center; gap: 6px; padding: 5px 8px;
      background: rgba(15, 15, 18, .84);
      backdrop-filter: blur(14px); border: 1px solid rgba(255, 255, 255, .11);
      box-shadow: 0 8px 24px rgba(0, 0, 0, .4);
      border-radius: 8px; transition: opacity .16s; opacity: 0;
    }
    :host(:hover) #sl-controls, :host(:focus-visible) #sl-controls, #sl-controls:has(:focus-visible),
    :host([data-paused]) #sl-controls,
    #sl-state:has(#sl-message:not(:empty)) ~ #sl-controls, #sl-wait:not(:empty) ~ #sl-controls { opacity: 1; }
    button {
      font: inherit; cursor: pointer; border: 0; background: transparent; color: #e4e4e7;
      display: grid; flex: none; place-items: center; border-radius: 5px;
      padding: 0; width: 30px; height: 30px; transition: background-color .12s, color .12s;
    }
    button:enabled:hover { color: #ffffff; background-color: rgba(255, 255, 255, .12); }
    button:enabled:active { background-color: rgba(255, 255, 255, .18); }
    :focus-visible { outline: 2px solid #ffffff; outline-offset: 1px; }
    svg { height: 16px; width: 16px; display: block; }
    #sl-play {
      background: #ffffff; color: #09090b; width: 30px; height: 30px;
    }
    #sl-play:hover { background: #e4e4e7; color: #09090b; }
    #sl-play path, #sl-stop path { fill: currentColor; }
    #sl-stop { color: #a1a1aa; }
    #sl-stop:enabled:hover { background-color: rgba(239, 68, 68, .2); color: #fca5a5; }
    #sl-stop svg { width: 14px; height: 14px; }
    #sl-size {
      display: flex; align-items: center;
      background: rgba(255, 255, 255, .06);
      border: 1px solid rgba(255, 255, 255, .1);
      border-radius: 6px; padding: 1px;
    }
    #sl-size button { width: 26px; height: 26px; }
    #sl-size button:disabled { opacity: .35; cursor: default; }
    #sl-size-reset {
      width: 42px; color: #e4e4e7; font-size: 11.5px; font-weight: 600;
      font-variant-numeric: tabular-nums;
    }
    time {
      font-size: 11.5px; font-weight: 500; color: #a1a1aa;
      font-variant-numeric: tabular-nums; white-space: nowrap; padding-inline: 4px;
    }
    input {
      appearance: none; margin: 0; cursor: pointer; min-width: 0; height: 26px;
      background: none; border-radius: 4px;
    }
    input::-webkit-slider-runnable-track {
      height: 4px; border-radius: 2px;
      background: linear-gradient(to right, #ffffff var(--fill), rgba(255, 255, 255, .22) var(--fill));
    }
    input::-webkit-slider-thumb {
      appearance: none; width: 11px; height: 11px; border-radius: 50%; margin-top: -3.5px;
      background: #ffffff; box-shadow: 0 1px 3px rgba(0, 0, 0, .5);
    }
    input:hover::-webkit-slider-thumb { transform: scale(1.15); }
    #sl-seek { flex: 1; margin-inline: 2px; }
    #sl-volume { width: 7.5cqw; max-width: 76px; margin-right: 4px; }
    @container (max-width: 760px) or (max-height: 330px) {
      #sl-caption { bottom: max(13%, 54px); }
      #sl-controls { gap: 4px; inset: auto 8px 8px; padding: 4px 6px; }
      button, #sl-play { width: 28px; height: 28px; }
      #sl-size button { width: 24px; height: 24px; }
      #sl-size-reset { width: 38px; }
    }
    @container (max-width: 550px) {
      time, #sl-volume { display: none; }
    }
    @container (max-width: 400px) {
      #sl-caption { bottom: max(13%, 46px); }
      #sl-controls { gap: 2px; inset: auto 5px 5px; padding: 3px 4px; }
      button, #sl-play { width: 26px; height: 26px; }
      #sl-size button { width: 22px; height: 22px; }
      svg { width: 15px; height: 15px; }
      #sl-size-reset { width: 34px; font-size: 11px; }
    }
    @media (prefers-reduced-motion: reduce) {
      #sl-controls, button { transition: none; }
    }
  `;
  const canvas = el('canvas', 'canvas');
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  const caption = el('div', 'caption');
  const state = el('div', 'state');
  const stateText = el('div', 'message', state);
  const wait = el('div', 'wait');
  wait.setAttribute('role','status');
  const bar = el('div', 'controls');
  const button = (id, fn, parent = bar) => {
    const b = el('button', id, parent);
    b.type = 'button';
    b.onclick = fn;
    return b;
  };
  const icon = (b, label, path) => {
    if (b.title === label) return;
    b.title = label;
    b.setAttribute('aria-label', label);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    const p = document.createElementNS(svg.namespaceURI,'path');
    p.setAttribute('d', path);
    p.setAttribute('stroke', 'currentColor');
    p.setAttribute('stroke-width', 2);
    p.setAttribute('stroke-linejoin', 'round');
    p.setAttribute('stroke-linecap', 'round');
    p.setAttribute('fill', 'none');
    svg.append(p);
    b.replaceChildren(svg);
  };
  const slider = (id, label, max, step) => {
    const input = el('input', id, bar);
    input.type = 'range';
    input.min = 0;
    input.max = max;
    input.step = step;
    input.setAttribute('aria-label', label);
    return input;
  };
  function fill(input) {
    input.style.setProperty('--fill', (100 * input.valueAsNumber / input.max).toFixed(2) + '%');
  }
  const play = button('play', actions.toggle);
  const time = el('time','time',bar);
  const seek = slider('seek', '观看进度', video.duration, .05);
  let dragging = false;
  seek.oninput = () => { dragging = true; fill(seek); };
  seek.onchange = () => {
    dragging = false;
    actions.seek(seek.valueAsNumber);
  };
  const mute = button('mute', actions.mute);
  const volume = slider('volume', '音量', 1, .01);
  volume.oninput = () => actions.volume(volume.valueAsNumber);
  const sizeGroup = el('div', 'size', bar);
  sizeGroup.setAttribute('role', 'group');
  sizeGroup.setAttribute('aria-label', '字幕大小');
  let size = 100;
  const smaller = button('smaller', () => changeSize(size - 10), sizeGroup);
  const resetSize = button('size-reset', () => changeSize(100), sizeGroup);
  const larger = button('larger', () => changeSize(size + 10), sizeGroup);
  const letter = 'M2 19L7 5L12 19 M4 14H10 M15 11H22';
  icon(smaller, '缩小字幕', letter);
  icon(larger, '放大字幕', letter + ' M18.5 7.5V14.5');
  resetSize.title = '恢复默认字号';
  function showSize(percent) {
    size = percent;
    caption.style.setProperty('--sl-scale', size / 100);
    resetSize.textContent = size + '%';
    resetSize.setAttribute('aria-label', '字幕大小 ' + size + '%，恢复默认字号');
    smaller.disabled = size === 60;
    larger.disabled = size === 160;
  }
  function changeSize(percent) {
    showSize(percent);
    storage.set({liveCaptionSize:percent});
  }
  storage.get({liveCaptionSize:100}).then(({liveCaptionSize}) => showSize(liveCaptionSize));
  const full = button('full', () => document.fullscreenElement === host || document.fullscreenElement?.contains(video)
    ? document.exitFullscreen() : host.requestFullscreen());
  icon(full, '切换全屏', 'M9 4H6Q4 4 4 6V9M15 4H18Q20 4 20 6V9M4 15V18Q4 20 6 20H9M20 15V18Q20 20 18 20H15');
  icon(button('stop', actions.stop), '停止同页播放', 'M7 5H17Q19 5 19 7V17Q19 19 17 19H7Q5 19 5 17V7Q5 5 7 5Z');
  canvas.onclick = state.onclick = actions.toggle;
  host.addEventListener('keydown', e => {
    if (e.code === 'Space' && e.composedPath()[0] === host) {
      e.preventDefault();
      actions.toggle();
    }
  });
  host.tabIndex = 0;
  host.setAttribute('aria-label', 'ScreenLingo 同页播放');
  // Native fullscreen routes pointer input, including slider drags, to the
  // original video even through a popover. Give the delayed player the
  // interactive top layer while that video alone occupies the screen.
  const native = document.createElement('dialog');
  native.setAttribute('aria-label', 'ScreenLingo 全屏播放');
  native.style.cssText = 'position:fixed;inset:0;padding:0;margin:0;border:0;' +
    'width:100%;height:100%;max-width:none;max-height:none;background:#09090b';
  native.oncancel = event => {
    event.preventDefault();
    document.exitFullscreen();
  };
  function place() {
    const target = document.fullscreenElement;
    if (target === host) return;
    if (target === video) {
      document.documentElement.append(native);
      native.append(host);
      native.showModal();
    } else {
      native.close();
      native.remove();
      (target?.contains(video) ? target : document.documentElement).append(host);
    }
  }
  place();
  document.addEventListener('fullscreenchange', place);
  function close() {
    document.removeEventListener('fullscreenchange', place);
    native.close();
    native.remove();
    host.remove();
  }

  const stamp = seconds => Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0');
  let lastRect, lastCaption;
  function layout() {
    const r = video.getBoundingClientRect();
    const css = 'left:' + r.left + 'px;top:' + r.top + 'px;width:' + r.width + 'px;height:' + r.height + 'px';
    if (css !== lastRect) host.style.cssText = lastRect = css;
  }
  layout();
  return {
    host, canvas, layout,
    position(seconds) {
      host.dataset.time = seconds.toFixed(3);
      if (!dragging) {
        seek.value = seconds;
        fill(seek);
      }
      const label = stamp(dragging ? seek.valueAsNumber : seconds) + ' / ' + stamp(video.duration);
      if (time.textContent !== label) time.textContent = label;
    },
    sound(muted, value) {
      volume.value = muted ? 0 : value;
      fill(volume);
      const path = 'M3 9H7L12 5V19L7 15H3Z ';
      if (muted) icon(mute, '开启声音', path + 'M16 9L22 15M16 15L22 9');
      else icon(mute, '静音', path + 'M16 8Q20 12 16 16 M19 5Q26 12 19 19');
    },
    paused(paused) {
      host.toggleAttribute('data-paused', paused);
      if (paused) icon(play, '播放', 'M7 5 Q7 3.5 8.5 4.5L20 11Q21.5 12 20 13L8.5 19.5Q7 20.5 7 19Z');
      else icon(play, '暂停', 'M6.5 5H9V19H6.5Z M15 5H17.5V19H15Z');
    },
    state(message) {
      if (stateText.textContent !== message) stateText.textContent = message;
    },
    wait(message) { wait.textContent = message; },
    caption(lines) {
      const key = lines.join('\n');
      if (lastCaption === key) return;
      lastCaption = key;
      caption.replaceChildren(...lines.map(line => {
        const span = document.createElement('span');
        span.textContent = line;
        return span;
      }));
    },
    close
  };
};
