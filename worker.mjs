// korean-voice Worker — 정적 실험실(public/) + 신경망 음성 API. 파일도 저장소도 없다.
//   GET  /api/tts           → { ok, available, engine, lang }
//   POST /api/tts {text}    → audio/mpeg  (Cloudflare Workers AI @cf/myshell-ai/melotts, 엣지 캐시 7일)
// 텍스트는 먼저 ko-voice.js의 normalize로 "사람이 읽듯" 고쳐 쓴 뒤 모델에 넘긴다 — 이 한 단계가
// 숫자·단위·약어 오독을 없앤다(대형 음성 서비스들도 같은 순서로 한다: 정규화 → 운율 → 합성).
//
// 정직성: Workers AI의 MeloTTS가 한국어 코드를 받는지 문서에 없다(en·fr 예시뿐). 후보('kr'·'ko')를
// 차례로 시도하고 성공한 코드를 기억하며, 전부 실패하면 사유를 그대로 돌려준다. 프런트는 그때
// 브라우저 음성(Web Speech)으로 폴백한다.
// UMD 파일: 번들러/Node에선 module.exports(default import), 브라우저에선 window.KoVoice.
import { Container, getContainer } from '@cloudflare/containers';
import { DurableObject } from 'cloudflare:workers';
import { handleTts, json } from './lib/melotts.mjs';
import { cacheKey, parseR, RECIPE_TAG, FALLBACK, TAGS, tagOf, sha1, stepsFor, keepKeysFor } from './lib/tts-key.mjs';
import { makeBaker } from './lib/bake.mjs';
import { prune, retireVoices, MAX_DELETE } from './lib/prune.mjs';
import { normalizeItems, renderKey, dayStamp, quota, FREE_DAILY_CHARS, GLOBAL_DAILY_CHARS, globalCap, LIMITS } from './lib/render.mjs';
import { verifyGithubOidc } from './lib/oidc.mjs';
import { handleReaderAssistanceMedia } from './lib/reader-assistance-media.mjs';
import assistanceAudioManifest from './reader-assistance/audio-manifest.json' with { type: 'json' };
export { handleTts, MODEL, LANGS, MAX_CHARS, _reset } from './lib/melotts.mjs';

// 컨테이너 = server/server.py (포트 8790). 3분 요청이 없으면 잠든다(비용 0). 첫 요청이 깨우며 모델 로드 약 2초.
export class TtsContainer extends Container {
  defaultPort = 8790;
  sleepAfter = '3m';   // 유휴 3분이면 잠든다(비용 0). 깨우는 데 수 초 · 캐시(R2)는 잠들어도 즉시 답한다
  envVars = { STEPS: '8', ALLOW_ORIGIN: '*', CACHE_DIR: '/app/cache' };
}

/* ── 굽기 대기열(Durable Object) — 전편을 컨테이너가 스스로 굽고 R2 에 넣는다(lib/bake.mjs · 2026-09-04) ──
   POST /bake {action:'enqueue', v, s, items:[{t, r}…]}   ≤400개 · Authorization: Bearer <BAKE_TOKEN>
   POST /bake {action:'stop'|'resume'|'clear'}             같은 토큰
   GET  /bake                                              상태(열려 있다 · 읽기만)
   🔴 BAKE_TOKEN(비밀값)이 안 심겨 있으면 POST 는 503 — 아무나 컨테이너 시간을 못 태운다. */
export class BakeQueue extends DurableObject {
  /* ── 무료 한도 계량기 ── 같은 클래스의 **다른 오브젝트**(이름 'meter|sha1(IP)')로 센다.
     🔴 왜 전용 클래스를 안 쓰나: 새 Durable Object 클래스 + migration 을 넣은 배포가 2026-09-13 에
        3회 연속 13초 안에 거부됐고, 그 설정을 되돌리자 바로 성공했다(c0bd069). 이미 등록된 클래스를
        나눠 쓰면 migration 이 필요 없다. 굽기 쪽 키와 섞이지 않게 'meter:' 를 붙인다.
     이름이 sha1(IP) 라 원본 주소를 저장하지 않고, 날짜(UTC)가 바뀌면 전날 기록은 버린다.
     R2 에 이미 있는 대본(= 합성이 없는 요청)은 한도를 쓰지 않는다 — handleRender 가 R2 miss 뒤에 부른다. */
  async use(day, chars, limit) {
    const stored = (await this.ctx.storage.get('meter:day')) || '';
    let used = (await this.ctx.storage.get('meter:used')) || 0;
    if (stored !== day) { used = 0; await this.ctx.storage.put({ 'meter:day': day, 'meter:used': 0 }); }
    const q = quota(used, chars, limit);
    if (q.ok) await this.ctx.storage.put({ 'meter:day': day, 'meter:used': q.after });
    return q;
  }
  async peek(day, limit) {
    const stored = (await this.ctx.storage.get('meter:day')) || '';
    const used = stored === day ? ((await this.ctx.storage.get('meter:used')) || 0) : 0;
    return quota(used, 0, limit);
  }

