'use strict';

const $ = id => document.getElementById(id);
const preferences = {
  sourceLang: $('sourceLang'), targetLang: $('targetLang'), display: $('display').elements.mode,
  domain: $('domain'), terms: $('terms')
};

function setPreferences(values) {
  for (const [key, field] of Object.entries(preferences)) field.value = values[key];
}
const isSpeech = source => source === 'mp4' || source === 'live';
const japaneseLive = () => $('source').value === 'live' && $('sourceLang').value === 'ja';
const selectedSpeechModel = () => japaneseLive() ? $('speechModel').value : 'small';
const localID = () => $('provider').value.startsWith('local:') ? $('provider').value.slice(6) : '';
const selectedApi = () => localID() ? '' : $('provider').value;
const useHy = () => DESKTOP ? localID() === 'hy' :
  selectedSpeechModel() === 'parakeet' && $('targetLang').value === 'zh-Hans';
const speechOnly = () => Boolean(selectedApi()) || (DESKTOP && !localID()) || (japaneseLive() &&
  (preferences.display.value === 'original' || $('targetLang').value === 'ja'));
let installed = [];
let speechKey;
// A null choice follows the current mode's default, including the Kotoba quick delay.
const buffers = {sentenceSeconds: null, quickSeconds: null};
const bufferKey = () => $('sentenceTranslation').checked ? 'sentenceSeconds' : 'quickSeconds';
const tools = chrome.runtime.connect({name: 'sl-tools'});
let page;
let documentTarget;
let inventory;
let active = false;
let activeProvider = '';
let line;
let profiles;
let modelState;

function options(id, values, selected) {
  const field = $(id);
  field.replaceChildren(...values.map(([value, label]) => new Option(label, value)));
  field.value = String(selected);
  field.disabled = !values.length;
}

function status(message, error = false) {
  $('status').textContent = message;
  $('status').dataset.error = String(error);
  if (error) $('status').scrollIntoView({block:'nearest'});
}

function showModel() {
  if (!modelState) return;
  const {model, busy, connected, speechModel, localTranslator} = modelState;
  const asrOnly = speechOnly();
  const speechReady = speechModel === selectedSpeechModel();
  $('model').textContent = model;
  $('model').title = asrOnly && localTranslator ? '本机翻译模型仍在内存中，卸载后释放' : '';
  $('warm').disabled = busy || (DESKTOP && !installed.includes(selectedSpeechModel())) ||
    (speechReady && (asrOnly || localTranslator === (useHy() ? 'hy' : 'gemma')));
  $('fastWarm').disabled = asrOnly || useHy() || connected;
  $('unload').disabled = !connected;
}

function showBuffer() {
  const editable = !$('sentenceOption').hidden;
  const whole = editable && $('sentenceTranslation').checked;
  // Kotoba + TranslateGemma needs one more second for Japanese to Chinese on this PC.
  const kotobaChinese = selectedSpeechModel() === 'kotoba' && !selectedApi() && !useHy() && $('targetLang').value === 'zh-Hans';
  const normal = whole ? 12 : kotobaChinese ? 6 : 5;
  const seconds = editable ? buffers[bufferKey()] ?? normal : 5;
  $('bufferControl').hidden = !editable;
  $('delaySeconds').textContent = String(seconds);
  $('bufferSeconds').min = whole ? '8' : '5';
  $('bufferSeconds').value = String(seconds);
  $('bufferSeconds').setAttribute('aria-valuetext', seconds + ' 秒');
  $('bufferSeconds').title = whole ? '缓冲越长，越能等到句尾。开播和拖动后需要重新缓冲。' :
    '快译按片段翻译，增加缓冲只会多留翻译时间。';
  $('slowBuffer').hidden = !whole;
  $('slowBuffer').setAttribute('aria-pressed', String(seconds === +$('slowBuffer').value));
  $('resetBuffer').title = '恢复默认缓冲时间（' + normal + ' 秒）';
}

function chooseBuffer(seconds) {
  buffers[bufferKey()] = seconds;
  showBuffer();
  status(active ? '点「应用并听写」生效。改时长后从当前观看位置重新缓冲。' :
    '点「开始同页听写」保存。开播和拖动进度后按所选时长缓冲。');
}

function needsTranslation() {
  if (preferences.display.value === 'original') return false;
  const tracks = inventory?.videos[$('video').value]?.tracks || [];
  const source = $('source').value;
  const target = $('targetLang').value.split('-')[0];
  if (source === 'auto') return !tracks.some(t => t.lang === target);
  const lang = tracks.find(t => t.source === source)?.lang || $('sourceLang').value;
  return lang !== target;
}

