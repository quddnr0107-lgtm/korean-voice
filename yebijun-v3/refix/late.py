"""In the job: choose takes by recognition, build this lesson's edits. usage: late.py ID IN_DIR BASE_WAV META TAKES_DIR"""
import glob, json, os, shutil, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import score, build
from apply import pcm
ident, ind, wav, meta, takes = sys.argv[1:6]
L = json.load(open(f'{ind}/late.json', encoding='utf-8')); m = json.load(open(meta, encoding='utf-8')); rec = score.recs(); w16 = score.wav(wav)
same = build.groups(m, L['src'], L['units'], L['plan_units'])[1]; pick = {}
for k in L['units']:
    j = same.get(k) if k in same else min(len(m['segments']) - 1, k); f0, rms = score.refs(w16, m['segments'], j)
    q = score.score(sorted(glob.glob(f'{takes}/{ident}.u{k:04d}.s*.flac')), L['spoken'][str(k)], rec, f0, rms); v = [(build.verdict(z), z) for z in q]
    good = sorted((a, z['path']) for a, z in v if a is not None); print(ident, k, 'takes', len(q), 'usable', len(good), 'best', round(good[0][0], 3) if good else None, flush=True)
    if not good:  # nothing clean: keep the closest one and say so
        z = min(q, key=lambda z: min(z['zf'][0], z['sv'][0])); good = [(9, z['path'])]; print(ident, k, 'NEEDS REVIEW', z['zf'][:3], z['sv'][:3])
    pick[k] = good[0][1]
_, log = build.build(ident, pcm(wav), m, L['src'], L['plan_units'], L['units'], pick, L['trims'], f'{ind}/b')
os.replace(f'{ind}/b/edits/{ident}.json', f'{ind}/edits.json'); os.replace(f'{ind}/b/meta/{ident}.json', f'{ind}/override.json')
shutil.rmtree(f'{ind}/patches', ignore_errors=True); os.replace(f'{ind}/b/patches', f'{ind}/patches'); print(ident, 'edits ready', len(log))
