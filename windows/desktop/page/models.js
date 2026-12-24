'use strict';

const $ = id => document.getElementById(id);
const state = {port: null, task: null, prefs: {}, catalog: null};
$('version').textContent = 'v' + chrome.runtime.getManifest().version;

function size(bytes) {
  if (bytes >= 1e9) return (bytes / 1e9).toFixed(2) + ' GB';
  if (bytes >= 1e6) return (bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0) + ' MB';
  return bytes ? Math.ceil(bytes / 1000) + ' KB' : '0 MB';
}

function notice(text, error = false) {
  const box = $('notice');
  box.hidden = !text;
  box.classList.toggle('error', error);
  box.textContent = text;
  if (error) box.scrollIntoView({block:'nearest'});
}

function request(action, id, value) {
  state.task = {action, id};
  for (const field of document.querySelectorAll('main button, main select')) field.disabled = true;
  notice({download:'正在连接模型来源…', import:'请选择要复制的模型文件。', folder:'请选择新的下载位置。',
    devices:'正在检测可用于翻译的 Vulkan 显卡…'}[action] || '');
  state.port.postMessage({type:'models', action, id, value});
}

function confirmTask(action, model) {
  const remove = action === 'remove';
  const speech = model.kind === 'speech';
  const text = model.state === 'ready' ? '删除' : '清除进度';
  $('promptTitle').textContent = (remove ? text : '导入') + ' · ' + model.name;
  $('description').textContent = remove ?
    '只删除下方目录里由管理中心保存的模型文件。导入原件会保留。正在使用此模型时，请先停止播放并卸载模型。' :
    (speech ? '选择包含下列文件的文件夹。若缺少最后一项人声检测文件，会联网从项目来源下载。' :
      '选择对应版本的 GGUF 文件。') + '文件会复制到下载位置，内容须与清单一致。';
  $('files').textContent = remove ? model.location : model.filenames.join('\n');
  $('approve').className = remove ? 'danger' : 'primary';
  $('approve').textContent = remove ? '确认' + text : (speech ? '选择文件夹' : '选择文件');
  const dialog = $('prompt');
  dialog.returnValue = '';
  dialog.onclose = () => {
    if (dialog.returnValue === 'ok') request(action, model.id);
  };
  dialog.showModal();
}

async function choose(model) {
  const speech = model.kind === 'speech';
  const changes = speech ? {desktopSpeech:model.id} : {localModel:model.id, provider:''};
  await chrome.storage.local.set(changes);
  Object.assign(state.prefs, changes);
  render(state.catalog);
  notice(model.name + ' 已设为首选。' + (speech ? '在视频页选择「同页听写 · 当前音画」，原语言选「日语」。' :
    '重新打开视频页的扩展弹窗即可使用。'));
}

function button(parent, label, callback, style = '', icon = '') {
  const control = document.createElement('button');
  control.type = 'button';
  control.className = style;
  if (icon) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const use = document.createElementNS(svg.namespaceURI, 'use');
    use.setAttribute('href', '#' + icon);
    svg.append(use);
    control.append(svg);
  }
  control.append(label);
  control.onclick = callback;
  parent.append(control);
  return control;
}

function progress(message) {
  const {id, stage, file, done, size:total, rate} = message;
  const row = $('item-' + id);
  const meter = row.querySelector('.progress');
  meter.hidden = false;
  meter.querySelector('progress').value = done / total;
  const label = {download:'下载中', copy:'复制中', verify:'正在校验'}[stage];
  const parts = [Math.floor(done / total * 100) + '%', size(done) + ' / ' + size(total)];
  if (stage && stage !== 'verify' && rate > 0) {
    const left = Math.ceil((total - done) / rate);
    parts.push(size(rate) + '/s', '约 ' + (left >= 60 ? Math.ceil(left / 60) + ' 分钟' : left + ' 秒'));
  }
  if (file) parts.push(file);
  meter.querySelector('p').textContent = parts.join('  ·  ');
  if (!stage) return;
  notice('');
  row.querySelector('.state').textContent = label;
  const controls = row.querySelector('.actions');
  if (!row.querySelector('.pause')) {
    controls.replaceChildren();
    const pause = button(controls, '暂停', () => {
      pause.disabled = true;
      pause.textContent = '正在暂停';
      state.port.postMessage({type:'models', action:'pause'});
    }, 'pause');
  }
}