function serviceChanged() {
  $('speechModelRow').hidden = !japaneseLive();
  const item = profiles.find(p => p.id === $('provider').value);
  const api = Boolean(item);
  const original = preferences.display.value === 'original';
  const local = useHy() ? '本机 · Hy-MT3 1.8B Q8' : '本机 · TranslateGemma 4B';
  if (!DESKTOP) $('provider').options[0].text = local;
  $('provider').title = item ? item.model + ' · ' + item.baseUrl : $('provider').selectedOptions[0]?.text || '';
  const direct = !needsTranslation();
  $('sentenceOption').hidden = $('source').value !== 'live' || direct;
  showBuffer();
  const selected = api && !direct ? item.id : '';
  const current = active ? activeProvider : selected;
  $('mode').textContent = current ? 'API 翻译' : '本机处理';
  $('mode').toggleAttribute('data-api', Boolean(current));
  const info = [];
  if (DESKTOP && isSpeech($('source').value) && !installed.includes(selectedSpeechModel())) {
    info.push(japaneseLive() ? '先在「模型管理」下载听写模型。' : '此模式需要在「模型管理」下载 Whisper small。');
  }
  if (DESKTOP && !direct && !api && !localID()) info.push('请下载本机翻译模型，或配置并选择 API。');
  if (active && selected !== current) {
    const inUse = profiles.find(p => p.id === current);
    const name = inUse ? new URL(inUse.baseUrl).host : '原 API';
    info.push(current ? '应用前，字幕和修正仍由 ' + name + ' 翻译。' : '应用后切换服务。');
  }
  if (selected) info.push('字幕和命中术语发往 ' + new URL(item.baseUrl).host + '，可能计费。');
  else if (api && !current) info.push((original ? '仅原文' : '同语直出') + '，不调用翻译 API。');
  $('providerNote').hidden = !info.length;
  $('providerNote').textContent = info.join('');
  const asrOnly = speechOnly();
  $('quick').hidden = $('quickTitle').hidden = DESKTOP || asrOnly || useHy();
  $('warm').textContent = asrOnly ? '预热听写' : '预热模型';
  $('warm').title = asrOnly ? '只加载本机听写模型，不调用 API' : '加载本机听写和翻译模型，无需采集音画';
  showModel();
}

function sourceChanged() {
  serviceChanged();
  const source = $('source').value;
  $('import').hidden = source !== 'file';
  $('consent').hidden = !isSpeech(source);
  $('mp4Note').hidden = source !== 'mp4';
  $('liveNote').hidden = source !== 'live';
  const tracks = inventory.videos[$('video').value]?.tracks || [];
  const chosen = tracks.find(t => source === t.source);
  const lang = {en:'英语', ja:'日语', zh:'中文'}[chosen?.lang];
  const hint = $('trackHint');
  hint.hidden = !lang && !(source === 'auto' && tracks.length);
  hint.textContent = lang ? '原语言跟随轨道（' + lang + '），偏好保留给导入和听写。' :
    '已标注中、英、日语的字幕跟随轨道语言。';
  const speechLabel = source === 'mp4' ? '开始原片听写' : '开始同页听写';
  $('start').querySelector('span').textContent = isSpeech(source) ? (active ? '应用并听写' : speechLabel) :
    (active ? '应用设置' : '开启字幕');
}

function showFile(name) {
  $('file').value = '';
  $('filename').textContent = name ? '正在使用 ' + name : '请选择 UTF-8 编码的 .srt 或 .vtt 字幕';
}

function updateImport(video, name) {
  // 只有当前字幕会话持有导入文件。切换视频或来源后，上一份文件随会话释放。
  for (const item of inventory.videos) item.filename = '';
  if (name) inventory.videos[video].filename = name;
  showFile(name);
}

function videoChanged(source = 'auto') {
  const selected = inventory.videos[$('video').value];
  const tracks = selected ? selected.tracks.map(t => [t.source, t.label]) : [];
  const auto = tracks.length ? '自动选择 · 优先目标语' : '未发现字幕 · 请手动选择';
  options('source', selected ? [['auto', auto], ...tracks, ['file', '导入 SRT / WebVTT 文件'],
    ['mp4', 'MP4 原片听写 · 推荐'], ['live', '同页听写 · 当前音画']] : [], source);
  showFile(selected?.filename);
  $('start').disabled = !selected;
  sourceChanged();
}

