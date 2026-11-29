// Independent fixtures only: safe to run without the private original Worker.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createHash, webcrypto} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import vm from 'node:vm';
import test from 'node:test';
import {setTimeout as delay} from 'node:timers/promises';
import {createBoraAudioRouter, BORA_VERSION, BORA_CORPUS_SHA, BORA_SENTENCES_SHA} from './bora_audio_worker.mjs';

const sha = value => createHash('sha256').update(value).digest('hex');
const origin = 'https://fixture.invalid';
const prefix = '/audio/bora/' + BORA_VERSION + '/';
const audioBytes = new Uint8Array(768).map((_, i) => i % 253);
const text = (lang, level) => `${lang} fixture ${level}`;
const request = (day = 1, kind = 'mp3', options = {}) => new Request(origin + prefix + 'en/day-' + String(day).padStart(3, '0') + '.' + kind, options);

function manifestFixture(lang = 'en') {
  const order = lang === 'ko' ? ['ko'] : [lang, 'ko', lang];
  const tracks = Array.from({length: 365}, (_, index) => {
    const day = index + 1, segments = [], levels = [];
    let cursor = 0;
    for (let level = 1; level <= 12; level++) {
      const start = cursor, positions = [];
      for (const [position, spoken] of order.entries()) {
        positions.push(segments.length);
        segments.push({day, level, language: spoken, position_in_level: position,
          clip_id: sha(text(spoken, level)), text: text(spoken, level), start_sample: cursor,
          end_sample: cursor + 2400, start: cursor / 24000, end: (cursor + 2400) / 24000});
        cursor += 2400 + 15600;
      }
      levels.push({level, start_sample: start, end_sample: cursor, start: start / 24000,
        end: cursor / 24000, segments: positions});
    }
    const file = `chagok-bora-${lang}-day-${String(day).padStart(3, '0')}.mp3`;
    return {day, language: lang, file, bytes: audioBytes.byteLength, sha256: sha(audioBytes),
      sample_rate: 24000, channels: 1, bitrate_kbps: 48, samples: cursor, seconds: cursor / 24000,
      levels, segments, zip: {data_offset: day * 1024, bytes: audioBytes.byteLength,
        sha256: sha(audioBytes), compression: 'ZIP_STORED', member: file, crc32: '12345678'}};
  });
  const file = `chagok-bora-${lang}-365days-48k.zip`;
  return {schema: 'chagok-bora-day-cues-zip/v1', complete: true, language: lang,
    source_commit: 'b'.repeat(40),
    corpus_sha256: BORA_CORPUS_SHA, sentences_sha256: BORA_SENTENCES_SHA, sample_rate: 24000,
    channels: 1, bitrate_kbps: 48, gap_ms: 650, gap_samples: 15600, days_ready: 365,
    days_expected: 365, levels_per_day: 12, order, tracks,
    bundle: {file, bytes: 400000, sha256: 'a'.repeat(64), compression: 'ZIP_STORED',
      download_url: `https://github.com/quddnr0107-lgtm/korean-voice/releases/download/${BORA_VERSION}/${file}`}};
}
const manifest = manifestFixture();
const allManifests = {en: manifest, ja: manifestFixture('ja'), ko: manifestFixture('ko')};
const readyIndex = {schema: 'chagok-bora-site-index/v1', version: BORA_VERSION,
  corpus_sha256: BORA_CORPUS_SHA, sentences_sha256: BORA_SENTENCES_SHA,
  languages: Object.fromEntries(Object.entries(allManifests).map(([lang, source]) => [lang,
    {bytes: source.bundle.bytes, sha256: source.bundle.sha256,
      days: source.tracks.map(t => [t.bytes, t.sha256, t.samples, t.zip.data_offset, t.segments.map(s => s.end_sample)])}]))};

