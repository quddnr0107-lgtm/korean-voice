// Injected after the existing day/step/round/phase declarations; no manuscript is duplicated.
const boraVersion = 'chagok-bora-365-48k-v1-20261129';
const boraSentencesSHA = '385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325';
const boraAudio = new Audio();
boraAudio.preload = 'auto';
boraAudio.hidden = true;
boraAudio.setAttribute('playsinline', '');
document.body.appendChild(boraAudio);
let boraContext, boraDecodedDay, boraController, boraUnlockURL, watchdog;

/*__BORA_EXISTING_SHOW__*/

function boraWav(samples, start = 0, end = samples.length) {
  const raw = new ArrayBuffer(44 + (end - start) * 2), view = new DataView(raw);
  const word = (offset, value) => { for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); };
  word(0, 'RIFF'); view.setUint32(4, raw.byteLength - 8, true); word(8, 'WAVE'); word(12, 'fmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, 24000, true); view.setUint32(28, 48000, true); view.setUint16(32, 2, true);
  view.setUint16(34, 16, true); word(36, 'data'); view.setUint32(40, raw.byteLength - 44, true);
  for (let i = start; i < end; i++) {
    const value = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + (i - start) * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true);
  }
  return new Blob([raw], {type: 'audio/wav'});
}

function boraUnlock() {
  // This function runs synchronously inside the Play/change/restart gesture, before any fetch awaits.
  const Context = window.AudioContext || window.webkitAudioContext;
  const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!Context || !Offline || !window.crypto?.subtle) throw new Error('이 브라우저에서는 김보라 음원을 재생할 수 없습니다. 기본 브라우저로 열어 주세요.');
  if (!boraContext || boraContext.state === 'closed') boraContext = new Context();
  const resumed = boraContext.resume();
  const silence = boraContext.createBufferSource();
  silence.buffer = boraContext.createBuffer(1, 1, boraContext.sampleRate);
  silence.connect(boraContext.destination); silence.start();
  if (!boraUnlockURL) boraUnlockURL = URL.createObjectURL(boraWav(new Float32Array(2400)));
  boraAudio.onended = null; boraAudio.onerror = null; boraAudio.onplaying = null;
  boraAudio.src = boraUnlockURL;
  boraAudio.loop = true; boraAudio.playbackRate = 1;
  // Reuse this exact element: mobile Safari's playback grant is per media element.
  const played = boraAudio.play();
  return Promise.all([resumed, played]);
}

function boraDiscardDay() {
  if (boraDecodedDay) for (const url of boraDecodedDay.urls.values()) URL.revokeObjectURL(url);
  boraDecodedDay = null;
}

function clearSpeechTimers() { clearTimeout(timer); clearTimeout(watchdog); }
function stop() {
  running = false; token++; clearSpeechTimers();
  boraController?.abort(); boraController = null;
  boraAudio.onended = null; boraAudio.onerror = null; boraAudio.onplaying = null;
  boraAudio.pause(); boraAudio.loop = false;
  show();
}
function refresh() {
  const next = currentDay();
  if (next !== day) { day = next; set = lesson(day); phase = 0; step = 0; round = 1; boraDiscardDay(); show(); }
}
function speechProblem(message) { stop(); el('status').textContent = message; el('speechHelp').hidden = false; }
const boraCheckClient = (condition, message = '김보라 음원과 오늘의 문장 정보가 맞지 않습니다. 잠시 후 다시 시도해 주세요.') => {
  if (!condition) throw new Error(message);
};
async function boraReadClient(response, limit) {
  const declared = response.headers.get('Content-Length');
  if (!(declared === null || /^\d+$/.test(declared) && Number(declared) <= limit)) {
    await response.body?.cancel(); boraCheckClient(false);
  }
  boraCheckClient(response.body);
  const reader = response.body.getReader(), chunks = [];
  let size = 0;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength; boraCheckClient(size <= limit); chunks.push(value);
    }
  } catch (error) { await reader.cancel().catch(() => {}); throw error; }
  const raw = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { raw.set(chunk, offset); offset += chunk.byteLength; }
  return raw;
}
async function boraResponse(response) {
  if (response.ok) return response;
  let message;
  try { message = JSON.parse(new TextDecoder().decode(await boraReadClient(response, 4096))).message; } catch {}
  throw new Error(typeof message === 'string' && message.length < 250 ? message
    : '김보라 음원을 불러오지 못했습니다. 잠시 후 재생을 다시 눌러 주세요.');
}

