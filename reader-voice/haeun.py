"""조문 원문을 「하은」(Supertonic 3 F2 · k2 · 16스텝)으로 읽는다. 조각은 사이트 화면과 같은 함수로 미리 나눠 둔 것이다.
usage: haeun.py KV_DIR PLAN SHARD OF OUT   — 원문은 공개 법령이라 글은 그대로 두고, 소리만 봉인해서 내보낸다."""
import hashlib, json, os, subprocess, sys
from pathlib import Path
kv, plan, n, k, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), int(sys.argv[3]), int(sys.argv[4]), Path(sys.argv[5])
sys.path[:0] = [str(kv / 'server'), str(Path(os.environ['SUPERTONIC_DIR']) / 'py'), str(Path(__file__).resolve().parent)]
import numpy as np, soundfile as sf
import server as S, helper, listen
REDO = 'redo' in sys.argv[2]
M = S.RC.get('k2'); assert M.RECIPE_TAG == 'k2' and S.RC.steps_for('k2') == 16
S.load(); sr = S._tts.sample_rate; made = {}; rep = []
def take(text, r, seed):
    np.random.seed(seed); hard = M.is_sentence_end(text); speed = float(np.clip(1.05 * r * M.unit_speed_mult(0, hard), S.R_MIN, S.R_MAX))
    wav, dur = S._tts._infer([text], ['ko'], S._styles[('k2', 'female')], 16, speed)
    w = np.asarray(wav, np.float32).reshape(-1)[:int(float(np.asarray(dur).reshape(-1)[0]) * sr)]
    return M.shape(w, sr, text, hard)
def tighten(w):
    k = sr // 100; n = len(w) // k; db = 10 * np.log10((w[:n * k].reshape(n, k) ** 2).mean(1) + 1e-12); q = db < db.max() - 45; keep = np.ones(len(w), bool); i = 0
    while i < n:
        j = i
        while j < n and q[j]: j += 1
        if j - i > 60: keep[(i + 25) * k:(j - 25) * k] = False
        i = j + 1
    return w[keep]
def same(t):
    # 소리가 같은 모음(ㅐ·ㅔ, ㅒ·ㅖ, ㅙ·ㅚ·ㅞ)은 같은 것으로 본다
    o = ''
    for c in t.replace('붙이', '부치').replace('죠', '조'):
        n = ord(c) - 0xAC00
        if 0 <= n < 11172: v = n % 588 // 28; c = chr(0xAC00 + n + ({1: 5, 3: 7, 10: 15, 11: 15}.get(v, v) - v) * 28)
        o += c
    return o
def chunk(text, r):
    key = f'{text}|{r}'
    if key in made: return made[key]
    base = int(hashlib.sha256(key.encode()).hexdigest()[:7], 16); han = sum('가' <= c <= '힣' for c in text); good = []; all_ = []
    for t in range(48 if REDO else 12):
        w = take(text, r, base + t); w = tighten(w) if REDO else w; sec = len(w) / sr
        c, e, heard = listen.check(w, sr, text) if han >= 3 else (0, 0, '')
        if REDO and heard: c, e = listen.cer(same(listen.norm(text)), same(listen.norm(heard)))
        hum = M.hum_tail(w, sr) is True; q = listen.longest_quiet(w, sr); h = M.hnr(w, sr)
        fits = .08 * han <= sec <= .32 * han + 1.0; row = (hum, not fits, q > .7, c, -h, t); all_.append((row, w, heard))
        if not hum and fits and q <= .7 and c <= .04 and abs(e) < 2: good.append((row, w, heard))
        if len(good) >= 3 or (t >= 5 and good): break
    pool = good or all_
    best = max(pool, key=lambda x: -x[0][4]) if good else min(pool, key=lambda x: (x[0][0] + x[0][1] + x[0][2], x[0][3]))
    if not good: rep.append({'t': text, 'r': r, 'row': [float(v) for v in best[0]], 'heard': best[2]})
    made[key] = best[1]; return best[1]
ids = list(plan); mine = ids[n * len(ids) // k:(n + 1) * len(ids) // k]; out.mkdir(parents=True); idx = {}
for u in mine:
    parts = []; cs = plan[u]['chunks']
    for i, c in enumerate(cs):
        parts.append(chunk(c['t'], c['r']))
        if i + 1 < len(cs): parts.append(np.zeros(int(sr * (450 if len(c['t']) <= 6 else min(c['p'], 700) if c['p'] else 0) / 1000), np.float32))
    w = np.concatenate(parts); wav = out / 'x.wav'; mp3 = out / f'{u}.mp3'; sf.write(wav, w, sr)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(wav), '-map_metadata', '-1', '-ar', '24000', '-ac', '1', '-c:a', 'libmp3lame', '-b:a', '48k', str(mp3)], check=True); wav.unlink()
    b = mp3.read_bytes(); idx[u] = {'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b), 'ms': round(len(w) / sr * 1000), 'text': hashlib.sha256(plan[u]['src'].encode()).hexdigest()}
(out / 'index.json').write_text(json.dumps(idx)); (out / 'report.json').write_text(json.dumps(rep, ensure_ascii=False))
print('units', len(idx), 'chunks', len(made), 'doubtful', len(rep), 'minutes', round(sum(v['ms'] for v in idx.values()) / 60000, 1))
for r in rep: print('DOUBT', json.dumps(r, ensure_ascii=False))