  constructor(ctx, env) {
    super(ctx, env);
    this.baker = makeBaker({
      storage: ctx.storage, r2: env.TTS_CACHE, recipeTag: RECIPE_TAG,
      // 샤드 i → 컨테이너 'bake-i' (학생 청취는 'main' 이 받는다 · wrangler.jsonc max_instances 가 샤드 수 + 1 이상이어야 한다)
      fetchContainer: (path, init, shard) => { const c = getContainer(env.TTS_CONTAINER, shard == null ? 'main' : 'bake-' + shard); return c.fetch(new Request('http://container' + path, init)); },
      setAlarm: (at) => ctx.storage.setAlarm(at),
    });
  }
  async alarm() { await this.baker.stop(); } // Retired bulk queue: no automatic Container synthesis.
  async enqueue() { throw new Error('container_bulk_bake_retired'); }
  async status() { return this.baker.status(); }
  async stop() { return this.baker.stop(); }
  async resume() { throw new Error('container_bulk_bake_retired'); }
  async clear() { return this.baker.clear(); }
  async recount() { return this.baker.recount(); }
}
/* ── 공개 러너가 구운 조각을 올린다 — PUT /bake/put?v&s&r&t  본문 = mp3 · Authorization: Bearer <GitHub OIDC JWT> ──
   비밀값이 없다: GitHub 이 서명한 토큰을 GitHub 공개키(JWKS)로 검증하고 「저장소 BAKE_OIDC_REPO 의 main」만 받는다(lib/oidc.mjs).
   키는 워커가 (v,s,r,t)로 다시 만든다(러너가 준 키를 믿지 않는다) · 표식(X-TTS-Recipe)이 워커 표식과 같아야 한다. */
const BAKE_OIDC = { aud: 'korean-voice-bake', repository: 'quddnr0107-lgtm/korean-voice', ref: 'refs/heads/main' };   // 이 저장소(공개 · 2026-09-04)의 main 워크플로만
async function handleBakePut(request, env) {
  if (!env.TTS_CACHE) return json({ ok: false, error: 'no_r2' }, 503, CORS);
  const tok = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '');
  const v = await verifyGithubOidc(tok, BAKE_OIDC);
  if (!v.claims) return json({ ok: false, error: 'oidc_' + v.error }, 401, CORS);
  const url = new URL(request.url);
  const voice = url.searchParams.get('v') || 'female';
  const t = cleanText(url.searchParams.get('t'));
  const r = parseR(url.searchParams.get('r') || 1);
  if (!VOICES.includes(voice) || !t) return json({ ok: false, error: 'bad_input' }, 400, CORS);
  /* 벌(조합)은 허용목록 안이어야 한다 — 러너가 어느 벌을 구웠는지 이 머리로 말한다(목소리 두 벌 · 2026-09-08) */
  const putTag = request.headers.get('X-TTS-Recipe') || '';
  if (!Object.prototype.hasOwnProperty.call(TAGS, putTag)) return json({ ok: false, error: 'recipe_mismatch', want: Object.keys(TAGS) }, 409, CORS);
  /* 🔴 스텝 기본값도 **그 벌 것**이다 — 상수(8)로 두면 러너가 s 를 안 보낸 날 k2 조각이 8 자리에 박혀
     재생(16)이 영영 못 찾는다. 키는 voice|steps|r|벌|글 이라 스텝이 어긋나면 통째로 안 맞는다. */
  const s = url.searchParams.get('s') ? Math.max(4, Math.min(32, parseInt(url.searchParams.get('s'), 10) || stepsFor(putTag))) : stepsFor(putTag);
  if (!(request.headers.get('Content-Type') || '').startsWith('audio/')) return json({ ok: false, error: 'not_audio' }, 400, CORS);
  const bytes = new Uint8Array(await request.arrayBuffer());
  if (bytes.length < 500 || bytes.length > 5_000_000) return json({ ok: false, error: 'bad_size', size: bytes.length }, 400, CORS);
  const key = await cacheKey(voice, s, r, t, putTag);
  await env.TTS_CACHE.put(key, bytes, { httpMetadata: { contentType: 'audio/mpeg', cacheControl: 'public, max-age=31536000, immutable' } });
  return json({ ok: true, key, size: bytes.length }, 200, CORS);
}
/* GET /bake/has?v&s&r&t… — 러너가 이미 있는 조각을 건너뛴다(열려 있다 · head 뿐) */
async function handleBakeHas(request, env) {
  let body = {}; try { body = await request.json(); } catch (_) { body = {}; }
  const items = Array.isArray(body.items) ? body.items.slice(0, 400) : [];
  const v = body.v || 'female';
  const hTag = tagOf(body.k);   // 🔴 벌을 안 받으면 옛 벌 재굽기 때 「전부 없다」로 오판해 이미 있는 걸 다시 굽는다
  /* 🔴 스텝도 **그 벌 것**이어야 한다(2026-09-15) — DEFAULT_STEPS(8)를 쓰고 있었다.
     지금 벌이 u5(8)일 때는 우연히 맞아 안 드러났고, k2(16)로 바꾸자 커버리지가
     「57,897개 전부 없다」를 냈다. 러너도 이미 구운 것을 다시 굽게 된다. */
  const s = body.s ? Math.max(4, Math.min(32, parseInt(body.s, 10) || stepsFor(hTag))) : stepsFor(hTag);
  const out = [];
  for (let i = 0; i < items.length; i += 50) {
    const part = items.slice(i, i + 50);
    const res = await Promise.all(part.map(async (it) => { const t = cleanText(it && it.t); if (!t) return false; const key = await cacheKey(v, s, parseR(it.r == null ? 1 : it.r), t, hTag); return !!(env.TTS_CACHE && await env.TTS_CACHE.head(key).catch(() => null)); }));
    out.push(...res);
  }
  return json({ ok: true, has: out }, 200, CORS);
}
/* POST /bake/prune {items:[{t,r}…], s?, dry?, force?} — 옛 조각 폐기 (2026-09-05 yebijun 사용자 「이전 꺼 다 폐기해」)
   지금 조각 목록으로 키를 만들고, 그 집합에 없는 것을 지운다(lib/prune.mjs). 인증은 /bake/put 과 같은 GitHub OIDC(main).
   🔴 **구운 목소리의 우리(tts/<목소리>/) 안에서만 지운다.** 옛날처럼 tts/ 전체를 훑으면, 굽지 않고 주문형으로
      쌓인 나머지 목소리(f1…m5)의 조각이 보존 집합에 없다는 이유로 **폐기 때마다 통째로 지워진다** — 들을 때마다
      다시 합성돼 합성 비용이 반복해서 나가고 첫 청취자가 매번 기다린다. 키가 tts/<목소리>/<sha1>.mp3 라
      우리를 목소리별로 좁히면 구조적으로 손이 닿지 않는다.
   🔴 dry 가 기본 — 지우려면 dry:false 를 명시한다. 목소리마다 1,000키 미만이면 거부한다(빈 목록으로 전부 지우는 사고 차단). */