async function boraLoadDay(requestedDay, lang, signal) {
  const prefix = '/audio/bora/' + boraVersion + '/' + lang + '/day-' + String(requestedDay).padStart(3, '0');
  const metadataResponse = await boraResponse(await fetch(prefix + '.json', {signal, cache: 'force-cache'}));
  const metadata = JSON.parse(new TextDecoder().decode(await boraReadClient(metadataResponse, 256 * 1024)));
  const track = metadata.track;
  boraCheckClient(metadata.schema === 'chagok-bora-site-day/v1' && metadata.version === boraVersion
    && metadata.sentences_sha256 === boraSentencesSHA && metadata.language === lang
    && metadata.gap_ms === 650 && metadata.audio_url === prefix + '.mp3'
    && track?.day === requestedDay && track.language === lang && track.sample_rate === 24000
    && track.channels === 1 && track.bitrate_kbps === 48 && Number.isSafeInteger(track.samples)
    && track.samples > 0 && track.samples <= 24000 * 900
    && Number.isSafeInteger(track.bytes) && track.bytes >= 500 && track.bytes <= 8 * 1024 * 1024
    && /^[a-f0-9]{64}$/.test(track.sha256) && Array.isArray(track.segments) && track.segments.length === 36);
  let cursor = 0;
  for (let i = 0; i < 36; i++) {
    const cue = track.segments[i], position = i % 3, level = Math.floor(i / 3);
    boraCheckClient(cue.day === requestedDay && cue.level === level + 1 && cue.position_in_level === position
      && cue.language === (position === 1 ? 'ko' : lang) && cue.start_sample === cursor
      && Number.isSafeInteger(cue.end_sample) && cue.end_sample > cursor && cue.end_sample <= track.samples);
    cursor = cue.end_sample + 15600;
  }
  boraCheckClient(cursor === track.samples);
  const response = await boraResponse(await fetch(prefix + '.mp3', {signal, cache: 'force-cache'}));
  const raw = await boraReadClient(response, track.bytes);
  boraCheckClient(raw.byteLength === track.bytes);
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', raw)), b => b.toString(16).padStart(2, '0')).join('');
  boraCheckClient(hash === track.sha256);
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  const decoder = new Offline(1, 1, 24000);
  const buffer = await decoder.decodeAudioData(raw.buffer);
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  boraCheckClient(buffer.sampleRate === 24000 && buffer.numberOfChannels === 1 && buffer.length === track.samples,
    '이 브라우저에서 음원 구간을 정확히 읽지 못했습니다. 기본 브라우저에서 다시 열어 주세요.');
  return {day: requestedDay, lang, track, buffer, urls: new Map()};
}

