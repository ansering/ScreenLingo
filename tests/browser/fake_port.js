// Prepended only to a temporary copy of the extension worker by regression.py.
// The test keeps Chrome's real toolbar, activeTab, content scripts, ports, video,
// and audio processing. Only the Native Messaging peer is replaced.
(() => {
  const qa = globalThis.qaHost = {
    connections: 0, opens: [], requests: [], audio: [], stops: 0, held: [],
    holdTranslation: false, holdReady: false, holdCoverage: false,
    apiCalls: [], apiError: '',
    liveCue(startMs, number, targetLang) {
      const text = 'PCM-' + number;
      return {text, translation: targetLang + ' ' + text, endMs: startMs + 1750};
    },
    deliver() { this.held.splice(0).forEach(send => send()); }
  };

  function connect(name) {
    if (name !== 'com.screenlingo.host') throw Error('Unexpected native host ' + name);
    qa.connections++;
    let receive, disconnect, settings, audio;
    return {
      onMessage: {addListener(fn) { receive = fn; }},
      onDisconnect: {addListener(fn) { disconnect = fn; }},
      disconnect() { queueMicrotask(disconnect); },
      postMessage(message) {
        const {type, sessionId, epoch} = message;
        const send = (body, hold = false) => {
          const emit = () => receive({sessionId, epoch, ...body});
          if (hold) qa.held.push(emit);
          else queueMicrotask(emit);
        };
        const sendCue = (cue, hold) => {
          if (settings.originalOnly) cue.translation = cue.text;
          else if (settings.provider) {
            qa.apiCalls.push(settings.provider);
            if (qa.apiError) return send({type: 'error', message: qa.apiError}, hold);
            cue.translation = settings.provider + ' ' + cue.translation;
          }
          send({type: 'cue', ...cue}, hold);
        };
        switch (type) {
          case 'open':
            settings = message;
            qa.opens.push(message);
            if (settings.mode === 'live') {
              audio = {number: qa.audio.length + 1, blocks: 0, samples: 0, gaps: []};
              qa.audio.push(audio);
            }
            send({type: 'ready'}, qa.holdReady);
            break;
          case 'translate': {
            const {jobId, text, startMs, endMs} = message;
            qa.requests.push(message);
            const translation = settings.targetLang + ' / ' + startMs;
            sendCue({jobId, text, startMs, endMs, translation}, qa.holdTranslation);
            break;
          }
          case 'audio': {
            const bytes = Uint8Array.from(atob(message.pcm), c => c.charCodeAt(0));
            const pcm = new Int16Array(bytes.buffer);
            if (audio.blocks && message.startSample !== audio.next) {
              audio.gaps.push({block: audio.blocks, expected: audio.next, actual: message.startSample});
            }
            if (!audio.blocks) audio.first = message.startSample;
            audio.blocks++;
            audio.samples += pcm.length;
            audio.next = message.startSample + pcm.length;
            const first = audio.detected ? -1 : pcm.findIndex(sample => Math.abs(sample) > 300);
            if (first >= 0) {
              audio.detected = Date.now();
              const startMs = Math.round((message.startSample + first) / 16);
              audio.startMs = startMs;
              // Silence is ready up to speech onset. The first cue may arrive later.
              if (settings.waitForCaptions) send({type: 'coverage', throughMs: startMs});
              sendCue({jobId: 'speech-1', startMs,
                    ...qa.liveCue(startMs, audio.number, settings.targetLang)}, qa.holdCoverage);
            }
            if (settings.waitForCaptions) {
              send({type: 'coverage', throughMs: Math.floor(audio.next / 16)},
                   audio.detected && qa.holdCoverage);
            }
            break;
          }
          case 'flush':
            audio.flushed = true;
            send({type: 'flushed'});
            break;
          case 'stop':
            qa.stops++;
            break;
          default:
            throw Error('Unexpected message ' + type);
        }
      }
    };
  }

  Object.defineProperty(chrome.runtime, 'connectNative', {value: connect});
})();