async function handleBakePrune(request, env) {
  if (!env.TTS_CACHE) return json({ ok: false, error: 'no_r2' }, 503, CORS);
  const tok = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '');
  const v = await verifyGithubOidc(tok, BAKE_OIDC);
  if (!v.claims) return json({ ok: false, error: 'oidc_' + v.error }, 401, CORS);
  let body = {}; try { body = await request.json(); } catch (_) { body = {}; }
  const items = Array.isArray(body.items) ? body.items : [];
  /* 🔴 물러난 목소리의 우리를 통째로 비운다. 남길 목록은 **요청이 아니라 코드의 VOICES** 다 —
     요청이 정하게 하면 한 번의 실수로 쓰고 있는 목소리가 날아간다. dry 가 기본인 것은 아래와 같다. */
  if (body.retire === true) {
    try {
      const out = await retireVoices({ r2: env.TTS_CACHE, keep: VOICES, dry: body.dry !== false });
      return json(out, out.ok ? 200 : 400, CORS);
    } catch (e) { return json({ ok: false, error: 'retire_failed', reason: String((e && e.message) || e).slice(0, 400) }, 500, CORS); }
  }
  /* 🔴 남길 키는 **벌마다 제 스텝으로 · 모든 벌**을 담는다(2026-09-15). 옛 판은 `DEFAULT_STEPS`(8) 하나로
     만들어서, 지금 벌이 k2(16)가 된 순간 **실재하지 않는 조합의 키**가 되어 남길 것이 하나도 없어졌다 —
     그대로 돌렸으면 구운 음성을 통째로 지웠다. 폐기가 지우는 것은 **목록에서 빠진 글**이지 벌이 아니다. */
  const keepBy = await keepKeysFor(BAKED_VOICES, items.map((it) => ({ t: cleanText(it && it.t), r: it && it.r })));
  const dry = body.dry !== false, force = body.force === true;
  /* 🔴 한 요청에서 다 지우면 러너의 fetch 가 헤더 타임아웃(5분)으로 끊긴다 — 워커는 **다 지운 뒤에야**
     응답을 보내기 때문이다(2026-09-15 실측: 57,904개를 걸었더니 14,500개에서 끊겼다).
     한 번에 지울 수를 묶고, 부르는 쪽이 `남음` 이 0 이 될 때까지 다시 부른다. */
  const maxDelete = Number.isFinite(+body.maxDelete) && +body.maxDelete > 0 ? Math.min(+body.maxDelete, 50000) : MAX_DELETE;
  try {
    const per = [];
    for (const voice of BAKED_VOICES) {
      const out = await prune({ r2: env.TTS_CACHE, keep: keepBy.get(voice), prefix: `tts/${voice}/`, dry, force, maxDelete });
      per.push({ voice, ...out });
      if (!out.ok) return json({ ok: false, dry, voice, ...out, per }, 400, CORS);
    }
    const sum = (f) => per.reduce((a, o) => a + (o[f] || 0), 0);
    return json({ ok: true, dry, voices: BAKED_VOICES, total: sum('total'), keep: sum('keep'), hit: sum('hit'),
                  drop: sum('drop'), deleted: sum('deleted'), 남음: sum('남음'), done: per.every((o) => o.done),
                  truncated: per.some((o) => o.truncated), per }, 200, CORS);
  } catch (e) { return json({ ok: false, error: 'prune_failed', reason: String((e && e.message) || e).slice(0, 400) }, 500, CORS); }
}
async function handleBake(request, env) {
  if (!env.BAKE) return json({ ok: false, error: 'bake_unavailable', reason: 'BAKE 바인딩 없음' }, 503, CORS);
  const stub = env.BAKE.get(env.BAKE.idFromName('main'));
  if (request.method === 'GET') return json({ ok: true, retired: true }, 200, CORS);
  if (!env.BAKE_TOKEN) return json({ ok: false, error: 'bake_token_unset', reason: 'wrangler secret put BAKE_TOKEN 이 먼저다' }, 503, CORS);
  if ((request.headers.get('Authorization') || '') !== 'Bearer ' + env.BAKE_TOKEN) return json({ ok: false, error: 'unauthorized' }, 401, CORS);
  let body = {}; try { body = await request.json(); } catch (_) { body = {}; }
  const action = body.action || 'enqueue';
  // 🔴 DO 안의 예외를 삼키지 않는다 — 500 {} 로 나가면 보내는 쪽이 원인을 못 본다(4회차 실측). 이유를 본문에 실어 준다.
  try {
    if (action === 'stop') return json({ ok: true, ...(await stub.stop()) }, 200, CORS);
    if (action === 'enqueue' || action === 'resume') return json({ ok: false, error: 'container_bulk_bake_retired' }, 410, CORS);
    if (action === 'clear') return json({ ok: true, ...(await stub.clear()) }, 200, CORS);
    if (action === 'recount') return json({ ok: true, ...(await stub.recount()) }, 200, CORS);
    return json({ ok: false, error: 'bad_action' }, 400, CORS);
  } catch (e) {
    return json({ ok: false, error: 'bake_failed', action, reason: String((e && e.stack) || (e && e.message) || e).slice(0, 600) }, 500, CORS);
  }
}