function receive(data) {
  if (data.type === 'line') {
    line = data;
    $('revision').value = line.text;
    $('position').textContent = '第 ' + (line.index + 1) + ' / ' + line.count +
      ' 句 · 原片 ' + (line.startMs / 1000).toFixed(2) + ' 秒';
    $('previous').disabled = line.index === 0;
    $('next').disabled = line.index === line.count - 1;
    return;
  }
  if (data.type === 'snapshot') {
    inventory = data;
    $('refresh').disabled = false;
    const settings = data.settings;
    options('video', data.videos.map((v, i) => [i, v.title]), settings?.video ?? data.selected);
    if (settings) {
      setPreferences(settings);
      $('provider').value = settings.localModel ? 'local:' + settings.localModel : settings.provider;
      if (settings.speechModel) $('speechModel').value = settings.speechModel;
      if ('softSpeech' in settings) $('softSpeech').checked = settings.softSpeech;
      if (isSpeech(settings.source)) $('waitForCaptions').checked = settings.waitForCaptions;
      if ('sentenceTranslation' in settings) {
        $('sentenceTranslation').checked = settings.sentenceTranslation;
        buffers[bufferKey()] = settings[bufferKey()];
      }
      $('offset').value = settings.offsetMs;
    }
    videoChanged(settings?.source);
  }
  if (active && !data.active) {
    updateImport();
    $('offset').value = 0;
  }
  active = data.active;
  activeProvider = data.activeProvider;
  $('correction').hidden = !data.editable;
  if (!data.editable) $('correction').open = false;
  $('hide').disabled = $('stop').disabled = !active;
  $('hide').classList.toggle('show', data.hidden);
  $('hide').querySelector('span').textContent = data.hidden ? '显示' : '隐藏';
  sourceChanged();
  status(data.message, data.error);
}

function readVtt(contents) {
  const video = document.createElement('video');
  const track = document.createElement('track');
  const url = URL.createObjectURL(new Blob([contents], {type: 'text/vtt'}));
  return new Promise((resolve, reject) => {
    track.onload = () => resolve(Array.from(track.track.cues, cue => ({
      startMs: Math.round(cue.startTime * 1000),
      endMs: Math.round(cue.endTime * 1000),
      text: cue.getCueAsHTML().textContent.trim()
    })));
    track.onerror = () => reject(new Error('WebVTT 读取失败，请检查文件头与时间格式。'));
    track.src = url;
    video.append(track);
    track.track.mode = 'hidden';
  }).finally(() => URL.revokeObjectURL(url));
}

function readSrt(contents) {
  const time = /^(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})/;
  const ms = (h,m,s,f) => ((+h * 60 + +m) * 60 + +s) * 1000 + +f;
  const cues = [];
  for (const block of contents.trim().split(/\n\s*\n/)) {
    const lines = block.split('\n');
    if (/^\s*\d+\s*$/.test(lines[0])) lines.shift();
    const parts = time.exec(lines.shift().trim());
    if (!parts) throw new Error('SRT 时间格式错误，请检查第 ' + (cues.length + 1) + ' 条。');
    const text = lines.join('\n').replace(/<\/?(?:i|u|b|font)(?:\s[^>]*)?>/gi, '').trim();
    cues.push({startMs: ms(...parts.slice(1,5)), endMs: ms(...parts.slice(5)), text});
  }
  return cues;
}

async function readFile(file) {
  const input = (await file.text()).replace(/\r\n?/g, '\n');
  const cues = /\.srt$/i.test(file.name) ? readSrt(input) : await readVtt(input);
  const usable = cues.filter(c => c.text && c.startMs < c.endMs);
  if (!usable.length) throw new Error('文件中没有可用字幕，请检查 UTF-8 编码和时间格式。');
  return {name: file.name, cues: usable};
}

function settings() {
  const values = {};
  for (const [key, field] of Object.entries(preferences)) values[key] = field.value;
  return values;
}

async function loadMp4Decoder() {
  const [probe] = await chrome.scripting.executeScript({
    target: documentTarget, func: () => Boolean(globalThis.Mediabunny)
  });
  if (!probe.result) {
    await chrome.scripting.executeScript({
      target: documentTarget, files: ['vendor/mediabunny.min.js']
    });
  }
}

