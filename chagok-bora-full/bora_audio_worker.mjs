// Public adapter only. The existing site's source and configuration stay outside this file.
const BORA_VERSION = 'chagok-bora-365-48k-v1-20261129';
const BORA_CORPUS_SHA = 'd4855efb687feb2209244c295c1af535a40c7f26164037fd9ba80031b9f2bcd0';
const BORA_SENTENCES_SHA = '385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325';
const BORA_DAY_INDEX = null; // Production patching replaces this with a verified compact index.
const BORA_PREFIX = '/audio/bora/' + BORA_VERSION + '/';
const BORA_RELEASE = 'https://github.com/quddnr0107-lgtm/korean-voice/releases/download/' + BORA_VERSION + '/';
const BORA_RATE = 24000, BORA_GAP = 15600;
const BORA_MAX_AUDIO = 8 * 1024 * 1024;
const BORA_HASH = /^[a-f0-9]{64}$/;
const boraCheck = (condition, code) => { if (!condition) throw new Error(code); };
const boraHex = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), b => b.toString(16).padStart(2, '0')).join('');
const boraName = (lang, day) => `chagok-bora-${lang}-day-${String(day).padStart(3, '0')}.mp3`;

async function boraRead(response, limit) {
  const declared = response.headers.get('Content-Length');
  if (!(declared === null || /^\d+$/.test(declared) && Number(declared) <= limit)) {
    await response.body?.cancel(); throw new Error('body_too_large');
  }
  boraCheck(response.body, 'body_missing');
  const reader = response.body.getReader(), chunks = [];
  let count = 0;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      count += value.byteLength;
      boraCheck(count <= limit, 'body_too_large');
      chunks.push(value);
    }
  } catch (error) { await reader.cancel().catch(() => {}); throw error; }
  const bytes = new Uint8Array(count);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
  return bytes;
}

function boraDay(index, lang, day) {
  boraCheck(index, 'not_ready');
  boraCheck(index.schema === 'chagok-bora-site-index/v1' && index.version === BORA_VERSION
    && index.corpus_sha256 === BORA_CORPUS_SHA && index.sentences_sha256 === BORA_SENTENCES_SHA, 'index_contract');
  const language = index.languages?.[lang], row = language?.days?.[day - 1];
  boraCheck(language && language.days.length === 365 && Number.isSafeInteger(language.bytes)
    && language.bytes > 0 && language.bytes < 2 ** 31 && Array.isArray(row) && row.length === 5, 'day_index_missing');
  const [bytes, hash, samples, offset, ends] = row;
  const order = lang === 'ko' ? ['ko'] : [lang, 'ko', lang];
  boraCheck(Number.isSafeInteger(bytes) && bytes >= 500 && bytes <= BORA_MAX_AUDIO && BORA_HASH.test(hash)
    && Number.isSafeInteger(samples) && samples > 0 && samples <= BORA_RATE * 900
    && Number.isSafeInteger(offset) && offset >= 30 && offset + bytes <= language.bytes
    && Array.isArray(ends) && ends.length === 12 * order.length, 'track_contract');
  let cursor = 0;
  const segments = ends.map((end, i) => {
    boraCheck(Number.isSafeInteger(end) && end > cursor && end <= samples, 'segment_contract');
    const cue = {day, level: Math.floor(i / order.length) + 1, position_in_level: i % order.length,
      language: order[i % order.length], start_sample: cursor, end_sample: end};
    cursor = end + BORA_GAP;
    return cue;
  });
  boraCheck(cursor === samples, 'track_duration');
  return {bundle: {file: `chagok-bora-${lang}-365days-48k.zip`, bytes: language.bytes},
    track: {day, language: lang, file: boraName(lang, day), bytes, sha256: hash, samples,
      sample_rate: BORA_RATE, channels: 1, bitrate_kbps: 48, segments}, offset};
}

function boraRange(value, length) {
  if (value === null) return null;
  const match = /^bytes=(\d*)-(\d*)$/.exec(value.trim());
  if (!match || !match[1] && !match[2]) return false;
  let start, end;
  if (!match[1]) {
    const suffix = Number(match[2]);
    if (!Number.isSafeInteger(suffix) || suffix <= 0) return false;
    start = Math.max(0, length - suffix); end = length - 1;
  } else {
    start = Number(match[1]); end = match[2] ? Number(match[2]) : length - 1;
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start >= length || end < start) return false;
    end = Math.min(end, length - 1);
  }
  return [start, end];
}