/* 보안 헤더. 브라우저 합성(우리 비용 0)을 켜기 위해 정확히 필요한 것만 넓혔다:
   - script-src cdn.jsdelivr.net : onnxruntime-web 1.17.0 (ESM) — 25MB 를 저장소에 넣지 않는다
   - 'wasm-unsafe-eval'          : WebAssembly 컴파일. 없으면 ORT 가 조용히 죽는다
   - worker-src blob: + script-src blob: : ORT 가 스레드용 워커를 blob: 로 만들고, 그 워커가
                                    blob: 스크립트를 importScripts 로 읽는다(둘 다 없으면 워커가 죽는다)
   - connect-src huggingface·hf.co: 모델 384MB(리다이렉트 대상이 *.hf.co 다)
   - media-src blob:             : 만든 소리를 <audio> 로 들려준다
   COOP/COEP 는 SharedArrayBuffer 를 켜 WASM 멀티스레드를 쓰기 위한 것이다(교차출처 격리).
   credentialless 는 교차출처 자원을 CORP 헤더 없이도 받게 해 준다(require-corp 면 CDN·HF 가 막힌다). */
const SECURITY = {
  'Content-Security-Policy': [
    "default-src 'self'",
    // blob: 은 ORT 가 만드는 워커 때문에 필요하다 — 워커가 blob: 스크립트를 importScripts 로 읽는다
    // (없으면 "Failed to execute 'importScripts'" 로 조용히 죽는다 · 2026-09-13 헤드리스 실측)
    "script-src 'self' 'wasm-unsafe-eval' blob: https://cdn.jsdelivr.net",
    "worker-src 'self' blob:",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "connect-src 'self' blob: https://cdn.jsdelivr.net https://huggingface.co https://*.huggingface.co https://*.hf.co",
    "media-src 'self' blob:",
    "object-src 'none'", "base-uri 'self'", "frame-ancestors 'none'",
  ].join('; '),
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Embedder-Policy': 'credentialless',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
};

/* ── 즉시 합성 서버(컨테이너) — server/server.py 가 Supertonic 3 를 돌린다 ─────────────────────────
   GET  /tts?v=female|male&t=문장[&s=16][&r=1.0]  → R2 캐시(korean-voice-tts) 적중이면 바로, 아니면 컨테이너가 합성 → R2 저장
   POST /warm {v, texts:[…][, r]}         → 컨테이너 대기열(앞서 굽기)
   POST /render {v, items:[{t,r,pause}]}  → 대본 전체를 하나의 mp3 로(조각 캐시 재사용 · 결과도 R2 에 둔다 · lib/render.mjs)
   GET  /render                           → 오늘 남은 무료 글자 수(Meter DO)
   GET  /meta                             → 워커 메타데이터(recipe·voice_sets·R2)만, 컨테이너 접근 0
   GET  /health                           → 관리자/진단용 컨테이너 상태(잠들어 있으면 깨울 수 있다)
   캐시 키는 server.py 의 cache_key 와 같다(lib/tts-key.mjs): sha1("voice|steps|r|조합표식|text") · text 는 공백 정리·400자.
   🔴 r(합성 속도 배수)과 조합표식(voice_shape.RECIPE_TAG)이 키에 들어간다 — 다듬기 조합이 바뀌면 옛 R2 캐시는 자연히 안 맞는다. */
const CORS = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET, HEAD, POST, OPTIONS', 'Access-Control-Allow-Headers': 'Range, Content-Type', 'Access-Control-Expose-Headers': 'Content-Length, Content-Range, Accept-Ranges' };
/* 고를 수 있는 목소리 — server.py 의 VOICES 와 같아야 한다(test/render-audio-invariants.test.cjs 가 잰다).
   🔴 2026-09-14: **하은 하나만 남긴다.** 굽기(bake-live-tts.yml)는 2026-09-04 에 기본값 voice=female 로
      딱 한 번 성공했다 — male 도, 원본 10개도 구워진 적이 없다. 안 구운 목소리는 들을 때마다 합성을
      기다려야 하고(조각당 약 3초) 고르는 사람에게 「왜 이건 느리지」로만 남는다.
      캐시 키에 목소리 이름이 들어가므로 빼도 하은의 구운 조각은 하나도 무효화되지 않는다.
      물러난 목소리의 조각은 /bake/prune {retire:true} 로 지운다(tools/retire-voices.mjs). */
const VOICES = ['female'];
/* 🔴 **굽는 목소리는 둘뿐이다.** 폐기(prune)의 보존 키를 VOICES 전체로 만들면 조각 5만8천 × 12 = 70만 개
   sha1 을 워커 메모리(128MB)에 쌓고 crypto 를 70만 번 돌린다 — 강의는 female·male 만 굽기 때문에
   나머지 키는 R2 에 **애초에 없어서 계산할 이유도 없다**. 그래서 폐기는 이 목록만 본다. */