async function start() {
  const video = +$('video').value;
  const source = $('source').value;
  const prefs = settings();
  const live = isSpeech(source) ? {waitForCaptions: $('waitForCaptions').checked} : {};
  if (!$('sentenceOption').hidden) {
    live.sentenceTranslation = $('sentenceTranslation').checked;
    live[bufferKey()] = buffers[bufferKey()];
  }
  if (japaneseLive()) {
    live.speechModel = $('speechModel').value;
    live.softSpeech = $('softSpeech').checked;
  }
  const provider = selectedApi();
  if ($('provider').selectedIndex < 0) return status('原配置已更新或删除，请重新选择翻译服务。', true);
  const offsetMs = +$('offset').value;
  const config = {...prefs, provider, video, source, offsetMs, ...live};
  if (DESKTOP) {
    if (isSpeech(source) && !installed.includes(selectedSpeechModel())) {
      return status('请先点「模型管理」下载' + (japaneseLive() ? '听写模型。' : ' Whisper small。'), true);
    }
    if (!provider && !localID() && needsTranslation()) {
      return status('请先在「模型管理」下载翻译模型，或选择 API。只看原文时可选「仅原文」。', true);
    }
    if (localID()) config.localModel = localID();
  }
  if (isSpeech(source)) config.delayMs = $('bufferSeconds').valueAsNumber * 1000;
  const rows = prefs.terms.split('\n').filter(row => row.trim());
  if (rows.some(row => !/^[^=]*[^\s=]\s*=\s*\S.*$/.test(row))) {
    $('advanced').open = true;
    status('术语请按「原词 = 译词」填写，每行一组。', true);
    return;
  }
  try {
    $('start').disabled = true;
    let file;
    if (source === 'file') {
      if ($('file').files.length) file = await readFile($('file').files[0]);
      else if (!inventory.videos[video].filename) throw new Error('请先选择要导入的字幕文件。');
    }
    if (source === 'mp4') await loadMp4Decoder();
    page.postMessage({type: 'start', settings: config, file});
    const filename = source === 'file' ? file?.name || inventory.videos[video].filename : '';
    updateImport(video, filename);
    const {speechModel, ...savedLive} = live;
    if (speechModel) savedLive[speechKey] = speechModel;
    if (config.localModel) savedLive.localModel = config.localModel;
    await chrome.storage.local.set({preferences: prefs, provider, ...savedLive});
  } catch (error) {
    status(error.message, true);
  } finally {
    $('start').disabled = false;
  }
}

$('video').onchange = () => videoChanged();
$('source').onchange = () => {
  sourceChanged();
  if (active) return;
  const source = $('source').value;
  if (source === 'mp4') status('模型就绪后准备约 5 秒，使用视频原有控件。');
  else if (source === 'live') status('模型就绪后缓冲音画。高画质视频优先选原片听写。');
  else if (source === 'file') status('选择对应的字幕文件，再开启字幕。');
  else status('使用网页字幕轨，按原片时间显示。');
};
$('start').onclick = start;
$('refresh').onclick = () => page.postMessage({type: 'scan'});
$('hide').onclick = () => page.postMessage({type: 'toggle'});
$('stop').onclick = () => page.postMessage({type: 'stop'});
$('correction').ontoggle = () => {
  if ($('correction').open) page.postMessage({type: 'inspect'});
};
$('previous').onclick = () => page.postMessage({type:'inspect', index:line.index - 1});
$('current').onclick = () => page.postMessage({type:'inspect'});
$('next').onclick = () => page.postMessage({type:'inspect', index:line.index + 1});
$('correct').onclick = () => {
  const text = $('revision').value.trim();
  if (!text) return status('原句不能为空。', true);
  page.postMessage({type:'correct', line:{...line, text}});
  $('correction').open = false;
};
for (const id of ['provider', 'display', 'sourceLang', 'targetLang', 'sentenceTranslation']) $(id).onchange = serviceChanged;
$('bufferSeconds').oninput = () => chooseBuffer($('bufferSeconds').valueAsNumber);
$('slowBuffer').onclick = () => chooseBuffer(+$('slowBuffer').value);
$('resetBuffer').onclick = () => chooseBuffer(null);
$('softSpeech').onchange = () => {
  const hint = $('softSpeech').checked ? '适合日语耳语，背景音可能误识别。' : '恢复普通听写。';
  status(hint + (active ? '点「应用并听写」重新缓冲。' : '点「开始同页听写」保存。'));
};
$('speechModel').onchange = () => {
  serviceChanged();
  chrome.storage.local.set({[speechKey]: $('speechModel').value});
};
$('apiSettings').onclick = () => chrome.runtime.openOptionsPage();
$('models').hidden = !DESKTOP;
$('models').onclick = openModelCenter;
function preheat(type) {
  const request = {type, speechOnly:speechOnly(), sourceLang: japaneseLive() ? 'ja' : 'en'};
  if (selectedSpeechModel() === 'kotoba') request.kotoba = true;
  if (localID()) request.localModel = localID();
  if (selectedSpeechModel() === 'parakeet') {
    request.parakeet = true;
    request.targetLang = $('targetLang').value;
  }
  tools.postMessage(request);
}
$('warm').onclick = () => preheat('warm');
$('fastWarm').onclick = () => {
  preheat('fastWarm');
  $('model').scrollIntoView({block:'nearest'});
};
$('unload').onclick = () => tools.postMessage({type: 'unload'});
tools.onMessage.addListener(state => {
  modelState = state;
  showModel();
});

