'use strict';

const $ = id => document.getElementById(id);
const route = '/chat/completions';
const addressHint = '请填写 HTTPS 服务地址，去掉登录信息、相对路径、查询参数和片段。';
let editing;
let address;

function status(message, error = false) {
  $('status').textContent = message;
  $('status').toggleAttribute('data-error', error);
  if (message) $('status').scrollIntoView({block: 'nearest'});
}

// 与本机助手的 _base_url 保持一致，先检查原文，避免 URL 自动折叠相对路径。
function baseAddress(value) {
  const parts = /^https:\/\/[^@/\\?#\s]+(\/[^\\?#]*)?$/i.exec(value);
  if (!parts || !URL.canParse(value)) return '';
  const path = parts[1] || '';
  if (/\/(?:\.|%2e){1,2}(?:\/|$)/i.test(path)) return '';
  const base = path.replace(/\/+$/, '').replace(/\/+chat\/completions$/, '');
  return new URL(value).origin + encodeURI(base).replaceAll('%25', '%');
}

function updateAddress(changed = false) {
  const value = $('baseUrl').value.trim();
  const next = baseAddress(value);
  if (changed && address && address !== next) $('apiKey').value = '';
  address = next;
  $('endpoint').textContent = address ? '请求地址　' + address + route :
    value ? addressHint : '填写 HTTPS 基础地址，保留工作区和版本路径。';
  $('endpoint').toggleAttribute('data-error', Boolean(value && !address));
  const reuse = editing && address === editing.baseUrl;
  $('apiKey').required = !reuse;
  $('apiKey').placeholder = reuse ? '留空沿用已保存的密钥' : '输入 API Key';
  $('keyHint').textContent = editing && !reuse ?
    '服务地址已更改，请为新地址重新填写密钥。' : '密钥由本机助手保存在 Windows 凭据管理器中。';
}

function edit(profile) {
  editing = profile;
  $('formTitle').textContent = profile ? '编辑配置' : '新增配置';
  $('remove').hidden = !profile;
  $('baseUrl').value = profile?.baseUrl || '';
  $('model').value = profile?.model || '';
  $('apiKey').value = '';
  for (const field of $('config').querySelectorAll('input')) field.removeAttribute('aria-invalid');
  for (const button of $('profiles').children) {
    if (button.value === profile?.id) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  updateAddress();
  status('');
}

function showProfiles(profiles, selected = profiles[0]) {
  $('count').textContent = profiles.length;
  $('empty').hidden = profiles.length > 0;
  $('profiles').replaceChildren(...profiles.map(profile => {
    const button = document.createElement('button');
    button.type = 'button';
    button.value = profile.id;
    button.title = profile.model + '\n' + profile.baseUrl;
    const model = document.createElement('span');
    const base = document.createElement('span');
    model.textContent = profile.model;
    base.textContent = profile.baseUrl.slice('https://'.length);
    button.append(model, base);
    button.onclick = () => edit(profile);
    return button;
  }));
  edit(selected);
}

async function saveList(profile) {
  const {apiProfiles, provider} = await chrome.storage.local.get({apiProfiles: [], provider: ''});
  const changes = {apiProfiles};
  if (!editing) apiProfiles.push(profile);
  else if (profile) changes.apiProfiles = apiProfiles.map(item => item.id === editing.id ? profile : item);
  else changes.apiProfiles = apiProfiles.filter(item => item.id !== editing.id);
  const reset = editing && editing.id === provider;
  if (reset) changes.provider = '';
  await chrome.storage.local.set(changes);
  showProfiles(changes.apiProfiles, profile);
  const action = profile ? '配置已保存。' : '已从本机删除配置和密钥。';
  const next = reset ? '如需使用第三方服务，请回到视频页重新选择。' :
    profile ? '回到视频页，打开 ScreenLingo，在「翻译服务」选择此配置。' : '';
  status(action + next);
}

function invalid(id, message) {
  $(id).setAttribute('aria-invalid', 'true');
  status(message, true);
  $(id).focus();
}

async function send(type) {
  const request = {type, provider: editing?.id || ''};
  if (type !== 'apiDelete') {
    updateAddress();
    request.baseUrl = address;
    request.model = $('model').value.trim();
    request.apiKey = $('apiKey').value.trim();
    if (!address) return invalid('baseUrl', addressHint);
    if (!request.model) return invalid('model', '请填写翻译模型名。');
    if (!request.apiKey && $('apiKey').required) {
      return invalid('apiKey', editing ? '服务地址已更改，请为新地址重新填写 API Key。' : '请填写 API Key。');
    }
    if (/[^\x21-\x7e]/.test(request.apiKey)) return invalid('apiKey', '请检查 API Key 是否包含空格或非英文字符。');
  }
  $('controls').disabled = true;
  status({apiSave: '正在保存…', apiTest: '正在试译…', apiDelete: '正在删除…'}[type]);
  try {
    const reply = await chrome.runtime.sendNativeMessage(NATIVE_HOST, request)
      .catch(() => ({type: 'error', message: '无法连接 ScreenLingo 本机助手，请检查助手是否已安装。'}));
    if (reply.type === 'error') status(reply.message, true);
    else if (reply.type === 'apiTested') status('试译完成 · 用时 ' + reply.elapsedMs + ' 毫秒\n' + reply.translation);
    else if (reply.type === 'apiSaved') {
      const {id, baseUrl, model} = reply.profile;
      await saveList({id, baseUrl, model});
    } else if (reply.type === 'apiDeleted') await saveList();
  } finally {
    $('controls').disabled = false;
  }
}

$('config').oninput = event => {
  event.target.removeAttribute('aria-invalid');
  status('');
  if (event.target === $('baseUrl')) updateAddress(true);
};
$('config').onsubmit = event => {
  event.preventDefault();
  send('apiSave');
};
$('test').onclick = () => send('apiTest');
$('add').onclick = () => {
  edit();
  $('baseUrl').focus();
};
$('remove').onclick = () => {
  $('deleteProfile').textContent = editing.model + '\n' + editing.baseUrl;
  $('deleteDialog').showModal();
};
$('confirmDelete').onclick = () => {
  $('deleteDialog').close();
  send('apiDelete');
};

async function init() {
  $('version').textContent = 'v' + chrome.runtime.getManifest().version;
  const {apiProfiles} = await chrome.storage.local.get({apiProfiles: []});
  showProfiles(apiProfiles);
  $('modelCenter').hidden = !DESKTOP;
  $('modelCenter').onclick = event => {
    event.preventDefault();
    openModelCenter();
  };
  if (DESKTOP) document.querySelector('.intro').textContent =
    '本地翻译请前往「模型管理」。使用 API 时请填写自己的密钥，保存后在视频页的扩展弹窗中选择此服务。';
  if (DESKTOP && location.hash === '#deepseek') {
    edit();
    $('baseUrl').value = 'https://api.deepseek.com';
    $('model').value = 'deepseek-flash';
    updateAddress();
  }
  $('controls').disabled = false;
}

init();