function serverFixture({failure, index = readyIndex} = {}) {
  const calls = [], writes = [], background = [], entries = new Map();
  const cache = {
    async match(req) {
      const hit = entries.get(req.url);
      if (!hit) return undefined;
      const range = req.headers.get('Range');
      if (!range) return hit.clone();
      const [, a, b] = /^bytes=(\d+)-(\d+)$/.exec(range);
      const raw = new Uint8Array(await hit.clone().arrayBuffer());
      return new Response(raw.slice(+a, +b + 1), {status: 206, headers: {...Object.fromEntries(hit.headers),
        'Content-Length': String(+b - +a + 1), 'Content-Range': `bytes ${a}-${b}/${raw.length}`}});
    },
    async put(req, response) {
      assert.equal(response.status, 200, 'only independent full files enter the cache');
      writes.push(req.url); entries.set(req.url, response.clone());
    }
  };
  const fetcher = async (url, options) => {
    calls.push({url, options});
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.headers['Accept-Encoding'], 'identity');
    assert.ok(url.endsWith('.zip'), 'runtime never fetches or parses full cue JSON');
    if (failure === 'not_ready') return new Response('', {status: 404});
    const [, a, b] = /^bytes=(\d+)-(\d+)$/.exec(options.headers.Range);
    let raw = audioBytes;
    if (failure === 'hash') { raw = audioBytes.slice(); raw[0] ^= 1; }
    if (failure === 'oversize') raw = new Uint8Array(audioBytes.length + 1);
    return new Response(raw, {status: failure === 'full_zip' ? 200 : 206, headers: {
      'Content-Length': String(audioBytes.byteLength), 'Content-Range': `bytes ${failure === 'range' ? +a + 1 : a}-${b}/400000`,
      ...(failure === 'encoded' ? {'Content-Encoding': 'gzip'} : {})
    }});
  };
  const route = createBoraAudioRouter({fetcher, cache, index});
  return {route, calls, writes, cache, ctx: {waitUntil(promise) { background.push(promise); }},
    async flush() { await Promise.all(background); }};
}

test('Worker extracts exactly one day and caches the verified independent 200 response', async () => {
  const fixture = serverFixture();
  const response = await fixture.route(request(), {}, fixture.ctx);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('Content-Type'), 'audio/mpeg');
  assert.equal(response.headers.get('Content-Range'), null);
  assert.deepEqual(new Uint8Array(await response.arrayBuffer()), audioBytes);
  assert.equal(fixture.calls[0].options.headers.Range, 'bytes=1024-1791');
  await fixture.flush();
  const cached = await fixture.route(request(), {}, fixture.ctx);
  assert.equal(cached.status, 200);
  assert.equal(fixture.calls.length, 1);
});

test('Worker day-relative ranges, suffixes, HEAD, conditional requests, and invalid bounds', async () => {
  const fixture = serverFixture();
  let response = await fixture.route(request(2, 'mp3', {headers: {Range: 'bytes=3-7'}}), {}, fixture.ctx);
  assert.equal(response.status, 206);
  assert.equal(response.headers.get('Content-Range'), 'bytes 3-7/768');
  assert.deepEqual(new Uint8Array(await response.arrayBuffer()), audioBytes.slice(3, 8));
  assert.equal(fixture.calls[0].options.headers.Range, 'bytes=2048-2815');
  await fixture.flush();
  response = await fixture.route(request(2, 'mp3', {headers: {Range: 'bytes=-4'}}), {}, fixture.ctx);
  assert.equal(response.headers.get('Content-Range'), 'bytes 764-767/768');
  assert.equal(fixture.calls.length, 1);
  response = await fixture.route(request(3, 'mp3', {method: 'HEAD'}), {}, fixture.ctx);
  assert.equal(response.headers.get('Content-Length'), '768');
  assert.equal((await response.arrayBuffer()).byteLength, 0);
  assert.equal(fixture.calls.length, 1);
  response = await fixture.route(request(2, 'mp3', {headers: {'If-None-Match': '"' + sha(audioBytes) + '"'}}), {}, fixture.ctx);
  assert.equal(response.status, 304);
  response = await fixture.route(request(2, 'mp3', {headers: {Range: 'bytes=900-'}}), {}, fixture.ctx);
  assert.equal(response.status, 416);
  response = await fixture.route(request(2, 'mp3', {headers: {Range: 'bytes=0-1', 'If-Range': '"old"'}}), {}, fixture.ctx);
  assert.equal(response.status, 200);
});

test('Worker serves only the requested day metadata and refuses other versions/paths', async () => {
  const fixture = serverFixture();
  const response = await fixture.route(request(365, 'json'), {}, fixture.ctx);
  const body = await response.json();
  assert.equal(body.track.day, 365); assert.equal(body.track.segments.length, 36);
  assert.equal(body.tracks, undefined);
  assert.equal(body.sentences_sha256, BORA_SENTENCES_SHA);
  assert.equal(fixture.calls.length, 0);
  for (const url of [origin + prefix + 'en/day-366.mp3', origin + '/audio/bora/latest/en/day-001.mp3', origin + prefix + 'en/_source-cues.json']) {
    assert.equal((await fixture.route(new Request(url), {}, fixture.ctx)).status, 404);
  }
  assert.equal(fixture.calls.length, 0);
});

