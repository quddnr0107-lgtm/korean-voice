"""Put repaired sentences into one lecture's voice, shorten long pauses inside listed sentences, re-measure, store privately.
usage: splice_fix.py VERSION WORK ID...   prints numbers only"""
import hashlib, json, subprocess, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import window
SR, HOP = 24000, 1200
GY = set(json.loads((Path(__file__).parent / 'gy-lessons.json').read_text()))  # 경비지도사 임시 번호

def pcm(path, fmt='f32le', typ=np.float32):
    return np.frombuffer(subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-ac', '1', '-ar', str(SR), '-f', fmt, '-'], capture_output=True, check=True).stdout, typ)

def loud(x):
    k = len(x) // HOP
    return 10 * np.log10((x[:k * HOP].reshape(k, HOP) ** 2).mean(1) + 1e-12) > -40

def squeeze(seg, keep=9, longest=18):
    """Any quiet run over 0.9 s keeps 0.45 s, half at each edge (same rule as the 경비지도사 repair)."""
    if len(seg) < HOP * 12: return seg
    l = loud(seg); cuts, i, n = [], 4, len(l) - 4
    while i < n:
        if l[i]: i += 1; continue
        j = i
        while j < n and not l[j]: j += 1
        if j - i > longest: cuts.append(((i + keep // 2) * HOP, (j - (keep - keep // 2)) * HOP))
        i = j
    out, cur = [], 0
    for a, b in cuts: out.append(seg[cur:a]); cur = b
    return np.concatenate(out + [seg[cur:]])

def trim(x):
    """Drop silence at both ends beyond 50 ms."""
    l = np.flatnonzero(loud(x)); return x[max(0, l[0] - 1) * HOP:(l[-1] + 2) * HOP]

def measure(x, timing):
    bad = []
    for t in timing:
        seg = x[t['start_sample']:t['end_sample']]; l = loud(seg); n = len(t['text'].replace(' ', '')); run = best = 0
        for v in (l[4:-4] if len(l) > 8 else []): run = 0 if v else run + 1; best = max(best, run)
        dur = len(seg) / SR
        if best * .05 >= 2 or (dur > 6 and dur / max(n, 1) > .4) or (n >= 10 and dur < .1 * n): bad.append([t['index'], round(dur, 1), n, round(best * .05, 1)])
    return bad

def one(ver, lid, work):
    out = f'bisang-audio-{ver}/{lid}'
    if window.exists(out + '.json') and window.exists(out + '.mp3'): print(lid, 'already stored'); return
    src = 'bisang-audio-v3' if lid in GY else 'bisang-audio-src-20261219'
    kit = json.loads(window.get(f'bisang-fix-kit-v1/lesson/{lid}.json')); meta = json.loads(window.get(f'{src}/{lid}.json'))
    (work / 'a.mp3').write_bytes(window.get(f'{src}/{lid}.mp3')); x = pcm(work / 'a.mp3')
    if abs(len(x) - meta['sample_count']) > 2400: raise SystemExit(f'{lid}: decoded length differs')
    x = np.concatenate([x[:meta['sample_count']], np.zeros(max(0, meta['sample_count'] - len(x)), np.float32)])
    swap = {int(k): v for k, v in kit['swap'].items()}; sq = set(kit['squeeze']); wav = {}
    for w in set(swap.values()):  # 'n142+n143' = one long sentence recorded in parts, 0.4 s between them
        got = []
        for p in w.split('+'): (work / 'w.wav').write_bytes(window.get(f'bisang-fix-wav-v1/{p}.wav')); got += [trim(pcm(work / 'w.wav')) if '+' in w else pcm(work / 'w.wav'), np.zeros(9600, np.float32)]
        wav[w] = np.concatenate(got[:-1])
    pieces, cur, shift, done, cut = [], 0, 0, [], []
    for t in meta['sentence_timing']:
        a, b = t['start_sample'], t['end_sample']; pieces.append(x[cur:a]); cur = b; seg = x[a:b]
        if t['index'] in swap: seg = wav[swap[t['index']]]; done.append(t['index'])
        elif t['index'] in sq:
            s2 = squeeze(seg)
            if len(s2) < len(seg): seg = s2; cut.append(t['index'])
        pieces.append(seg); t['start_sample'] = a + shift; t['end_sample'] = t['start_sample'] + len(seg); shift += len(seg) - (b - a)
    if sorted(done) != sorted(swap) or sorted(cut) != sorted(sq): raise SystemExit(f'{lid}: swapped {len(done)}/{len(swap)} squeezed {len(cut)}/{len(sq)}')
    y = np.concatenate(pieces + [x[cur:]])
    if meta['sentence_timing'][-1]['end_sample'] != len(y): raise SystemExit(f'{lid}: timing does not close')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', '-', '-map_metadata', '-1', '-c:a', 'libmp3lame', '-b:a', '48k', '-ar', str(SR), '-ac', '1',
                    '-write_xing', '1', str(work / 'o.mp3')], input=y.astype(np.float32).tobytes(), check=True)
    z = pcm(work / 'o.mp3'); mp3 = (work / 'o.mp3').read_bytes()
    if abs(len(z) - len(y)) > 2400: raise SystemExit(f'{lid}: encoded length differs {len(z) - len(y)}')
    meta.update(sample_count=len(y), sha256=hashlib.sha256(mp3).hexdigest(), bytes=len(mp3), fixed_sentences=sorted(done), squeezed_sentences=sorted(cut), fix='bisang-fix-20261226')
    s1 = window.put(out + '.mp3', mp3); s2 = window.put(out + '.json', (json.dumps(meta, ensure_ascii=False, sort_keys=True) + '\n').encode())
    print('FIXED', lid, json.dumps([len(meta['sentence_timing']), len(done), len(cut), round((len(x) - len(y)) / SR, 1), len(z) - len(y), measure(z, meta['sentence_timing'])], separators=(',', ':')), s1, s2, flush=True)

if __name__ == '__main__':
    ver, work = sys.argv[1], Path(sys.argv[2]); work.mkdir(parents=True, exist_ok=True); bad = []
    for lid in sys.argv[3:]:
        try: one(ver, lid, work)
        except SystemExit as e: print('FAILED', e, flush=True); bad.append(lid)
    if bad: raise SystemExit('failed lessons: ' + ','.join(bad))