const BAKED_VOICES = ['female'];
/* 화면에 그릴 이름 — 🔴 **사이트가 목록을 박지 않게 워커가 내준다.** 원시 키(f3·m2)가 학생 화면에 나오면 안 되고,
   두 저장소에 이름을 따로 적으면 갈라진다(yebijun 이 /health·/meta 의 voice_list 를 그대로 그린다).
   baked=true 는 전편을 구워 둔 목소리라 기다림이 0 이다. 나머지는 처음 듣는 조각만 합성을 기다린다(조각당 약 3초). */
const VOICE_LABELS = { female: '하은' };
const VOICE_SEX = { female: 'f' };
/* 🔴 스텝은 캐시 키(v|s|r|표식|글)에 들어간다 — 바꾸면 구운 것이 전부 무효가 되고 전량 재굽기다.
   16 → 8 (2026-09-08): 실측으로 품질이 안 떨어지는 것을 확인하고 내렸다.
     조각당 5.31s → 2.97s (절반) · HNR 15.46 → 15.55 (오히려 미세 상승) · 사용자 청취 「소리는 똑같아」
   더 내리면(4) HNR 14.38 로 떨어지기 시작한다 — 8 이 무너지기 직전의 값이 아니라 여유가 있는 값이다. */
const DEFAULT_STEPS = 8;
const LIVE_SYNTH = false;   // 재생 중 즉시 합성 — 꺼짐(2026-12-20 사용자 결정)
const cleanText = (t) => String(t == null ? '' : t).replace(/\s+/g, ' ').trim().slice(0, 400);
function container(env) {
  if (!env.TTS_CONTAINER) return null;
  return getContainer(env.TTS_CONTAINER, 'main');   // 인스턴스 하나가 캐시·대기열을 공유한다
}
function audioResponse(body, size, status, extra) {
  return new Response(body, { status, headers: { 'Content-Type': 'audio/mpeg', 'Accept-Ranges': 'bytes', 'Cache-Control': 'public, max-age=31536000, immutable', ...(size != null ? { 'Content-Length': String(size) } : {}), ...CORS, ...extra } });
}
async function handleLiveTts(request, env, ctx) {
  if (!['GET', 'HEAD'].includes(request.method)) return json({ ok: false, error: 'method' }, 405, CORS);
  if (!env.TTS_CACHE) return json({ ok: false, error: 'cache_unavailable' }, 503, CORS);
  const url = new URL(request.url);
  const v = url.searchParams.get('v') || 'female';
  const t = cleanText(url.searchParams.get('t'));
  const s = Math.max(4, Math.min(32, parseInt(url.searchParams.get('s') || DEFAULT_STEPS, 10) || DEFAULT_STEPS));
  const r = parseR(url.searchParams.get('r') || 1);
  if (!VOICES.includes(v)) return json({ ok: false, error: 'bad_voice' }, 400, CORS);
  if (!t) return json({ ok: false, error: 'empty_text' }, 400, CORS);
  /* 🔴 학생이 고른 벌(k) — 벌마다 스텝이 다르므로 스텝도 그 벌 것으로 쓴다(주소의 s 가 있으면 그게 이긴다).
     k 는 밖에서 온 값이라 허용목록(TAGS) 밖이면 기본 벌로 떨어진다. */
  const tag = tagOf(url.searchParams.get('k'));
  const steps = url.searchParams.get('s') ? s : TAGS[tag].steps;
  const key = await cacheKey(v, steps, r, t, tag);
  /* 갈아타는 동안은 두 벌을 본다 — 고른 벌 먼저, 없으면 옛 벌로 즉시 답한다.
     이렇게 하지 않으면 표식을 올린 순간 5만8천 조각이 한꺼번에 안 잡혀 전부 컨테이너 합성이 된다(= 대기 폭발).
     🔴 학생이 옛 벌을 **직접 고른** 요청에는 폴백을 안 쓴다 — 고른 것과 다른 소리를 주면 안 된다.
     🔴 지금은 FALLBACK 이 null 이라 이 줄이 안 돈다(2026-09-15 · k2 전편 굽기 끝 · 빠진 조각 0/57,897).
        벌을 또 갈아탈 때만 lib/tts-key.mjs 에서 다시 켠다 — 켜져 있는 동안은 「그 벌이 있나」를 묻는
        모든 자가 「둘 중 하나라도 있나」로 답한다는 것을 잊지 마라(R334). */
  const keys = [[key, tag]];
  if (FALLBACK && tag === RECIPE_TAG && FALLBACK.tag !== tag) keys.push([await cacheKey(v, FALLBACK.steps, r, t, FALLBACK.tag), FALLBACK.tag]);
  // 1) R2 캐시
  if (env.TTS_CACHE) {
    for (const [k, tag] of keys) {
    try {
      const range = request.headers.get('Range');
      const obj = await env.TTS_CACHE.get(k, range ? { range: request.headers } : undefined);
      if (obj) {
        const 표 = { 'X-TTS-Cache': 'r2', 'X-TTS-Recipe': tag };
        if (request.method === 'HEAD') return audioResponse(null, obj.size, 200, 표);
        if (range && obj.range) {
          const start = obj.range.offset || 0; const len = obj.range.length != null ? obj.range.length : obj.size - start;
          return audioResponse(obj.body, len, 206, { 'Content-Range': `bytes ${start}-${start + len - 1}/${obj.size}`, ...표 });
        }
        return audioResponse(obj.body, obj.size, 200, 표);
      }
    } catch (_) { return json({ ok: false, error: 'cache_unavailable' }, 503, CORS); }
    }
  }
  if (request.method === 'HEAD') return json({ ok: false, error: 'cache_miss' }, 404, { ...CORS, 'Cache-Control': 'no-store' });
  /* 🔴 2026-12-20 사용자 「음성모델 돌리는 것 자체를 폐기」 — 재생 요청은 미리 구워 R2 에 둔 파일만 보낸다.
     없는 조각은 모델을 깨우지 않고 404 로 답한다(사이트는 시스템 음성으로 넘어간다). 새 원문은 /bake 로 미리 굽는다. */
  if (!LIVE_SYNTH) return json({ ok: false, error: 'not_baked' }, 404, { ...CORS, 'Cache-Control': 'no-store' });
  // 2) 확인된 R2 miss에만 컨테이너 합성 (LIVE_SYNTH 일 때만)
  const c = container(env);
  if (!c) return json({ ok: false, error: 'tts_unavailable', reason: '컨테이너 바인딩 없음' }, 503, CORS);
  let res;
  try {
    const target = new URL(request.url); target.pathname = '/tts';
    target.search = '?v=' + encodeURIComponent(v) + '&t=' + encodeURIComponent(t) + '&s=' + steps + '&r=' + r + '&k=' + tag;
    res = await c.fetch(new Request(target.toString(), { method: 'GET' }));
  } catch (e) {
    return json({ ok: false, error: 'container_failed', reason: String((e && e.message) || e).slice(0, 300) }, 502, CORS);
  }
  if (!res.ok || !(res.headers.get('Content-Type') || '').startsWith('audio/')) {
    const body = await res.text().catch(() => '');
    return json({ ok: false, error: 'synthesis_failed', status: res.status, reason: body.slice(0, 300) }, 502, CORS);
  }
  const bytes = new Uint8Array(await res.arrayBuffer());
  // 🔴 컨테이너의 다듬기 표식이 워커의 것과 같을 때만 R2 에 넣는다. Workers Builds 는 워커와 컨테이너 이미지를 따로 올리므로
  //    잠깐 워커만 새 판인 창이 생긴다 — 그때 옛 소리를 새 키로 넣으면 영영 안 지워진다(2026-09-03 에 실제로 그 창이 열렸다).
  const recipe = res.headers.get('X-TTS-Recipe') || '';
  const cacheable = recipe === tag;   // 컨테이너가 그 벌로 만들어 줬을 때만 넣는다(옛 이미지면 표식이 다르다)
  if (env.TTS_CACHE && cacheable) {
    const put = env.TTS_CACHE.put(key, bytes, { httpMetadata: { contentType: 'audio/mpeg', cacheControl: 'public, max-age=31536000, immutable' } }).catch(() => {});
    if (ctx && ctx.waitUntil) ctx.waitUntil(put); else await put;
  }
  return audioResponse(bytes, bytes.length, 200, cacheable ? { 'X-TTS-Cache': 'miss' } : { 'X-TTS-Cache': 'miss-nocache', 'X-TTS-Recipe-Mismatch': `${recipe || 'none'}!=${RECIPE_TAG}`, 'Cache-Control': 'no-store' });
}
/* POST /render {v, k?, s?, items:[{t, r, pause}]} → audio/mpeg — 대본 전체를 하나의 파일로.
   문장 나누기·쉼은 브라우저의 ko-voice.js 가 정한다(정본 하나). 조각은 /tts 와 같은 캐시를 쓰므로
   대본을 고쳐 다시 만들면 바뀐 문장만 새로 합성된다. 결과도 R2 에 키(대본 해시)로 두어 두 번째는 즉시 나간다. */
