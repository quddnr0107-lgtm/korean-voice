"""2027년 시행 개정분: 바뀐 문장을 넣고 빼서 강의 음성을 새로 잇는다. usage: splice_law.py VERSION WORK ID...  prints numbers only
kit.seq 의 정수 = 지금 음성의 그 문장, 'nNNN' = 새 녹음. 지금 음성은 읽기만 하고 새 이름으로만 저장한다."""
import hashlib, json, subprocess, sys
from pathlib import Path
import numpy as np
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H))
import window
from splice_fix import SR, pcm, measure
FIXED = set(json.loads((H / 'lessons.json').read_text())); KIT = json.loads(window.get('bisang-fix-kit-v1/shards.json'))['lessons']

def one(ver, lid, work):
    out = f'bisang-audio-{ver}/{lid}'
    if window.exists(out + '.json') and window.exists(out + '.mp3'): print(lid, 'already stored'); return
    k = KIT[lid]; base = f'bisang-audio-v2/{lid}' if lid in FIXED else f'bisang-audio-src-20261219/{lid}'
    meta = json.loads(window.get(base + '.json')); raw = window.get(base + '.mp3'); assert hashlib.sha256(raw).hexdigest() == meta['sha256'], lid
    (work / 'a.mp3').write_bytes(raw); x = pcm(work / 'a.mp3'); T = {t['index']: t for t in meta['sentence_timing']}; n = len(T)
    if n != k['old_count'] or sorted(T) != list(range(1, n + 1)): raise SystemExit(f'{lid}: sentence count {n}')
    if abs(len(x) - meta['sample_count']) > 2400: raise SystemExit(f'{lid}: decoded length differs')
    x = np.concatenate([x[:meta['sample_count']], np.zeros(max(0, meta['sample_count'] - len(x)), np.float32)])
    diff = [i for q, i in zip(k['sent'], k['seq']) if isinstance(i, int) and ''.join(T[i]['text'].split()) != ''.join(q.split())]
    if diff: raise SystemExit(f'{lid}: script differs at {diff[:5]}')
    gaps = [T[i + 1]['start_sample'] - T[i]['end_sample'] for i in range(1, n)]; gap = int(np.median(gaps)); wav = {}
    for w in {i for i in k['seq'] if isinstance(i, str)}: (work / 'w.wav').write_bytes(window.get(f'bisang-fix-wav-v1/{w}.wav')); wav[w] = pcm(work / 'w.wav')
    rms = lambda s: float(20 * np.log10(np.sqrt((s[np.abs(s) > .01] ** 2).mean()) + 1e-9)); lv = [round(rms(s), 1) for s in (np.concatenate([x[t['start_sample']:t['end_sample']] for t in T.values()]), np.concatenate(list(wav.values())))]
    parts, pos, timing, prev = [x[:T[1]['start_sample']]], T[1]['start_sample'], [], None
    for j, (q, i) in enumerate(zip(k['sent'], k['seq']), 1):
        if prev is not None:
            g = x[T[prev]['end_sample']:T[i]['start_sample']] if isinstance(prev, int) and isinstance(i, int) and i == prev + 1 else np.zeros(gap, np.float32)
            parts.append(g); pos += len(g)
        seg = x[T[i]['start_sample']:T[i]['end_sample']] if isinstance(i, int) else wav[i]
        timing.append({**(T[i] if isinstance(i, int) else {}), 'index': j, 'text': q, 'start_sample': pos, 'end_sample': pos + len(seg)}); parts.append(seg); pos += len(seg); prev = i
    parts.append(x[T[n]['end_sample']:]); y = np.concatenate(parts)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', '-', '-map_metadata', '-1', '-c:a', 'libmp3lame', '-b:a', '48k', '-ar', str(SR), '-ac', '1',
                    '-write_xing', '1', str(work / 'o.mp3')], input=y.astype(np.float32).tobytes(), check=True)
    z = pcm(work / 'o.mp3'); mp3 = (work / 'o.mp3').read_bytes()
    if abs(len(z) - len(y)) > 2400: raise SystemExit(f'{lid}: encoded length differs {len(z) - len(y)}')
    old = {k2: v for k2, v in meta.items() if k2 not in ('fixed_sentences', 'squeezed_sentences')}
    old.update(sentence_timing=timing, sample_count=len(y), sha256=hashlib.sha256(mp3).hexdigest(), bytes=len(mp3), new_sentences=[j for j, i in enumerate(k['seq'], 1) if isinstance(i, str)], base=base, fix='bisang-law2027-20261230')
    for c in ('sentence_count', 'sentences'):
        if isinstance(old.get(c), int): old[c] = len(timing)
    s1 = window.put(out + '.mp3', mp3); s2 = window.put(out + '.json', (json.dumps(old, ensure_ascii=False, sort_keys=True) + '\n').encode())
    print('LAW', lid, json.dumps([n, len(timing), len(old['new_sentences']), round(len(x) / SR), round(len(y) / SR), round(gap / SR, 2), lv, len(z) - len(y), measure(z, timing)], separators=(',', ':')), sorted(map(str, meta)), s1, s2, flush=True)

if __name__ == '__main__':
    ver, work = sys.argv[1], Path(sys.argv[2]); work.mkdir(parents=True, exist_ok=True); bad = []
    for lid in sys.argv[3:]:
        try: one(ver, lid, work)
        except SystemExit as e: print('FAILED', e, flush=True); bad.append(lid)
    if bad: raise SystemExit('failed lessons: ' + ','.join(bad))