function createBoraAudioRouter({fetcher = globalThis.fetch, cache = globalThis.caches?.default, index = BORA_DAY_INDEX} = {}) {
  const readCache = async request => { try { return await cache?.match(request); } catch { return undefined; } };
  const saveCache = (request, response, ctx) => {
    if (!cache) return;
    const work = Promise.resolve().then(() => cache.put(request, response)).catch(() => {});
    ctx?.waitUntil?.(work);
  };
  return async function chagokBoraAudio(request, env, ctx) {
    const url = new URL(request.url);
    const error = (status, code, message, extra = {}) => new Response(request.method === 'HEAD' ? null : JSON.stringify({error: code, message}), {
      status, headers: {'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', ...extra}
    });
    if (!['GET', 'HEAD'].includes(request.method)) return error(405, 'method_not_allowed', 'GET 또는 HEAD 요청만 가능합니다.', {Allow: 'GET, HEAD'});
    if (!url.pathname.startsWith(BORA_PREFIX)) return error(404, 'not_found', '음원을 찾을 수 없습니다.');
    const match = /^(en|ja|ko)\/day-(\d{3})\.(mp3|json)$/.exec(url.pathname.slice(BORA_PREFIX.length));
    if (!match || +match[2] < 1 || +match[2] > 365) return error(404, 'not_found', '음원을 찾을 수 없습니다.');
    try {
      const [, lang, dayString, kind] = match, day = +dayString;
      const selected = boraDay(index, lang, day), {track, bundle} = selected;
      const key = new Request(url.origin + BORA_PREFIX + lang + '/day-' + dayString + '.' + kind);
      if (kind === 'json') {
        const raw = new TextEncoder().encode(JSON.stringify({schema: 'chagok-bora-site-day/v1',
          version: BORA_VERSION, corpus_sha256: BORA_CORPUS_SHA, sentences_sha256: BORA_SENTENCES_SHA,
          gap_ms: 650, language: lang, audio_url: BORA_PREFIX + lang + '/day-' + dayString + '.mp3', track}));
        const etag = '"' + await boraHex(raw) + '"';
        const headers = {'Content-Type': 'application/json; charset=utf-8', 'Content-Length': String(raw.byteLength),
          'Cache-Control': 'public,max-age=31536000,immutable', 'X-Content-Type-Options': 'nosniff', ETag: etag};
        if (request.headers.get('If-None-Match') === etag) return new Response(null, {status: 304, headers});
        return new Response(request.method === 'HEAD' ? null : raw, {headers});
      }
      const etag = '"' + track.sha256 + '"';
      const headers = {'Content-Type': 'audio/mpeg', 'Content-Length': String(track.bytes),
        'Content-Disposition': 'inline; filename="' + track.file + '"', 'Accept-Ranges': 'bytes',
        'Cache-Control': 'public,max-age=31536000,immutable', 'X-Content-Type-Options': 'nosniff', ETag: etag};
      if (request.headers.get('If-None-Match') === etag) return new Response(null, {status: 304, headers});
      if (request.method === 'HEAD') return new Response(null, {headers});
      const ifRange = request.headers.get('If-Range');
      const range = boraRange(ifRange && ifRange !== etag ? null : request.headers.get('Range'), track.bytes);
      if (range === false) return error(416, 'range_not_satisfiable', '요청한 음원 구간이 없습니다.', {'Content-Range': 'bytes */' + track.bytes});
      const lookup = range ? new Request(key, {headers: {Range: `bytes=${range[0]}-${range[1]}`}}) : key;
      const cached = await readCache(lookup);
      if (cached && cached.status === (range ? 206 : 200) && cached.headers.get('ETag') === etag) return cached;
      const start = selected.offset, end = start + track.bytes - 1;
      const upstream = await fetcher(BORA_RELEASE + bundle.file, {
        headers: {Range: `bytes=${start}-${end}`, 'Accept-Encoding': 'identity'},
        redirect: 'follow', signal: AbortSignal.timeout(30000)
      });
      if (upstream.status !== 206 || upstream.headers.get('Content-Range') !== `bytes ${start}-${end}/${bundle.bytes}`
        || upstream.headers.get('Content-Length') !== String(track.bytes)
        || ![null, 'identity'].includes(upstream.headers.get('Content-Encoding'))) {
        await upstream.body?.cancel();
        throw new Error(upstream.status === 404 ? 'not_ready' : 'upstream_range_contract');
      }
      const raw = await boraRead(upstream, track.bytes);
      boraCheck(raw.byteLength === track.bytes && await boraHex(raw) === track.sha256, 'audio_integrity');
      const full = new Response(raw, {headers});
      saveCache(key, full.clone(), ctx);
      if (!range) return full;
      const [a, b] = range;
      return new Response(raw.subarray(a, b + 1), {status: 206, headers: {...headers,
        'Content-Length': String(b - a + 1), 'Content-Range': `bytes ${a}-${b}/${track.bytes}`}});
    } catch (cause) {
      const waiting = cause.message === 'not_ready';
      return error(503, waiting ? 'bora_not_ready' : 'bora_unavailable', waiting
        ? '김보라 음원을 아직 준비 중입니다. 잠시 후 재생을 다시 눌러 주세요.'
        : '김보라 음원을 불러오지 못했습니다. 잠시 후 재생을 다시 눌러 주세요.', {'Retry-After': '60'});
    }
  };
}

const chagokBoraAudio = createBoraAudioRouter();
export {createBoraAudioRouter, chagokBoraAudio, BORA_VERSION, BORA_CORPUS_SHA, BORA_SENTENCES_SHA};