async function handleRender(request, env, ctx) {
  if (request.method !== 'POST') return json({ ok: false, error: 'method' }, 405, CORS);
  let body = {};
  try { body = await request.json(); } catch (_) { return json({ ok: false, error: 'bad_json' }, 400, CORS); }
  const v = body.v || 'female';
  if (!VOICES.includes(v)) return json({ ok: false, error: 'bad_voice' }, 400, CORS);
  const norm = normalizeItems(body.items);
  if (!norm.ok) return json({ ok: false, error: norm.error, limits: LIMITS }, 400, CORS);
  const tag = tagOf(body.k);
  const steps = body.s ? Math.max(4, Math.min(32, parseInt(body.s, 10) || TAGS[tag].steps)) : TAGS[tag].steps;
  const key = await renderKey(v, steps, tag, norm.items);
  // 1) 같은 대본을 이미 만든 적이 있다 — 합성도, 한도도 쓰지 않는다
  if (env.TTS_CACHE) {
    try {
      const obj = await env.TTS_CACHE.get(key);
      if (obj) return audioResponse(obj.body, obj.size, 200, { 'X-TTS-Cache': 'r2', 'X-Render-Chars': String(norm.chars) });
    } catch (_) { /* 캐시가 없어도 합성으로 간다 */ }
  }
  // 2) 무료 한도 — 전역 천장을 먼저 보고(세지 않고), 개인 한도를 세고, 그 다음 전역을 센다.
  //    순서가 이렇게 된 이유: 전역이 이미 찼으면 개인 한도를 깎지 않고 돌려보낸다.
  const day = dayStamp();
  const g0 = await meterGlobal(env, day, 0);
  if (g0 && g0.remaining < norm.chars) {
    return json({ ok: false, error: 'global_cap_reached', day, limit: g0.limit, remaining: g0.remaining,
                  reason: '오늘 전체 무료 분량이 소진되었습니다' }, 429, CORS);
  }
  const q = await meterUse(env, request, day, norm.chars);
  if (q && !q.ok) return json({ ok: false, error: 'quota_exceeded', ...q, day }, 429, CORS);
  await meterGlobal(env, day, norm.chars);
  // 3) 컨테이너에서 만든다
  const c = container(env);
  if (!c) return json({ ok: false, error: 'tts_unavailable', reason: '컨테이너 바인딩 없음' }, 503, CORS);
  let res;
  try {
    res = await c.fetch(new Request('http://container/render', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ v, s: steps, k: tag, items: norm.items }),
    }));
  } catch (e) {
    return json({ ok: false, error: 'container_failed', reason: String((e && e.message) || e).slice(0, 300) }, 502, CORS);
  }
  if (!res.ok || !(res.headers.get('Content-Type') || '').startsWith('audio/')) {
    const text = await res.text().catch(() => '');
    return json({ ok: false, error: 'synthesis_failed', status: res.status, reason: text.slice(0, 300) }, 502, CORS);
  }
  const bytes = new Uint8Array(await res.arrayBuffer());
  const recipe = res.headers.get('X-TTS-Recipe') || '';
  if (env.TTS_CACHE && recipe === tag) {
    const put = env.TTS_CACHE.put(key, bytes, { httpMetadata: { contentType: 'audio/mpeg', cacheControl: 'public, max-age=31536000, immutable' } }).catch(() => {});
    if (ctx && ctx.waitUntil) ctx.waitUntil(put); else await put;
  }
  return audioResponse(bytes, bytes.length, 200, { 'X-TTS-Cache': 'miss', 'X-Render-Chars': String(norm.chars) });
}
/** 전역 계량기 — 같은 BakeQueue 클래스의 **하나뿐인 오브젝트**('meter|global')로 센다.
 *  chars=0 이면 세지 않고 남은 양만 본다. 지출 천장은 여기 하나로 고정된다. */