async function checkoutModels() {
  // This local installation marker is absent from the standard distribution.
  const root = await new Promise(resolve => chrome.runtime.getPackageDirectoryEntry(resolve));
  const entries = await new Promise(resolve => root.createReader().readEntries(resolve));
  const paired = entries.some(entry => entry.name === 'parakeet.enabled');
  speechKey = paired ? 'japanesePairModel' : 'speechModel';
  if (paired) {
    const selector = $('speechModel');
    selector.options[0].text = '通用 small';
    selector.add(new Option('日语对话 Parakeet', 'parakeet'), 0);
    selector.title = 'Parakeet 用于日语对话，翻成简体中文时搭配本机 Hy-MT3。';
  }
  return paired;
}

async function attach() {
  let paired;
  if (DESKTOP) {
    const list = await chrome.runtime.sendNativeMessage(NATIVE_HOST, {type:'models', action:'inventory'})
      .catch(() => null);
    if (!list) return status('未连上 Windows 助手，请检查 ScreenLingo 的安装位置。', true);
    installed = list.installed;
    paired = installed.includes('parakeet');
    speechKey = 'desktopSpeech';
  } else {
    paired = await checkoutModels();
  }
  const {preferences: saved, waitForCaptions, sentenceTranslation, [speechKey]: speechModel, softSpeech,
    provider, localModel, apiProfiles, ...durations} = await chrome.storage.local.get({
    preferences: null, waitForCaptions: false, sentenceTranslation: true, [speechKey]: paired ? 'parakeet' : 'small',
    softSpeech: false, provider: '', localModel:'', apiProfiles: [], ...buffers
  });
  Object.assign(buffers, durations);
  profiles = apiProfiles;
  const choices = [['hy', '本机 · Hy-MT3 1.8B Q8'], ['gemma', '本机 · TranslateGemma 4B']]
    .filter(([id]) => installed.includes(id)).map(([id, name]) => ['local:' + id, name]);
  if (!choices.length) choices.push(['', DESKTOP ? '选择翻译服务' : '本机 · TranslateGemma 4B']);
  const selected = provider || (installed.includes(localModel) ? 'local:' + localModel : choices[0][0]);
  options('provider', [...choices,
    ...profiles.map(item => [item.id, item.model + ' · ' + item.baseUrl.slice('https://'.length)])], selected);
  $('waitForCaptions').checked = waitForCaptions;
  $('sentenceTranslation').checked = sentenceTranslation;
  if (DESKTOP) {
    const recognizers = [['parakeet','日语对话 Parakeet'], ['kotoba','日语专用 Kotoba'], ['small','通用 small']]
      .filter(([id]) => installed.includes(id));
    options('speechModel', recognizers, installed.includes(speechModel) ? speechModel : recognizers[0]?.[0]);
    $('speechModel').title = '在「模型管理」下载后切换听写模型';
  } else $('speechModel').value = speechModel;
  $('softSpeech').checked = softSpeech;
  if (saved) setPreferences(saved);
  else if (DESKTOP && !installed.includes('small') && (paired || installed.includes('kotoba'))) {
    $('sourceLang').value = 'ja';
  }
  serviceChanged();
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  const target = {tabId: tab.id, frameIds: [0]};
  const [probe] = await chrome.scripting.executeScript({
    target, func: () => Boolean(globalThis.ScreenLingoAttached)
  });
  documentTarget = {tabId: tab.id, documentIds: [probe.documentId]};
  if (!probe.result) {
    await chrome.scripting.executeScript({
      target: documentTarget, files: ['original.js', 'live-view.js', 'live.js', 'content.js']
    });
  }
  page = chrome.tabs.connect(tab.id, {name: 'sl-popup', documentId: probe.documentId});
  page.onMessage.addListener(receive);
  page.onDisconnect.addListener(() => {
    const info = chrome.runtime.lastError?.message;
    status(info || '网页已切换，请重新打开扩展。', true);
    for (const id of ['refresh','start','hide','stop']) $(id).disabled = true;
  });
}

attach().catch(() => status('无法访问当前标签页，请在包含视频的普通网页中打开扩展。', true));
