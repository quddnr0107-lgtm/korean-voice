"""보조설명을 박소정 음성으로 읽는다(고정 제작기 9729621e). usage: park.py ITEMS_JSON MODEL OUT MAX_MINUTES
로그에는 번호와 숫자만 찍는다. 문장마다 두 인식기로 들어 보고, 걸리면 다른 시드로 다시 뽑는다."""
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np, soundfile as sf, torch
import synthesize_park_sojeong as synth
import listen, spoken
items = json.loads(Path(sys.argv[1]).read_text()); out = Path(sys.argv[3]); limit = float(sys.argv[4]) * 60; t0 = time.time()
profile = synth.load_profile(); synth.verify_model(Path(sys.argv[2]), profile); model = synth.load_model(Path(sys.argv[2]), profile); norm = synth.normalizer(profile).normalize
seed_fn = torch.manual_seed; out.mkdir(parents=True); idx = {}; rep = []
def take(text, seed):
    torch.manual_seed = lambda _s: seed_fn(seed)
    try: return np.asarray(synth.generate_chunk(model, text, profile)[0], np.float32)
    finally: torch.manual_seed = seed_fn
def trim(w):
    k = 240; n = len(w) // k; db = 10 * np.log10((w[:n * k].reshape(n, k) ** 2).mean(1) + 1e-12); i = np.flatnonzero(db > db.max() - 45)
    return w[max(0, i[0] * k - 1200):min(len(w), (i[-1] + 1) * k + 2400)]
def tighten(w):
    k = 240; n = len(w) // k; db = 10 * np.log10((w[:n * k].reshape(n, k) ** 2).mean(1) + 1e-12); q = db < db.max() - 50; keep = np.ones(len(w), bool); i = 0
    while i < n:
        j = i
        while j < n and q[j]: j += 1
        if j - i > 70: keep[(i + 30) * k:(j - 30) * k] = False
        i = j + 1
    return w[keep]
def level(src, dst):
    e = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-i', str(src), '-af', 'ebur128', '-f', 'null', '-'], capture_output=True, text=True).stderr
    v = float(re.findall(r'I:\s+(-?[\d.]+) LUFS', e)[-1]); g = max(-6, min(6, -18.7 - v)) if v > -60 else 0
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(src), '-af', f'volume={g:.2f}dB,alimiter=limit=0.87:attack=3:release=60:level=disabled', '-map_metadata', '-1', '-ar', '24000', '-ac', '1', '-c:a', 'libmp3lame', '-b:a', '48k', str(dst)], check=True)
def sentence(text, more=False):
    han = sum('가' <= c <= '힣' for c in text); commas = text.count(',') + text.count('·'); all_ = []
    for seed in ((5192, 5301, 5302, 5303, 5304, 5305) if not more else range(5401, 5413)):
        try: w = tighten(trim(take(text, seed)))
        except Exception as e: continue
        sec = len(w) / 24000; q = listen.longest_quiet(w, 24000); c, e, heard = listen.check(w, 24000, text)
        bad = (q > 1.1) + (not .10 * han <= sec <= .27 * han + 1.2 + .3 * commas) + (abs(e) >= 2) + (c > .05); all_.append(((bad, c, seed), w, [round(sec, 2), round(q, 2), round(c, 3), e], heard))
        if not bad: break
    if not all_: raise RuntimeError('no take')
    return min(all_, key=lambda x: x[0])
for it in items:
    if time.time() - t0 > limit: break
    parts = []; notes = []
    try:
        for s in spoken.sentences(it['text']):
            text = spoken.say(s, norm); b = sentence(text)
            if it.get('more') and b[0][0]:
                # 다시 읽기: 씨앗을 더 써 보고, 영문 약자는 글자 그대로도 읽혀 본다
                tries = [b, sentence(text, True)]; keep = []
                t2 = spoken.say(re.sub(r'[A-Z]{2,}', lambda m: keep.append(m[0]) or f'가나{"다" * len(keep)}라', s), norm)
                for i in range(len(keep), 0, -1): t2 = t2.replace(f'가나{"다" * i}라', keep[i - 1])
                if keep: tries.append(sentence(t2, True))
                b = min(tries, key=lambda x: x[0])
            parts += ([np.zeros(12000, np.float32)] if parts else []) + [b[1]]
            if b[0][0]: notes.append({'seed': b[0][2], 'm': b[2], 'heard': b[3], 'spoken': text})
    except Exception as e: print('FAILED', it['id'], type(e).__name__, flush=True); continue
    w = np.concatenate(parts); wav = out / 'x.wav'; mp3 = out / (it['id'] + '.mp3'); sf.write(wav, w * (.89 / max(.01, float(np.abs(w).max()))), 24000)
    level(wav, mp3); wav.unlink()
    b = mp3.read_bytes(); idx[it['id']] = {'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b), 'ms': round(len(w) / 24), 'text': hashlib.sha256(it['text'].encode()).hexdigest()}
    if notes: rep.append({'id': it['id'], 'notes': notes})
    print('OK', it['id'][:16], round(len(w) / 24000, 1), [n['m'] for n in notes], round(time.time() - t0), flush=True)
(out / 'index.json').write_text(json.dumps(idx)); (out / 'report.json').write_text(json.dumps(rep, ensure_ascii=False)); print('clips', len(idx), 'of', len(items), 'doubtful', len(rep))
