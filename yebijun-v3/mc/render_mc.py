"""Delivery copy of tool/render_v3.py: same slides and encoder settings, replaces characters the font lacks, keeps AAC input untouched.
usage: render.py SENT_JSON OUTDIR [--timing BP-001.json --audio BP-001.mp3] [--photos DIR]"""
import json, os, subprocess, sys, argparse
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, os.path.dirname(__file__))

ap = argparse.ArgumentParser(); ap.add_argument('out'); ap.add_argument('--sent')
ap.add_argument('--meta'); ap.add_argument('--manuscript'); ap.add_argument('--audio'); ap.add_argument('--photos'); ap.add_argument('--story', required=True)
ap.add_argument('--sans-r', required=True); ap.add_argument('--sans-b', required=True); ap.add_argument('--serif', required=True); ap.add_argument('--chapters'); ap.add_argument('--number', type=int)
a = ap.parse_args(); a.out = os.path.abspath(a.out)
os.makedirs(a.out, exist_ok=True)
W, H = 1920, 1080
GREEN, INK, GRAY, LINE, HL = (22, 104, 78), (24, 38, 38), (96, 104, 106), (200, 214, 211), (234, 244, 238)

def korean_index(path):
    # .ttc files hold JP/KR/SC/TC faces; pick the Korean one
    for i in range(8):
        try: f = ImageFont.truetype(path, 20, index=i)
        except OSError: break
        if 'KR' in ' '.join(f.getname()): return i
    return 0
IDX = {k: korean_index(getattr(a, k)) for k in ('sans_r', 'sans_b', 'serif')}
_cache = {}
def F(kind, size):
    key = (kind, size)
    if key not in _cache: _cache[key] = ImageFont.truetype(getattr(a, kind), size, index=IDX[kind])
    return _cache[key]

LACK = (('\u223c', '~'), ('\u2024', '·'), ('\u2981', '·'), ('\u2219', '·'), ('\uf000', ''))  # not in Noto Sans CJK KR: they drew as empty boxes
def plain(t):
    for x, y in LACK: t = t.replace(x, y)
    return t
SBJ = json.loads(plain(open(a.story, encoding='utf-8').read()))
if a.number: SBJ['header'][1] = __import__('re').sub(r'^제\d+강', f'제{a.number}강', SBJ['header'][1])
HEADER = SBJ['header']; BLOCKS = SBJ['blocks']
import re
SPLIT = re.compile(r'(?<=[.?!])\s+')
def P(v):  # position: int line or "L.S" (S = sentence within the line, split on . ? ! + space)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer(): return (int(v), 1)
    l, s = str(v).split('.'); return (int(l), int(s))
RAW = [x for x in SBJ['scenes']]
S = [(P(x[0]), x[-1]) for x in RAW]  # [start, state] or legacy [first, last, state]
for k in range(1, len(S)): assert S[k][0] > S[k - 1][0], ('scene order', RAW[k])
GAP = 1.5
if a.meta:  # live Bora metadata: narration_text + segments(start_cp,end_cp,start_s,end_s); sentence unit = text line
    m = json.load(open(a.meta, encoding='utf-8')); text = m['narration_text']
    cps = list(text); sent, ranges, pos = [], [], 0
    for ln in text.split('\n'):
        n = len(ln)
        if ln.strip(): sent.append(ln.strip()); ranges.append((pos, pos + n))
        pos += n + 1
    segs = m['segments']; spans = []
    for lo, hi in ranges:
        hit = [g for g in segs if g['start_cp'] < hi and g['end_cp'] > lo]
        if not hit: raise SystemExit(f'no audio segment for line at cp {lo}')
        spans.append((min(g['start_s'] for g in hit), max(g['end_s'] for g in hit)))
    total = m['total_samples'] / m['sample_rate']
    LINES = [(lo, hi, text[lo:hi]) for lo, hi in ranges]
    def cp_time(cp):
        for g in segs:
            if g['start_cp'] <= cp < g['end_cp']:
                return g['start_s'] + (g['end_s'] - g['start_s']) * (cp - g['start_cp']) / max(1, g['end_cp'] - g['start_cp'])
        nxt = [g['start_s'] for g in segs if g['start_cp'] >= cp]
        return min(nxt) if nxt else total
    MS_MAP = None  # storyboard positions refer to the manuscript; map them onto the live audio text when the two differ
    if a.manuscript:
        mlines = [l.strip() for l in open(a.manuscript, encoding='utf-8').read().split('\n') if l.strip()]
        if SBJ.get('lines') and SBJ['lines'] != len(mlines): raise SystemExit(f"storyboard lines {SBJ['lines']} != manuscript lines {len(mlines)}")
        if mlines != sent:
            import difflib
            MJ, AJ = '\n'.join(mlines), '\n'.join(sent)
            mst = [0]
            for l in mlines: mst.append(mst[-1] + len(l) + 1)
            ast_ = [0]
            for l in sent: ast_.append(ast_[-1] + len(l) + 1)
            blocks = [b for b in difflib.SequenceMatcher(None, MJ, AJ, autojunk=False).get_matching_blocks() if b.size]
            def MS_MAP(line, k):
                body = mlines[line - 1]; parts = SPLIT.split(body); k = min(k, len(parts)); o = 0
                for q in parts[:k - 1]: o = body.index(q, o) + len(q)
                mcp = mst[line - 1] + body.index(parts[k - 1], o)
                best = None
                for bl in blocks:
                    if bl.a <= mcp: best = bl
                    else: break
                acp = 0 if best is None else (best.b + mcp - best.a if mcp < best.a + best.size else best.b + best.size)
                i = max(j for j in range(len(sent)) if ast_[j] <= acp)
                raw = LINES[i][2]; lead = len(raw) - len(raw.lstrip())
                return i, LINES[i][0] + lead + min(acp - ast_[i], len(sent[i]))
            print(f'note: manuscript differs from live audio ({len(mlines)} vs {len(sent)} lines); positions mapped by text', file=sys.stderr)
    elif SBJ.get('lines') and SBJ['lines'] != len(sent): raise SystemExit(f"storyboard lines {SBJ['lines']} != audio lines {len(sent)}")