test('Worker fails closed for unavailable assets, ignored Range, wrong interval, encoding, or corrupt bytes', async t => {
  for (const failure of ['not_ready', 'full_zip', 'range', 'encoded', 'hash', 'oversize']) await t.test(failure, async () => {
    const fixture = serverFixture({failure});
    const response = await fixture.route(request(), {}, fixture.ctx);
    assert.equal(response.status, 503);
    assert.equal(response.headers.get('Cache-Control'), 'no-store');
    assert.equal((await response.json()).error, failure === 'not_ready' ? 'bora_not_ready' : 'bora_unavailable');
    await fixture.flush();
    assert.equal(fixture.writes.filter(url => url.endsWith('.mp3')).length, 0);
  });
});

test('Worker validates fixed manuscript, current-day timeline, and range bounds before requesting audio', async t => {
  for (const change of [x => x.sentences_sha256 = 'b'.repeat(64),
    x => x.languages.en.days[0][4][2] = 1, x => x.languages.en.days[0][3] = x.languages.en.bytes]) {
    const bad = structuredClone(readyIndex); change(bad);
    const fixture = serverFixture({index: bad});
    assert.equal((await fixture.route(request(), {}, fixture.ctx)).status, 503);
    assert.equal(fixture.calls.length, 0);
  }
});

test('Unready preview makes no outbound call, while the three-language compact index is below 1 MB', async () => {
  const fixture = serverFixture({index: null});
  const response = await fixture.route(request(1, 'json'), {}, fixture.ctx);
  assert.equal(response.status, 503); assert.equal((await response.json()).error, 'bora_not_ready');
  assert.equal(fixture.calls.length, 0);
  assert.ok(Buffer.byteLength(JSON.stringify(readyIndex)) < 1_000_000);
  assert.equal(JSON.stringify(readyIndex).includes('fixture'), false, 'no manuscript or clip IDs are copied');
});

test('Build-time compact index verifies all 1,095 tracks and rejects a rehashed wrong manuscript cue', () => {
  const rows = Array.from({length: 4380}, (_, i) => ({day: Math.floor(i / 12) + 1, level: i % 12 + 1,
    en: text('en', i % 12 + 1), ja: text('ja', i % 12 + 1), ko_spoken_text: text('ko', i % 12 + 1),
    synthesis_key: Object.fromEntries(['en','ja','ko'].map(lang => [lang, sha(text(lang, i % 12 + 1))]))}));
  const script = `import json,sys,tempfile
from pathlib import Path
import site_bora_patch as p
data=json.load(sys.stdin)
summary=dict(schema='chagok-bora-final-release/v1',complete=True,tag=p.VERSION,repository='quddnr0107-lgtm/korean-voice',
 corpus_sha256=p.CORPUS_SHA,sentences_sha256=p.SENTENCES_SHA,total_day_tracks=1095,source_commit='b'*40,assets=[])
with tempfile.TemporaryDirectory() as directory:
 root=Path(directory)
 for lang,manifest in data['manifests'].items():
  raw=json.dumps(manifest,ensure_ascii=False).encode();name='chagok-bora-'+lang+'-cues.json'
  (root/name).write_bytes(raw)
  summary['assets'] += [dict(file=name,bytes=len(raw),sha256=p.sha(raw)),manifest['bundle']]
 index=p.build_day_index(summary,root,data['rows'])
 assert sum(len(x['days']) for x in index['languages'].values())==1095
 assert len(json.dumps(index))<1000000
 name='chagok-bora-en-cues.json';bad=json.loads((root/name).read_bytes());bad['tracks'][0]['segments'][0]['text']='Wrong.'
 raw=json.dumps(bad).encode();(root/name).write_bytes(raw)
 for asset in summary['assets']:
  if asset['file']==name:asset['sha256']=p.sha(raw)
 try:p.build_day_index(summary,root,data['rows'])
 except ValueError as error:assert str(error)=='cue_manuscript_or_clip_mismatch'
 else:raise AssertionError('wrong source text accepted')
 print(json.dumps({'index_bytes':len(json.dumps(index,separators=(',',':'))),'tracks':1095}))
`;
  const result = spawnSync('python', ['-c', script], {cwd: new URL('.', import.meta.url),
    input: JSON.stringify({rows, manifests: allManifests}), encoding: 'utf8', maxBuffer: 2 * 1024 * 1024});
  assert.equal(result.status, 0, result.stderr);
  assert.equal(JSON.parse(result.stdout).tracks, 1095);
});

const adapter = await readFile(new URL('./bora_day_adapter.js', import.meta.url), 'utf8');
async function until(predicate) {
  for (let i = 0; i < 200; i++) { if (predicate()) return; await delay(2); }
  assert.fail('asynchronous condition did not finish');
}