function row(model) {
  const item = $('row').content.firstElementChild.cloneNode(true);
  const {id, kind, name, tag, source, detail, state:status} = model;
  item.id = 'item-' + id;
  item.dataset.state = status;
  item.querySelector('h3').textContent = name;
  item.querySelector('.detail').textContent = detail;
  item.querySelector('.tag').textContent = tag;
  item.querySelector('.size').textContent = size(model.size);
  const link = item.querySelector('a');
  link.href = source;
  link.textContent = '来源 · ' + model.license;
  const label = item.querySelector('.state');
  const actions = item.querySelector('.actions');
  if (status === 'ready') {
    label.textContent = '已安装';
    label.title = model.location;
    const selected = kind === 'speech' ? state.prefs.desktopSpeech === id :
      state.prefs.localModel === id && !state.prefs.provider;
    const preference = kind === 'speech' ? '日语首选' : '首选';
    if (selected) button(actions, preference, null, 'preferred', 'check').disabled = true;
    else button(actions, '设为' + preference, () => choose(model));
    button(actions, '删除', () => confirmTask('remove', model), 'danger');
  } else {
    const saved = status === 'paused';
    if (saved) {
      label.textContent = '未完成';
      label.title = model.location;
      button(actions, '清除', () => confirmTask('remove', model), 'danger');
    }
    button(actions, '导入', () => confirmTask('import', model));
    button(actions, saved ? '继续下载' : '下载', () => request('download', id), 'primary', 'down');
  }
  $(kind).append(item);
  if (status === 'paused') progress(model);
}

function render(catalog) {
  state.catalog = catalog;
  const {models, folder, backend, vadSource, devices} = catalog;
  $('path').textContent = folder;
  $('backend').replaceChildren(new Option('处理器 · CPU', 'cpu'),
    ...Object.entries(devices).map(([key, name]) => new Option(name, key)));
  $('backend').value = backend;
  $('backend').title = devices[backend] || '处理器 · CPU';
  $('folder').disabled = $('backend').disabled = $('devices').disabled = false;
  $('vad').href = vadSource;
  $('usage').textContent = size(models.reduce((sum, m) => sum + m.done, 0));
  $('installed').textContent = '已安装 ' + models.filter(m => m.state === 'ready').length + ' / ' + models.length;
  for (const type of ['speech','translation']) $(type).replaceChildren();
  models.forEach(row);
}

function receive(message) {
  if (message.type === 'progress') return progress(message);
  $('connection').textContent = '已连接本机助手';
  $('connection').className = 'connection ready';
  const {action, id} = state.task;
  state.task = null;
  render(message);
  const model = message.models.find(m => m.id === id);
  if (message.error) notice(message.error, true);
  else if (action === 'devices') {
    const count = Object.keys(message.devices).length;
    $('deviceHint').textContent = count ? '发现 ' + count + ' 块显卡，请在上方选择。切换后请在扩展弹窗卸载已加载的模型。' :
      '未检测到支持 Vulkan 的显卡。可以选择处理器。';
  }
  else if (action === 'remove') notice(model.name + ' 已从管理中心移除。');
  else if (model?.state === 'ready') notice(model.name + ' 已通过校验，可回到视频页使用。');
  else if (model?.state === 'paused') notice('已保存进度。可继续下载，或点「导入」再次选择本地文件。');
  else notice('');
}

$('folder').onclick = () => request('folder');
$('devices').onclick = () => request('devices');
$('backend').onchange = () => request('backend', undefined, $('backend').value);

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local') return;
  let changed = false;
  for (const key of Object.keys(state.prefs)) {
    if (key in changes) {
      state.prefs[key] = changes[key].newValue;
      changed = true;
    }
  }
  if (changed && state.catalog && !state.task) render(state.catalog);
});

// One writer per browser profile. Closing the tab releases the lock and the native port.
navigator.locks.request('screenlingo-models', {ifAvailable:true}, async lock => {
  if (!lock) {
    $('connection').textContent = '管理中心已打开';
    return notice('请使用已经打开的模型管理页，或关闭该页后刷新此页面。', true);
  }
  state.prefs = await chrome.storage.local.get({desktopSpeech:'', localModel:'', provider:''});
  const port = state.port = chrome.runtime.connectNative(NATIVE_HOST);
  port.onMessage.addListener(receive);
  const closed = new Promise(resolve => port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    $('connection').className = 'connection';
    $('connection').textContent = '助手未连接';
    for (const field of document.querySelectorAll('main button, main select')) field.disabled = true;
    notice('未连上 Windows 助手。请确认使用安装目录中的扩展，然后刷新此页。', true);
    resolve();
  }));
  request('list');
  return closed;
});