else:  # estimate: ~5.7 chars/s, 1.5 s between sentences
    sent = json.load(open(a.sent, encoding='utf-8'))
    spans, c = [], 0.6
    for s in sent:
        d = max(1.0, len(s.replace(' ', '')) / 5.7 * 1.25)
        spans.append((c, c + d)); c += d + GAP
    total = c
    LINES, pos = [], 0
    for t in sent: LINES.append((pos, pos + len(t), t)); pos += len(t) + 1
    def cp_time(cp):
        for (lo, hi, t), (s0, s1) in zip(LINES, spans):
            if lo <= cp <= hi: return s0 + (s1 - s0) * (cp - lo) / max(1, hi - lo)
        return total
assert len(spans) == len(sent)
def sent_off(line, k):  # char offset of sentence k (1-based) inside a line's raw text
    raw = LINES[line - 1][2]; lead = len(raw) - len(raw.lstrip()); body = raw.strip()
    parts = SPLIT.split(body)
    if k < 1: raise SystemExit(f'line {line}: sentence {k}')
    if k > len(parts):  # live audio text splits this line into fewer sentences than the manuscript: stay inside the last one
        over = k - len(parts); last = parts[-1]
        print(f'warn: line {line} has {len(parts)} sentences in the live audio, storyboard asks {k}', file=sys.stderr)
        return lead + len(body) - len(last) + min(len(last) - 1, over * len(last) // (over + 1))
    o = lead
    for q in parts[:k - 1]:
        o = raw.index(q, o) + len(q)
    return raw.index(parts[k - 1], o)
def T(pos):
    line, k = pos
    if a.meta and MS_MAP:
        i, cp = MS_MAP(line, k)
        return spans[i][0] if cp <= LINES[i][0] + len(LINES[i][2]) - len(LINES[i][2].lstrip()) else max(spans[i][0], cp_time(cp))
    if not 1 <= line <= len(LINES): raise SystemExit(f'line {line} out of range')
    if k == 1: return spans[line - 1][0]
    return max(spans[line - 1][0], cp_time(LINES[line - 1][0] + sent_off(line, k)))

if a.chapters:  # chapter list only: [start seconds, scene title] at every title change; no rendering
    ch = []
    for k, (first, st) in enumerate(S):
        t = 0.0 if k == 0 else T(first)
        title = st.get('title', '').replace('ㆍ', '·').strip()
        if not title or (ch and ch[-1][1] == title): continue
        if ch and round(t, 2) <= ch[-1][0]: ch[-1][1] = title
        else: ch.append([round(t, 2), title])
    assert ch and ch[0][0] == 0.0 and all(ch[i][0] < ch[i + 1][0] for i in range(len(ch) - 1)), ch
    json.dump({'chapters': ch, 'seconds': round(total, 2)}, open(a.chapters, 'w', encoding='utf-8'), ensure_ascii=False)
    print(json.dumps({'chapters': len(ch), 'seconds': round(total, 1)})); sys.exit(0)

def wrap(d, text, font, width):
    out, line = [], ''
    for w in text.split(' '):
        t = (line + ' ' + w).strip()
        if d.textlength(t, font=font) <= width: line = t
        else: out.append(line); line = w
    return out + [line]

def slide(st, active=-1, caption=''):
    st = json.loads(json.dumps(st, ensure_ascii=False).replace('ㆍ', '·')); caption = caption.replace('ㆍ', '·')
    caption = plain(caption)
    im = Image.new('RGB', (W, H), 'white'); d = ImageDraw.Draw(im)
    d.text((72, 60), HEADER[0], font=F('sans_b', 34), fill=GREEN)
    d.text((288, 60), HEADER[1], font=F('sans_r', 32), fill=GRAY)
    d.line((72, 146, 1848, 146), fill=LINE, width=2)
    blk = BLOCKS[st['left']]
    d.line((72, 954, 1848, 954), fill=LINE, width=2)
    if caption:
        cs = 34
        while d.textlength(caption, font=F('sans_r', cs)) > 1760: cs -= 1
        d.text((W // 2, 1003), caption, font=F('sans_r', cs), fill=(52, 60, 62), anchor='mt')
    d.text((70, 222), blk['label'], font=F('sans_r', 36), fill=GREEN)
    tf = 78
    while d.textlength(blk['title'], font=F('sans_b', tf)) > 820: tf -= 2
    d.text((68, 290), blk['title'], font=F('sans_b', tf), fill=INK)
    lines = blk['lines']
    size = 40
    while max(d.textlength(t, font=F('sans_b', size)) for t in lines) > 790: size -= 1
    size = min(size, max(26, int(470 / (len(lines) * 1.8))))
    pitch = round(size * 1.8); y = 448
    lines = [t.replace('ㆍ', '·') for t in lines]
    for i, ln in enumerate(lines):
        on = i in st['hl']
        bl = st.get('blank')
        if isinstance(bl, dict) and bl.get('line') == i and bl.get('word'): ln = ln.replace(bl['word'].replace('ㆍ', '·'), '[' + ' ' * max(6, 2 * len(bl['word'])) + ']', 1)
        elif bl is True and str(i) in blk.get('blank', {}): ln = blk['blank'][str(i)].replace('ㆍ', '·')
        if on: d.rounded_rectangle((68, y - 12, 886, y + size + 14), radius=8, fill=HL)
        d.text((81, y), ln, font=F('sans_b' if on else 'sans_r', size), fill=GREEN if on else INK)
        y += pitch
    d.line((916, 222, 916, 935), fill=LINE, width=2)
    x0, x1 = 983, 1848; w = x1 - x0
    d.text((x0, 232), st['title'], font=F('sans_b', 56), fill=INK)
    if 'photo' in st:
        box = (982, 390, 1812, 856)
        p = os.path.join(a.photos or '', st['photo'])
        if a.photos and os.path.exists(p):
            ph = Image.open(p).convert('RGB'); bw, bh = box[2] - box[0], box[3] - box[1]
            if st.get('fit'):
                r = min(bw / ph.width, bh / ph.height); ph = ph.resize((round(ph.width * r), round(ph.height * r)), Image.LANCZOS)
                im.paste(ph, (box[0] + (bw - ph.width) // 2, box[1] + (bh - ph.height) // 2))
            else:
                r = max(bw / ph.width, bh / ph.height); ph = ph.resize((round(ph.width * r), round(ph.height * r)), Image.LANCZOS)
                x, y = (ph.width - bw) // 2, (ph.height - bh) // 2; im.paste(ph.crop((x, y, x + bw, y + bh)), box[:2])
        else:
            d.rectangle(box, fill=(60, 66, 70))
        if st.get('label'):
            lf = F('sans_r', 22); tw = d.textlength(st['label'], font=lf)
            d.rounded_rectangle((box[0] + 18, box[3] - 54, box[0] + 42 + tw, box[3] - 18), radius=4, fill=(24, 70, 56))
            d.text((box[0] + 30, box[3] - 36), st['label'], font=lf, fill='white', anchor='lm')
        return im
    if st.get('question'):
        qs = 62
        ql = wrap(d, st['question'], F('serif', qs), w - 20)
        for k, ln in enumerate(ql):
            d.text((x0, 440 + k * 105), ln, font=F('serif', qs), fill=GREEN if k == len(ql) - 1 else INK)
        return im
    items = st['items']; n = len(items)
    if not n: return im
    f = min(1.0, (935 - 372) / (n * 175)); pitch = 175 * f; y = 372
    for k, (head, sub) in enumerate(items):
        on = k == active
        hs, ss = round(50 * f), round(34 * f)
        while d.textlength(head, font=F('sans_b', hs)) > w - 40: hs -= 1
        while sub and d.textlength(sub, font=F('sans_r', ss)) > w - 40: ss -= 1
        if on: d.rounded_rectangle((x0 - 15, y, x1, y + pitch - 18 * f), radius=12, fill=HL)
        d.text((x0 + 13, y + 26 * f), head, font=F('sans_b', hs), fill=GREEN if on else INK)
        if sub: d.text((x0 + 13, y + 100 * f), sub, font=F('sans_r', ss), fill=GRAY)
        if k < n - 1: d.line((x0 + 7, y + pitch - 13 * f, x1 - 23, y + pitch - 13 * f), fill=LINE, width=2)
        y += pitch
    return im

# shots: state switches at the start of its first sentence
CAP = 44
def chunks(text):  # balanced pieces of at most ~CAP chars (no one-word tail)
    import math
    n = max(1, math.ceil(len(text) / CAP)); goal = len(text) / n
    out, cur = [], ''
    for w in text.split(' '):
        c = (cur + ' ' + w).strip()
        if cur and len(out) < n - 1 and (len(c) > CAP or len(c) > goal * 1.08): out.append(cur); cur = w
        else: cur = c
    return out + [cur]
caps = []  # (start, end, text)
for li, ((s0, s1), text) in enumerate(zip(spans, sent)):
    lo, hi, raw = LINES[li]; o = len(raw) - len(raw.lstrip())
    cs = []
    for q in SPLIT.split(raw.strip()): cs += chunks(q)
    starts = []
    for c in cs:
        o = raw.index(c.split(' ')[0], o); starts.append(max(s0, cp_time(lo + o)) if starts else s0); o += 1
    for j, c in enumerate(cs):
        caps.append((starts[j], starts[j + 1] if j + 1 < len(cs) else s1, c))
def caption_at(t):
    cur = ''
    for c0, c1, c in caps:
        if c0 <= t + 1e-6: cur = c
        else: break
    return cur
cuts = []
for k, (first, st) in enumerate(S):
    start = 0.0 if k == 0 else T(first)
    end = total if k == len(S) - 1 else T(S[k + 1][0])
    acts = []
    for j, at in enumerate(st.get('at', [])):
        pos, idx = (at[0], at[1]) if isinstance(at, list) else (at, j)
        t = T(P(pos)); acts.append((t if P(pos) > first else start, idx))
    times = sorted({start} | {t for t, _ in acts if start <= t < end} | {c0 for c0, _, _ in caps if start < c0 < end})
    for m, t0 in enumerate(times):
        t1 = times[m + 1] if m + 1 < len(times) else end
        past = [(t, j) for t, j in acts if t <= t0 + 1e-6]
        act = max(past)[1] if past else -1
        p = os.path.join(a.out, f'shot{k:02}_{m:02}.png'); slide(st, act, caption_at(t0)).save(p); cuts.append((p, t1 - t0))
with open(os.path.join(a.out, 'shots.txt'), 'w') as f:
    for p, dur in cuts: f.write(f"file '{p}'\nduration {dur:.3f}\n")
    f.write(f"file '{cuts[-1][0]}'\n")

def ts(x):
    ms = round(x * 1000); return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'
with open(os.path.join(a.out, 'sub.srt'), 'w', encoding='utf-8') as f:
    for i, ((s0, s1), s) in enumerate(zip(spans, sent), 1):
        f.write(f'{i}\n{ts(s0)} --> {ts(s1)}\n{s}\n\n')

audio = ['-i', a.audio] if a.audio else ['-f', 'lavfi', '-t', f'{total:.3f}', '-i', 'anullsrc=r=44100:cl=mono']
mp4 = os.path.join(a.out, 'lecture.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', os.path.join(a.out, 'shots.txt'), *audio,
                '-map', '0:v', '-map', '1:a',
                '-vf', 'format=yuv420p,fps=24', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-tune', 'stillimage',
                *(['-c:a', 'copy'] if a.audio.endswith('.m4a') else ['-c:a', 'aac', '-ar', '44100', '-ac', '1', '-b:a', '128k']), '-movflags', '+faststart', '-shortest', mp4], check=True)
print(json.dumps({'shots': len(cuts), 'scenes': len(S), 'photos': sum('photo' in s for _, s in S), 'seconds': round(total, 1)}))