async function meterGlobal(env, day, chars) {
  if (!env.BAKE) return null;
  const stub = env.BAKE.get(env.BAKE.idFromName('meter|global'));
  const cap = globalCap(env);
  try { return chars > 0 ? await stub.use(day, chars, cap) : await stub.peek(day, cap); } catch (_) { return null; }
}
/** 계량기 호출 — 바인딩이 없으면(로컬·미배포) 한도를 걸지 않는다. */
async function meterUse(env, request, day, chars) {
  if (!env.BAKE) return null;                  // 계량기는 BakeQueue 클래스의 다른 오브젝트다(migration 불필요)
  const ip = request.headers.get('CF-Connecting-IP') || 'unknown';
  const name = 'meter|' + await sha1('meter|' + ip);   // 원본 주소는 저장하지 않는다
  try { return await env.BAKE.get(env.BAKE.idFromName(name)).use(day, chars, FREE_DAILY_CHARS); } catch (_) { return null; }
}
/** GET /render — 오늘 남은 무료 글자 수(화면이 미리 알려 주기 위한 것). */
async function handleRenderQuota(env, request) {
  const day = dayStamp();
  if (!env.BAKE) return json({ ok: true, metered: false, limit: FREE_DAILY_CHARS, day, limits: LIMITS }, 200, CORS);
  const ip = request.headers.get('CF-Connecting-IP') || 'unknown';
  const name = 'meter|' + await sha1('meter|' + ip);
  try {
    const q = await env.BAKE.get(env.BAKE.idFromName(name)).peek(day, FREE_DAILY_CHARS);
    const g = await meterGlobal(env, day, 0);
    return json({ ok: true, metered: true, ...q, day, limits: LIMITS,
                  global: g ? { limit: g.limit, remaining: g.remaining } : null }, 200, CORS);
  } catch (_) {
    return json({ ok: true, metered: false, limit: FREE_DAILY_CHARS, day, limits: LIMITS }, 200, CORS);
  }
}
async function handleWarm(request, env) {
  let body = {};
  try { body = await request.json(); } catch (_) { body = {}; }
  const v = body.v || 'female';
  if (!VOICES.includes(v)) return json({ ok: false, error: 'bad_voice' }, 400, CORS);
  const texts = Array.isArray(body.texts) ? body.texts.map(cleanText).filter(Boolean).slice(0, 400) : [];
  /* 🔴 여기도 벌의 스텝이다 — 아니면 이미 구운 조각을 「없다」로 보고 컨테이너를 쓸데없이 깨운다(위와 같은 병).
     🔴 그리고 **벌 자체를 컨테이너에 넘겨야 한다**(2026-09-15). 안 넘기면 컨테이너가 제 기본 벌로 굽는데,
        지금은 그 기본이 우연히 같아서 안 드러난다 — 갈라지는 날 그 조각은 **아무도 못 읽는 자리**에 쌓인다(R335). */
  const wTag = tagOf(body.k);
  const s = body.s ? Math.max(4, Math.min(32, parseInt(body.s, 10) || stepsFor(wTag))) : stepsFor(wTag);
  const r = parseR(body.r == null ? 1 : body.r);
  // R2 에 이미 있는 것은 뺀다(컨테이너 대기열을 아낀다)
  const todo = [];
  if (!env.TTS_CACHE) return json({ ok: false, error: 'cache_unavailable' }, 503, CORS);
  try {
    for (const t of texts) { const key = await cacheKey(v, s, r, t, wTag); if (!(await env.TTS_CACHE.head(key))) todo.push(t); }
  } catch (_) { return json({ ok: false, error: 'cache_unavailable' }, 503, CORS); }
  if (!todo.length) return json({ ok: true, queued: 0, cached: texts.length }, 200, CORS);
  const c = container(env);
  if (!c) return json({ ok: false, error: 'tts_unavailable' }, 503, CORS);
  try {
    const target = new URL(request.url); target.pathname = '/warm'; target.search = '';
    const res = await c.fetch(new Request(target.toString(), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ v, s, r, k: wTag, texts: todo }) }));
    const j = await res.json().catch(() => ({}));
    return json({ ok: true, ...j, skipped: texts.length - todo.length }, 200, CORS);
  } catch (e) {
    return json({ ok: false, error: 'container_failed', reason: String((e && e.message) || e).slice(0, 300) }, 502, CORS);
  }
}
/* 🔴 컨테이너가 죽어 있어도 **빨리** 답한다(2026-09-08 실측 8.6초 · 사용자 스샷 「시스템 음성 · 즉시 합성 불가」).
   조각은 R2 에 전량 구워져 있어 컨테이너 없이도 /tts 는 답한다. 그런데 /health 가 죽은 컨테이너를 깨우느라
   8초를 끌면 폰에서 그 요청이 끊기고, 사이트는 그걸 「즉시 합성 죽음」으로 읽어 60초 동안 시스템 음성으로 떨어졌다.
   그래서 컨테이너 물어보기에 시간을 재고(HEALTH_PROBE_MS), 넘으면 그것 없이 답한다.
   사이트에 필요한 것(무엇을 고를 수 있나·표식·R2 있나)은 전부 워커가 아는 값이라 컨테이너와 무관하다. */
