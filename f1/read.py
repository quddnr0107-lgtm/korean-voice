"""Supertonic 3 F1 로 짧은 글을 읽는다. usage: read.py ITEMS.json OUT  — ITEMS=[{id,units:[{t,speed,pause}]}]. 로그에는 글을 찍지 않는다."""
import hashlib, json, os, subprocess, sys
from pathlib import Path
sys.path[:0] = [str(Path(os.environ['SUPERTONIC_DIR']) / 'py'), str(Path(__file__).resolve().parent)]
import numpy as np, soundfile as sf
import helper, listen
S = Path(os.environ['SUPERTONIC_DIR']); items = json.loads(Path(sys.argv[1]).read_text()); out = Path(sys.argv[2]); out.mkdir(parents=True)
tts = helper.load_text_to_speech(str(S / 'onnx'), False); st = helper.load_voice_style([str(S / 'voice_styles/F1.json')]); sr = tts.sample_rate
def take(t, speed, seed):
    np.random.seed(seed); w, d = tts._infer([t], ['ko'], st, 16, speed)
    w = np.asarray(w, np.float32).reshape(-1)[:int(float(np.asarray(d).reshape(-1)[0]) * sr)]
    k = sr // 100; n = len(w) // k; db = 10 * np.log10((w[:n * k].reshape(n, k) ** 2).mean(1) + 1e-12); i = np.flatnonzero(db > db.max() - 45)
    w = w[max(0, i[0] * k - k * 4):(i[-1] + 1) * k + k * 6].copy(); f = np.linspace(0, 1, k, dtype=np.float32); w[:k] *= f; w[-k:] *= f[::-1]
    return w
rep = {}
for it in items:
    parts = []; rep[it['id']] = []
    for ui, u in enumerate(it['units']):
        got = []
        for seed in range(10):
            w = take(u['t'], u['speed'], 7000 + 100 * ui + seed); c, e, heard = listen.check(w, sr, u['t']); q = listen.longest_quiet(w, sr)
            sf.write(out / f"{it['id']}.u{ui}.s{seed}.flac", w, sr); got.append((c, q > .75, abs(e), seed, w, heard))
        b = min(got, key=lambda x: (x[1], round(x[0], 2), x[2])); rep[it['id']].append({'u': ui, 'seed': b[3], 'cer': b[0], 'sec': len(b[4]) / sr, 'all': [[g[3], g[0], bool(g[1]), len(g[4]) / sr, g[5]] for g in got]})
        print(it['id'], ui, 'seed', b[3], 'cer', round(b[0], 3), 'sec', round(len(b[4]) / sr, 2), flush=True)
        parts += [b[4] * (.107 / (np.sqrt((b[4] ** 2).mean()) + 1e-9)), np.zeros(int(sr * u['pause'] / 1000), np.float32)]
    w = np.concatenate(parts); w *= min(1, .89 / np.abs(w).max()); sf.write(out / 'x.wav', w, sr)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(out / 'x.wav'), '-map_metadata', '-1', '-ar', '44100', '-ac', '1', '-c:a', 'libmp3lame', '-q:a', '3', str(out / f"{it['id']}.mp3")], check=True); (out / 'x.wav').unlink()
(out / 'report.json').write_text(json.dumps(rep, ensure_ascii=False))