async function speak(unlock = Promise.resolve()) {
  refresh(); if (!running) return;
  const id = ++token, requestedDay = day, requestedTarget = target;
  const alive = () => id === token && running;
  const controller = new AbortController();
  boraController?.abort(); boraController = controller;
  // Attach a handler immediately so a synchronous gesture denial never becomes an unhandled rejection.
  const permission = Promise.resolve(unlock);
  permission.catch(() => {});
  el('status').textContent = '김보라 음원 준비 중…';
  watchdog = setTimeout(() => { if (alive()) speechProblem('음원 연결이 지연되고 있습니다. 재생을 다시 눌러 주세요.'); }, 45000);
  try {
    const existing = boraDecodedDay?.day === requestedDay && boraDecodedDay.lang === requestedTarget;
    const [loaded] = await Promise.all([existing ? boraDecodedDay : boraLoadDay(requestedDay, requestedTarget, controller.signal), permission]);
    if (!alive() || controller.signal.aborted) return;
    clearTimeout(watchdog); boraController = null;
    if (currentDay() !== requestedDay) { refresh(); speak(); return; }
    if (boraDecodedDay !== loaded) { boraDiscardDay(); boraDecodedDay = loaded; }
    const cue = loaded.track.segments[step * 3 + phase];
    const key = cue.level + ':' + cue.language + ':' + (cue.end_sample - cue.start_sample);
    let blobURL = loaded.urls.get(key);
    if (!blobURL) {
      blobURL = URL.createObjectURL(boraWav(loaded.buffer.getChannelData(0), cue.start_sample, cue.end_sample));
      loaded.urls.set(key, blobURL);
    }
    if (!alive()) return;
    boraAudio.pause(); boraAudio.loop = false; boraAudio.src = blobURL;
    boraAudio.preservesPitch = true;
    if ('webkitPreservesPitch' in boraAudio) boraAudio.webkitPreservesPitch = true;
    boraAudio.playbackRate = Number(el('speed').value) || 1;
    const label = phase === 1 ? '한국어' : language;
    boraAudio.onplaying = () => {
      if (!alive()) return;
      clearTimeout(watchdog);
      el('status').textContent = '김보라 · ' + label + (phase === 2 ? ' 다시 듣는 중' : ' 듣는 중');
      watchdog = setTimeout(() => { if (alive()) speechProblem('음원이 중단됐습니다. 이어 듣기를 눌러 주세요.'); }, 120000);
    };
    boraAudio.onended = () => {
      if (!alive()) return;
      const ended = ++token; clearTimeout(watchdog);
      timer = setTimeout(() => {
        if (ended !== token || !running) return;
        if (el('bilingual').checked && phase < 2) phase++;
        else { phase = 0; if (++step === 12) { step = 0; round++; } }
        refresh(); show(); speak();
      }, 650);
    };
    boraAudio.onerror = () => { if (alive()) speechProblem('김보라 음원을 재생하지 못했습니다. 재생을 다시 눌러 주세요.'); };
    watchdog = setTimeout(() => { if (alive()) speechProblem('음원 재생을 시작하지 못했습니다. 재생을 다시 눌러 주세요.'); }, 10000);
    await boraAudio.play();
  } catch (error) {
    if (!alive()) return;
    speechProblem(error.name === 'NotAllowedError'
      ? '브라우저가 재생을 허용하지 않았습니다. 재생을 다시 누르거나 기본 브라우저로 열어 주세요.'
      : error.name === 'AbortError'
        ? '음원 연결이 지연되고 있습니다. 재생을 다시 눌러 주세요.'
        : error.message || '김보라 음원을 불러오지 못했습니다. 재생을 다시 눌러 주세요.');
  }
}

function start() {
  refresh();
  let unlock;
  try { unlock = boraUnlock(); } catch (error) { speechProblem(error.message); return; }
  el('speechHelp').hidden = true; running = true; show(); speak(unlock);
}
el('play').onclick = () => { if (running) { stop(); el('status').textContent = '잠시 멈췄습니다.'; } else start(); };
el('restart').onclick = () => { const resume = running; stop(); phase = 0; step = 0; round = 1; refresh(); show(); el('status').textContent = '첫 단계입니다.'; if (resume) start(); };
el('bilingual').onchange = () => { if (!el('bilingual').checked && phase === 1) { const active = running; stop(); phase = 2; if (active) start(); } };
document.addEventListener('visibilitychange', () => { if (!document.hidden && !running) refresh(); });
setInterval(() => { if (!running) refresh(); }, 30000);
window.addEventListener('pagehide', stop);
show();