function workerMeta(env) {
  const voice_sets = Object.entries(TAGS).map(([tag, v]) => ({ id: `${tag}.${v.rev}`, tag, label: v.label, steps: v.steps }));
  const voice_list = VOICES.map((id) => ({ id, label: VOICE_LABELS[id] || id, sex: VOICE_SEX[id] || 'f', baked: BAKED_VOICES.includes(id) }));
  return { cache: env.TTS_CACHE ? 'r2' : 'none', recipe_worker: RECIPE_TAG, voice_sets, voice_list, worker_ok: true };
}
function handleMeta(env) {
  return json({ ...workerMeta(env), ok: true, available: true, container_probe: false }, 200, CORS);
}

const HEALTH_PROBE_MS = 1200;
async function handleHealth(request, env) {
  const 바탕 = workerMeta(env);
  const c = container(env);
  if (!c) return json({ ...바탕, ok: false, available: false, reason: '컨테이너 바인딩 없음' }, 200, CORS);
  try {
    const target = new URL(request.url); target.pathname = '/health'; target.search = '';
    const 물어봄 = (async () => {
      const r = await c.fetch(new Request(target.toString(), { method: 'GET' }));
      return { r, raw: await r.text().catch(() => '') };
    })();
    const res = await Promise.race([물어봄, new Promise((ok) => setTimeout(() => ok(null), HEALTH_PROBE_MS))]);
    if (!res) return json({ ...바탕, ok: false, available: false, recipe_match: false, container_status: 0, container_body: `컨테이너 응답이 ${HEALTH_PROBE_MS}ms 안에 안 왔다(자는 중이거나 죽음) — 구운 조각은 R2 에서 나온다` }, 200, CORS);
    const { r, raw } = res;
    let j = {}; try { j = JSON.parse(raw); } catch (_) { j = {}; }
    return json({ ...j, ...바탕, ok: !!j.ok, available: !!j.ok, recipe_match: j.recipe === RECIPE_TAG, ...(j.ok ? {} : { container_status: r.status, container_body: raw.slice(0, 200) }) }, 200, CORS);
  } catch (e) {
    return json({ ...바탕, ok: false, available: false, reason: String((e && e.message) || e).slice(0, 300) }, 200, CORS);
  }
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname.startsWith('/reader-assistance/')) return handleReaderAssistanceMedia(request, ctx, assistanceAudioManifest);
    if (request.method === 'OPTIONS' && ['/tts', '/warm', '/meta', '/health', '/api/tts', '/bake', '/render'].includes(url.pathname)) return new Response(null, { status: 204, headers: { ...CORS, 'Access-Control-Max-Age': '86400', 'Access-Control-Allow-Headers': 'Range, Content-Type, Authorization' } });
    if (url.pathname === '/tts') return handleLiveTts(request, env, ctx);
    if (url.pathname === '/warm' && request.method === 'POST') return handleWarm(request, env);
    if (url.pathname === '/render' && request.method === 'POST') return handleRender(request, env, ctx);
    if (url.pathname === '/render' && request.method === 'GET') return handleRenderQuota(env, request);
    if (url.pathname === '/bake' && (request.method === 'GET' || request.method === 'POST')) return handleBake(request, env);
    if (url.pathname === '/bake/put' && (request.method === 'PUT' || request.method === 'POST')) return handleBakePut(request, env);   // PUT 이 엣지에서 403 이 난 적이 있어 POST 도 받는다
    if (url.pathname === '/bake/has' && request.method === 'POST') return handleBakeHas(request, env);
    if (url.pathname === '/bake/prune' && request.method === 'POST') return handleBakePrune(request, env);
    if (url.pathname === '/meta') return handleMeta(env);
    if (url.pathname === '/health') return handleHealth(request, env);
    if (url.pathname === '/api/tts') return handleTts(request, env, ctx);
    const res = await env.ASSETS.fetch(request);
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(SECURITY)) out.headers.set(k, v);
    return out;
  },
};