function browserFixture({waitMetadata, waitDecode, unavailable = false, oversized} = {}) {
  const nodes = new Map(), timers = new Map(), blobs = new Map(), log = [], displays = [];
  let timerId = 0, objectId = 0, audio, countFetch = 0;
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, {textContent: '', hidden: true, value: '.9', checked: true});
    return nodes.get(id);
  };
  const metadata = {schema: 'chagok-bora-site-day/v1', version: BORA_VERSION,
    sentences_sha256: BORA_SENTENCES_SHA, language: 'en', gap_ms: 650,
    audio_url: prefix + 'en/day-001.mp3', track: manifest.tracks[0]};
  const decoded = {sampleRate: 24000, numberOfChannels: 1, length: metadata.track.samples,
    getChannelData() { return new Float32Array(this.length); }};
  class Audio {
    constructor() { audio = this; this.plays = []; }
    setAttribute() {}
    play() {
      this.plays.push({src: this.src, loop: this.loop, rate: this.playbackRate, preservesPitch: this.preservesPitch});
      log.push(this.loop ? 'unlock-play' : 'speech-play');
      const playing = this.onplaying; if (playing) queueMicrotask(playing);
      return Promise.resolve();
    }
    pause() {}
  }
  class Context {
    state = 'running'; sampleRate = 48000; destination = {};
    resume() { log.push('context-resume'); return Promise.resolve(); }
    createBuffer() { return {}; }
    createBufferSource() { return {connect() {}, start() {}}; }
  }
  class Offline {
    constructor(channels, frames, rate) { assert.equal(rate, 24000); }
    async decodeAudioData(raw) { log.push('decode'); if (waitDecode) await waitDecode; return decoded; }
  }
  const context = vm.createContext({Audio, Blob, DOMException, TextDecoder, TextEncoder, AbortController,
    crypto: webcrypto, queueMicrotask, displays, clockDay: 1,
    URL: {createObjectURL(blob) { const key = 'blob:fixture-' + (++objectId); blobs.set(key, blob); return key; },
      revokeObjectURL(key) { blobs.delete(key); }},
    document: {body: {appendChild() {}}, hidden: false, addEventListener() {}},
    window: {AudioContext: Context, OfflineAudioContext: Offline, crypto: webcrypto, addEventListener() {}},
    setTimeout(fn, ms) { const id = ++timerId; timers.set(id, {fn, ms}); return id; },
    clearTimeout(id) { timers.delete(id); }, setInterval() {},
    el: node,
    async fetch(url, options) {
      countFetch++; log.push('fetch');
      if (url.endsWith('.json')) {
        if (waitMetadata) await waitMetadata;
        if (oversized === 'metadata') return new Response(' '.repeat(256 * 1024 + 1));
        return unavailable ? new Response(JSON.stringify({message: '김보라 음원을 아직 준비 중입니다.'}), {status: 503}) : new Response(JSON.stringify(metadata));
      }
      if (oversized === 'audio') return new Response(new Uint8Array(audioBytes.length + 1));
      return new Response(audioBytes);
    }
  });
  vm.runInContext(`const target='en',language='영어';
    const currentDay=()=>clockDay;
    const lesson=()=>({lines:Array.from({length:12},(_,i)=>'en fixture '+(i+1))});
    const meanings=()=>Array.from({length:12},(_,i)=>'ko fixture '+(i+1));
    let day=1,set=lesson(),step=0,round=1,running=false,token=0,timer,phase=0;
    ` + adapter.replace('/*__BORA_EXISTING_SHOW__*/', 'function show(){displays.push({day,step,round,phase,running});}'), context);
  return {context, node, audio, timers, blobs, log, displays, decoded,
    get fetches() { return countFetch; },
    get speechPlays() { return audio.plays.filter(p => !p.loop); },
    state() { return vm.runInContext('({day,step,round,phase,running,token})', context); },
    call(code) { return vm.runInContext(code, context); },
    async advance() {
      const before = this.speechPlays.length;
      audio.onended();
      const gap = [...timers].find(([, value]) => value.ms === 650);
      assert.ok(gap, 'each completed utterance schedules a real 650 ms gap');
      timers.delete(gap[0]); gap[1].fn();
      await until(() => this.speechPlays.length === before + 1);
    }
  };
}

