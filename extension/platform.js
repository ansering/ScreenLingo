'use strict';

// The Windows installer supplies its own registration and model library.
const NATIVE_HOST = 'com.screenlingo.host';
const DESKTOP = false;

async function openModelCenter() {
  const url = chrome.runtime.getURL('models.html');
  const [tab] = await chrome.runtime.getContexts({contextTypes:['TAB'], documentUrls:[url]});
  if (tab) {
    await chrome.tabs.update(tab.tabId, {active:true});
    await chrome.windows.update(tab.windowId, {focused:true});
  } else await chrome.tabs.create({url});
}
