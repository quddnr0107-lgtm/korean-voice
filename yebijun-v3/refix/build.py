"""Pick the best takes and turn units / trims into sample-exact edits plus the new timing record. Used locally and in the job."""
import difflib, json, os, subprocess, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from apply import RATE, pcm, splice
H = 441

def env(x): n = len(x) // H; return 20 * np.log10(np.sqrt((x[:n * H].astype('f8').reshape(-1, H) ** 2).mean(1)) + 1e-6)
def runs(m): return np.flatnonzero(np.diff(np.r_[0, m.astype(int), 0])).reshape(-1, 2)
def quiet_mid(e, t0, t1):
    a, b = max(0, int(t0 * 100)), min(len(e), int(t1 * 100)); q = max(runs(e[a:b] < -45), key=lambda r: r[1] - r[0], default=None)
    return None if q is None or q[1] - q[0] < 8 else (int((2 * a + q[0] + q[1]) // 2), (a + q[0], a + q[1]))
def compact(p, lim=1.3, tgt=.7):  # shorten long pauses inside a new take
    e = env(p); out = []; cur = 0
    for a, b in runs(e < -42):
        if a == 0 or b >= len(e) - 1 or b - a < lim * 100: continue
        k = int(tgt * 50); out.append(p[cur:(a + k) * H]); cur = (b - k) * H
    return np.concatenate(out + [p[cur:]])

def verdict(q):  # q: one take's scores; None = unusable, else lower is better
    dl = min(q['zf'][1][0], q['sv'][1][0]); ins = min(q['zf'][2][0], q['sv'][2][0]); cer = min(q['zf'][0], q['sv'][0])
    if dl >= 3 or ins >= 3 or cer > .15 or q['noise'] >= .55: return None
    return cer * 2 + (q['zf'][0] + q['sv'][0]) / 2 + .05 * (dl + ins) + .02 * max(0, q['pause'] - 1.3) + (abs(q['f0'] / q['f0ref'] - 1) if q.get('f0ref') and q['f0'] else 0) + (.02 * max(0, abs(q['rms'] - q['rmsref']) - 1.5) if q.get('rmsref') else 0)

def odd(qs, ref):  # per take: characters both recognizers miss while most other takes get them right
    def wrong(h): return set(range(len(ref))) - {i + k for i, j, n in difflib.SequenceMatcher(None, ref, h, autojunk=False).get_matching_blocks() for k in range(n)}
    E = [wrong(q['zf'][3]) & wrong(q['sv'][3]) for q in qs]
    return [sum(1 for c in e if sum(c not in f for m, f in enumerate(E) if m != n) >= (len(E) - 1) * .5) if len(E) > 1 else 0 for n, e in enumerate(E)]
def rank(qs, ref):  # usable takes, best first
    return sorted(((verdict(q) + .05 * o, q['path']) for q, o in zip(qs, odd(qs, ref)) if verdict(q) is not None))
def groups(meta, src, units, plan_units):
    """[(old_lo, old_hi, [new units])] plus unit map; old segments follow meta, new units follow the current manuscript"""
    text = meta['narration_text']; S = meta['segments']
    a = [text[g['start_cp']:(S[k + 1]['start_cp'] if k + 1 < len(S) else len(text))].strip() for k, g in enumerate(S)]
    b = [src[u['start_cp']:(plan_units[k + 1]['start_cp'] if k + 1 < len(plan_units) else len(src))].strip() for k, u in enumerate(plan_units)]
    if a == b: same = {k: k for k in range(len(a))}; rep = []
    else:
        same, rep = {}, []
        for t, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if t == 'equal': same.update({j1 + z: i1 + z for z in range(i2 - i1)})
            else: rep.append((i1, i2, list(range(j1, j2))))
    want = set(units); need = {j for _, _, js in rep for j in js}; assert need <= want, sorted(need - want)
    rep += [(same[j], same[j] + 1, [j]) for j in sorted(want - need)]; rep.sort(); out = []
    for lo, hi, js in rep:
        if out and out[-1][1] == lo: out[-1] = (out[-1][0], hi, out[-1][2] + js)
        else: out.append((lo, hi, js))
    return out, same

def build(ident, x, meta, src, plan_units, units, takes, trims, outdir):
    """takes: {unit: path}; trims: [{a,b,fill,...}]; writes outdir/edits/ID.json, patches/, meta/ID.json; returns (audio, log)"""
    T = meta['total_samples']; x = x[:T] if len(x) >= T else np.r_[x, np.zeros(T - len(x), 'f4')]
    e = env(x); S = meta['segments']; ed, log, where = [], [], {}; n = len(plan_units or [])
    gs, same = groups(meta, src, units, plan_units) if units else ([], {k: k for k in range(len(S))})
    para = lambda u: u + 1 >= n or plan_units[u]['paragraph_id'] != plan_units[u + 1]['paragraph_id']  # paragraph break after unit u
    os.makedirs(f'{outdir}/patches', exist_ok=True); os.makedirs(f'{outdir}/edits', exist_ok=True); os.makedirs(f'{outdir}/meta', exist_ok=True)
    for lo, hi, js in gs:
        if lo == hi:  # pure insertion between lo-1 and lo
            m = quiet_mid(e, S[lo - 1]['end_s'] - .35, S[lo]['start_s'] + .35); L = R = m
        else:
            L = (0, (0, 0)) if lo == 0 else quiet_mid(e, S[lo - 1]['end_s'] - .35, S[lo]['start_s'] + .35)
            R = (len(x) // H, (len(x) // H,) * 2) if hi == len(S) else quiet_mid(e, S[hi - 1]['end_s'] - .35, S[hi]['start_s'] + .35)
        if L is None or R is None: raise SystemExit(f'{ident}: no silence at the edge of units {js}')
        fill, pos, here = [], 0, []
        for z, j in enumerate(js):
            p = compact(pcm(takes[j])); name = f'{ident}.u{j:04d}.flac'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(RATE), '-ac', '1', '-i', 'pipe:0', '-c:a', 'flac', '-sample_fmt', 's16', f'{outdir}/patches/{name}'], input=p.astype('<f4').tobytes(), check=True)
            gap = .35 if j == 0 or para(j - 1) else .18; have = (L[0] - L[1][0]) * .01 if z == 0 else .12
            q = max(0, round((gap + .12 - have) * RATE)) if j else 0
            if q: fill.append({'z': q}); pos += q
            fill.append({'p': name}); here.append((j, pos, pos + len(p))); pos += len(p)
        if not js:  # pure deletion: one ordinary pause stays between the neighbours
            nxt = min(j for j, o in same.items() if o == hi) if hi < len(S) else None
            q = max(0, round(((.35 if nxt is None or para(nxt - 1) else .18) + .24 - (L[0] - L[1][0] + R[1][1] - R[0]) * .01) * RATE))
            if q: fill.append({'z': q})
        elif hi < len(S):
            q = max(0, round(((.35 if para(js[-1]) else .18) + .12 - (R[1][1] - R[0]) * .01) * RATE))
            if q: fill.append({'z': q})
        a, b = L[0] * H, min(len(x), R[0] * H); ed.append(dict(a=int(a), b=int(b), fill=fill, why='재녹음', units=js)); where[int(a)] = here
    for t in trims:
        if any(t['a'] < q['b'] and t['b'] > q['a'] for q in ed if q['why'] == '재녹음'): log.append(('재녹음에 포함', ident, t.get('t'))); continue
        ed.append(dict(a=t['a'], b=t['b'], fill=t['fill'], why=t['kind'], t=t['t']))
    ed.sort(key=lambda q: q['a']); keep = []
    for q in ed:
        if keep and q['a'] < keep[-1]['b']: log.append(('겹침', ident, q['why'], q.get('t'))); continue
        keep.append(q)
    y, at = splice(x, keep, f'{outdir}/patches'); segs = {}; cur = shift = 0
    for q in keep:  # start of every fill in the new audio
        start = q['a'] + shift; size = sum(z['z'] if 'z' in z else len(pcm(f"{outdir}/patches/{z['p']}")) for z in q['fill'])
        for j, p0, p1 in where.get(q['a'], []) if q['why'] == '재녹음' else []: segs[j] = ((start + p0) / RATE, (start + p1) / RATE)
        shift += size - (q['b'] - q['a'])
    cps = [(u['start_cp'], u['end_cp']) for u in plan_units] if units and src != meta['narration_text'] and src.strip() != meta['narration_text'].strip() else None
    out = []
    for j in range(n if units else len(S)):
        if j in segs: s0, s1 = segs[j]
        else: g = S[same[j]]; s0, s1 = at(g['start_s'] * RATE) / RATE, at(g['end_s'] * RATE) / RATE
        c0, c1 = cps[j] if cps else (S[same.get(j, j)]['start_cp'], S[same.get(j, j)]['end_cp'])
        out.append(dict(start_cp=c0, end_cp=c1, start_s=s0, end_s=s1))
    for p, q in zip(out, out[1:]):
        if p['end_s'] > q['start_s']: assert p['end_s'] - q['start_s'] < .5, (ident, p, q); p['end_s'] = q['start_s']
    out[-1]['end_s'] = len(y) / RATE; assert all(p['start_s'] < p['end_s'] for p in out), ident
    rec = dict(narration_text=src if cps else meta['narration_text'], segments=out, total_samples=len(y), sample_rate=RATE)
    json.dump(keep, open(f'{outdir}/edits/{ident}.json', 'w'), ensure_ascii=False, default=int); json.dump(rec, open(f'{outdir}/meta/{ident}.json', 'w', encoding='utf-8'), ensure_ascii=False)
    return y, log