test('Browser unlocks synchronously, loads one day once, and preserves the three phases and 650 ms gaps', async () => {
  const fixture = browserFixture();
  fixture.node('play').onclick();
  assert.deepEqual(fixture.log.slice(0, 3), ['context-resume', 'unlock-play', 'fetch']);
  await until(() => fixture.speechPlays.length === 1);
  assert.equal(fixture.fetches, 2);
  assert.equal(fixture.speechPlays[0].rate, .9);
  assert.equal(fixture.speechPlays[0].preservesPitch, true);
  await fixture.advance(); assert.equal(fixture.state().phase, 1);
  await fixture.advance(); assert.equal(fixture.state().phase, 2);
  assert.equal(fixture.speechPlays[0].src, fixture.speechPlays[2].src, 'repeat reuses the target Blob');
  await fixture.advance(); assert.equal(fixture.state().phase, 0); assert.equal(fixture.state().step, 1);
  assert.equal(fixture.fetches, 2);
});

test('Browser bilingual off means one target per level; twelve levels advance the round', async () => {
  const fixture = browserFixture(); fixture.node('bilingual').checked = false; fixture.node('speed').value = '.75';
  fixture.node('play').onclick(); await until(() => fixture.speechPlays.length === 1);
  for (let level = 1; level <= 12; level++) {
    assert.equal(fixture.state().phase, 0); assert.equal(fixture.state().step, level - 1);
    await fixture.advance();
  }
  assert.equal(fixture.state().round, 2); assert.equal(fixture.state().step, 0);
  assert.equal(fixture.speechPlays.at(-1).rate, .75); assert.equal(fixture.fetches, 2);
});

test('Browser Korean-off during Korean speech skips to phase 2; stop/resume and restart retain existing semantics', async () => {
  const fixture = browserFixture(); fixture.node('play').onclick(); await until(() => fixture.speechPlays.length === 1);
  await fixture.advance();
  fixture.node('bilingual').checked = false; fixture.node('bilingual').onchange();
  await until(() => fixture.speechPlays.length === 3);
  assert.equal(fixture.state().phase, 2);
  fixture.node('play').onclick(); assert.equal(fixture.state().running, false);
  fixture.node('play').onclick(); await until(() => fixture.speechPlays.length === 4);
  assert.equal(fixture.state().phase, 2);
  await fixture.advance(); assert.equal(fixture.state().step, 1); assert.equal(fixture.state().phase, 0);
  fixture.node('restart').onclick(); await until(() => fixture.speechPlays.length === 6);
  assert.equal(fixture.state().step, 0); assert.equal(fixture.state().round, 1);
  assert.equal(fixture.fetches, 2);
});

test('Browser stopped downloads and uncancellable late decode never start playback', async t => {
  for (const phase of ['metadata', 'decode']) await t.test(phase, async () => {
    let release;
    const wait = new Promise(resolve => { release = resolve; });
    const fixture = browserFixture(phase === 'metadata' ? {waitMetadata: wait} : {waitDecode: wait});
    fixture.node('play').onclick();
    if (phase === 'decode') await until(() => fixture.log.includes('decode'));
    fixture.node('play').onclick(); release(); await delay(30);
    assert.equal(fixture.state().running, false); assert.equal(fixture.speechPlays.length, 0);
  });
});

test('Browser readiness errors are visible and do not start another voice', async () => {
  const fixture = browserFixture({unavailable: true}); fixture.node('play').onclick();
  await until(() => !fixture.state().running);
  assert.match(fixture.node('status').textContent, /아직 준비 중/);
  assert.equal(fixture.node('speechHelp').hidden, false); assert.equal(fixture.speechPlays.length, 0);
});

test('Browser bounds metadata and MP3 bodies before decoding or playing', async t => {
  for (const oversized of ['metadata', 'audio']) await t.test(oversized, async () => {
    const fixture = browserFixture({oversized}); fixture.node('play').onclick();
    await until(() => !fixture.state().running);
    assert.equal(fixture.speechPlays.length, 0); assert.equal(fixture.log.includes('decode'), false);
    assert.equal(fixture.fetches, oversized === 'metadata' ? 1 : 2);
  });
});

test('Browser WAV cutter writes exact 24 kHz mono PCM sample boundaries', async () => {
  const fixture = browserFixture();
  const blob = fixture.call('boraWav(new Float32Array([0.5,-1,0,1,0.25]),1,4)');
  const raw = await blob.arrayBuffer(), view = new DataView(raw);
  assert.equal(raw.byteLength, 50); assert.equal(view.getUint32(24, true), 24000);
  assert.equal(view.getUint16(22, true), 1); assert.equal(view.getUint32(40, true), 6);
  assert.deepEqual([44, 46, 48].map(i => view.getInt16(i, true)), [-32768, 0, 32767]);
});
