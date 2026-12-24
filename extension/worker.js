'use strict';

importScripts('platform.js');

if (DESKTOP) chrome.runtime.onInstalled.addListener(({reason}) => {
  if (reason === 'install') openModelCenter();
});

// 只有扩展弹窗可发起预热或卸载。页面只通过主文档内容脚本的专属 Port 传入字幕和音频。
/** @typedef {{sessionId:string,epoch:number,mode:'text'|'live',speechModel:string,translator:string,translates:boolean,api:boolean,fastStart:boolean,port:chrome.runtime.Port|null}} Owner */
/** @type {Owner|null} */
let owner = null;
/** @type {chrome.runtime.Port|null} */
let host = null;
const panels = new Set();
let model = '模型未加载';
let speechModel = '';
let localTranslator = '';
const speechName = () => ({kotoba:'Kotoba', parakeet:'Parakeet', small:'small'})[speechModel];
let warmStart = 0;

function report(message) {
  model = message;
  const state = {model, connected:Boolean(host), busy:Boolean(owner), speechModel, localTranslator};
  for (const panel of panels) panel.postMessage(state);
}

function matches({sessionId, epoch}) {
  return owner && owner.sessionId === sessionId && owner.epoch === epoch;
}

function release(reason, apiError = false) {
  if (!owner) return;
  const { sessionId, epoch, port } = owner;
  owner = null;
  host?.postMessage({type: 'stop', sessionId, epoch});
  if (port && reason) port.postMessage({type: 'error', sessionId, epoch, message: reason, apiError});
  if (speechModel) report(speechName() + (localTranslator ? ' · 模型已预热' : ' · 听写已加载'));
  else report(localTranslator ? '翻译模型已加载' : '本机助手已连接');
}

function receive(reply) {
  if (!matches(reply)) return;
  const {port, mode, fastStart} = owner;
  if (reply.type === 'ready') {
    if (mode === 'live') speechModel = owner.speechModel;
    if (owner.translator) localTranslator = owner.translator;
    if (!port) {
      const label = fastStart ? '快速预热完成' : owner.translates ? '已预热' : '听写已预热';
      release();
      report(speechName() + ' · ' + label + ' · 用时 ' + ((Date.now() - warmStart) / 1000).toFixed(1) + ' 秒');
      return;
    }
    if (mode === 'live') report(speechName() + (owner.api ? ' · 本机听写 · API 翻译' : ' · 本机听写就绪'));
    else report(owner.api ? '使用翻译 API' : '翻译模型就绪');
  }
  if (reply.type === 'error') {
    release(reply.message, owner.api);
    report(reply.message);
    return;
  }
  if (port) port.postMessage(reply);
  else if (reply.type === 'status') report(reply.message);
}

function open(port, message) {
  if (!host) {
    const connection = chrome.runtime.connectNative(NATIVE_HOST);
    host = connection;
    connection.onMessage.addListener(receive);
    connection.onDisconnect.addListener(() => {
      const info = chrome.runtime.lastError?.message;
      if (host !== connection) return;
      host = null;
      speechModel = '';
      localTranslator = '';
      const message = '本机助手已断开，请检查安装。' + (info || '');
      release(message);
      report(message);
    });
  }
  if (owner && (owner.port !== port || owner.sessionId !== message.sessionId)) {
    release('已切换到另一个字幕会话。');
  }
  const {sessionId, epoch, mode} = message;
  const translates = !message.originalOnly && message.sourceLang !== message.targetLang.split('-')[0];
  const api = translates && Boolean(message.provider);
  const requested = mode === 'live' ? (message.parakeet ? 'parakeet' : message.kotoba ? 'kotoba' : 'small') : '';
  const hy = message.localModel ? message.localModel === 'hy' :
    requested === 'parakeet' && message.targetLang === 'zh-Hans';
  const translator = translates && !api ? (hy ? 'hy' : 'gemma') : '';
  // 本机一次只保留一个听写模型。切换时等新模型就绪后再标记已加载。
  if (requested && requested !== speechModel) speechModel = '';
  if (translator && translator !== localTranslator) localTranslator = '';
  owner = {sessionId, epoch, mode, port, translates, api, translator, speechModel:requested, fastStart:message.fastStart === true};
  const preheat = owner.fastStart ? '本次快速预热中…' : '预热中，首次加载可能超过 1 分钟…';
  report(port ? (api && mode === 'text' ? '准备 API 翻译…' : '正在准备本机模型…') : preheat);
  host.postMessage(message);
}

function tools(panel) {
  panels.add(panel);
  report(model);
  panel.onDisconnect.addListener(() => panels.delete(panel));
  panel.onMessage.addListener(({type, speechOnly, sourceLang, targetLang, kotoba, parakeet, localModel}) => {
    if ((type === 'warm' && !owner) || (type === 'fastWarm' && !host)) {
      warmStart = Date.now();
      // API 模式只预热本机听写。此处不传供应商标识，也不提交测试文字。
      const request = {type:'open', sessionId:crypto.randomUUID(), epoch:0, mode:'live',
        sourceLang, targetLang:speechOnly ? sourceLang : targetLang || 'zh-Hans', domain:'general', terms:'', waitForCaptions:false};
      if (kotoba || parakeet) {
        if (kotoba) request.kotoba = true;
        if (parakeet) request.parakeet = true;
        request.audioSource = 'live';
      }
      if (type === 'fastWarm') request.fastStart = true;
      if (localModel) request.localModel = localModel;
      open(null, request);
    }
    if (type === 'unload') {
      release('已卸载模型，字幕任务已停止。');
      host?.disconnect();
      host = null;
      speechModel = '';
      localTranslator = '';
      report('模型已卸载');
    }
  });
}

chrome.runtime.onConnect.addListener(port => {
  const sender = port.sender;
  if (sender.id !== chrome.runtime.id) return;
  if (port.name === 'sl-tools' && sender.url === chrome.runtime.getURL('popup.html')) {
    tools(port);
    return;
  }
  // Port 由浏览器绑定到固定的 tab、frame 与 document，导航后失效。回复沿原 Port 返回。
  if (port.name !== 'sl-native' || sender.tab?.id == null || sender.frameId !== 0 ||
      !sender.documentId || sender.documentLifecycle !== 'active') return;
  port.onDisconnect.addListener(() => {
    if (owner?.port === port) release();
  });
  let opened = false;
  port.onMessage.addListener(message => {
    if (message.type === 'open') {
      // Only the current owner can restart its port after seeking.
      // A user-initiated fresh session always has a new port.
      if (opened && owner?.port !== port) return;
      opened = true;
      // 只有未连接时的弹窗实验按钮可以选择本次翻译进程的运行方式。
      delete message.fastStart;
      open(port, message);
      return;
    }
    if (owner?.port !== port || !matches(message)) return;
    if (message.type === 'stop') release();
    else if (owner.mode === 'text' && message.type === 'translate') host.postMessage(message);
    else if (owner.mode === 'live' && ['audio', 'flush'].includes(message.type)) host.postMessage(message);
  });
});
