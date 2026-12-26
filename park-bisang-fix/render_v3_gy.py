"""Render one lecture MP4 in the 예비전력 TB-001 layout.
usage: render.py SENT_JSON OUTDIR [--timing BP-001.json --audio BP-001.mp3] [--photos DIR]"""
import json, os, re, subprocess, sys, argparse
from PIL import Image, ImageDraw, ImageFont

ap = argparse.ArgumentParser(); ap.add_argument('sb'); ap.add_argument('sent'); ap.add_argument('out')
ap.add_argument('--timing'); ap.add_argument('--audio'); ap.add_argument('--photos')
ap.add_argument('--sans-r', required=True); ap.add_argument('--sans-b', required=True); ap.add_argument('--serif', required=True)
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

sent = json.load(open(a.sent, encoding='utf-8'))
SBJ = json.load(open(a.sb, encoding='utf-8'))
class SB: pass
SB.HEADER = SBJ['header']; SB.PANELS = SBJ['panels']
SB.S = [(st['from'], st['to'], st) for st in SBJ['states']]
PHOTO_KEY = {k: v.get('image', k) for k, v in SBJ['photos'].items()}
GAP = 1.5
if a.timing:
    t = json.load(open(a.timing, encoding='utf-8'))
    sr = t['sample_rate']
    spans = [(x['start_sample'] / sr, x['end_sample'] / sr) for x in t['sentence_timing']]
    total = t['sample_count'] / sr
else:  # estimate: Park Sojeong ~5.7 chars/s, 1.5 s between sentences
    spans, c = [], 0.6
    for s in sent:
        d = max(1.0, len(s.replace(' ', '')) / 5.7 * 1.25)
        spans.append((c, c + d)); c += d + GAP
    total = c
assert len(spans) == len(sent)

def _pieces(d, w, font, width):
    """A word wider than the line breaks after '·' or ',' (then by letter), so nothing runs off the screen."""
    if d.textlength(w, font=font) <= width: return [w]
    parts, cur = [], ''
    for ch in w:
        cur += ch
        if ch in '·,': parts.append(cur); cur = ''
    if cur: parts.append(cur)
    out = []
    for part in parts:
        if d.textlength(part, font=font) <= width: out.append(part); continue
        cur = ''
        for ch in part:
            if cur and d.textlength(cur + ch, font=font) > width: out.append(cur); cur = ''
            cur += ch
        if cur: out.append(cur)
    return out

def wrap(d, text, font, width):
    out, line = [], ''
    for w in text.split(' '):
        ps = _pieces(d, w, font, width)
        for k, piece in enumerate(ps):
            glue = '' if k else ' '
            t = (line + glue + piece) if line else piece
            if d.textlength(t, font=font) <= width: line = t
            else: out.append(line); line = piece
    return [x for x in out if x] + [line]

def slide(st, active=-1, caption=''):
    st = json.loads(json.dumps(st, ensure_ascii=False).replace('ㆍ', '·')); caption = caption.replace('ㆍ', '·')
    im = Image.new('RGB', (W, H), 'white'); d = ImageDraw.Draw(im)
    d.text((72, 60), SB.HEADER[0], font=F('sans_b', 34), fill=GREEN)
    head = SB.HEADER[1]
    if st.get('blank'):  # the lecture title must not give away the blanked answer either
        for i, b in (SB.PANELS[st['left']].get('blank') or {}).items():
            ans = SB.PANELS[st['left']]['lines'][int(i)]; pre, post = b.split('[')[0].strip(), b.split(']')[-1].strip()
            if pre and ans.startswith(pre): ans = ans[len(pre):]
            if post and ans.endswith(post): ans = ans[:-len(post)]
            ans = ans.strip()
            if len(ans) >= 2: head = head.replace(ans, '[ ? ]')
    d.text((288, 60), head, font=F('sans_r', 32), fill=GRAY)
    d.line((72, 146, 1848, 146), fill=LINE, width=2)
    panel = SB.PANELS[st['left']]
    d.line((72, 954, 1848, 954), fill=LINE, width=2)
    if caption:
        cs = 34
        while d.textlength(caption, font=F('sans_r', cs)) > 1760: cs -= 1
        d.text((W // 2, 1003), caption, font=F('sans_r', cs), fill=(52, 60, 62), anchor='mt')
    ptitle, plabel = panel['title'], panel['label']
    if st.get('blank'):  # a quiz state must not show its blanked answer in the panel title or label
        for i, b in (panel.get('blank') or {}).items():
            ans = panel['lines'][int(i)]; pre, post = b.split('[')[0].strip(), b.split(']')[-1].strip()
            if pre and ans.startswith(pre): ans = ans[len(pre):]
            if post and ans.endswith(post): ans = ans[:-len(post)]
            ans = ans.strip()
            if len(ans) >= 2: ptitle, plabel = ptitle.replace(ans, '[ ? ]'), plabel.replace(ans, '[ ? ]')
            core = re.sub(r'(이란|란|은|는|이|가)$', '', re.sub(r'["“”‘’「」\'()]', '', ans).strip())
            if len(core) >= 2 and core == ptitle: ptitle = '[ ? ]'  # e.g. answer '"대테러조사"란' under the title 대테러조사
    d.text((70, 222), plabel, font=F('sans_r', 36), fill=GREEN)
    tsz = 78
    while d.textlength(ptitle, font=F('sans_b', tsz)) > 800: tsz -= 2
    d.text((68, 290), ptitle, font=F('sans_b', tsz), fill=INK)
    lines = panel['lines']
    size = 40
    while max(d.textlength(t, font=F('sans_b', size)) for t in lines) > 790: size -= 1
    while size > 24 and 448 + (len(lines) - 1) * round(size * 1.8) + size + 14 > 935: size -= 1  # keep long panels above the caption line
    pitch = round(size * 1.8); y = 448
    lines = [t.replace('ㆍ', '·') for t in lines]
    for i, ln in enumerate(lines):
        on = i in st['hl']
        if st.get('blank') and str(i) in (panel.get('blank') or {}): ln = panel['blank'][str(i)].replace('ㆍ', '·')
        if on: d.rounded_rectangle((68, y - 12, 886, y + size + 14), radius=8, fill=HL)
        d.text((81, y), ln, font=F('sans_b' if on else 'sans_r', size), fill=GREEN if on else INK)
        y += pitch
    d.line((916, 222, 916, 935), fill=LINE, width=2)
    x0, x1 = 983, 1848; w = x1 - x0
    d.text((x0, 232), st['title'], font=F('sans_b', 56), fill=INK)
    if 'photo' in st:
        box = (982, 390, 1812, 856)
        key = PHOTO_KEY.get(st['photo'], st['photo'])
        p = next((os.path.join(a.photos or '', key + e) for e in ('.jpg', '.png') if a.photos and os.path.exists(os.path.join(a.photos, key + e))), '')
        if p:
            ph = Image.open(p).convert('RGB'); bw, bh = box[2] - box[0], box[3] - box[1]
            r = max(bw / ph.width, bh / ph.height); ph = ph.resize((round(ph.width * r), round(ph.height * r)), Image.LANCZOS)
            x, y = (ph.width - bw) // 2, (ph.height - bh) // 2; im.paste(ph.crop((x, y, x + bw, y + bh)), box[:2])
        else:
            d.rectangle(box, fill=(60, 66, 70))
        label = SBJ['photos'].get(st['photo'], {}).get('label', '재구성 장면')
        if label:
            lf = F('sans_r', 22); tw = d.textlength(label, font=lf)
            d.rounded_rectangle((box[0] + 18, box[3] - 54, box[0] + 42 + tw, box[3] - 18), radius=4, fill=(24, 70, 56))
            d.text((box[0] + 30, box[3] - 36), label, font=lf, fill='white', anchor='lm')
        return im
    if st.get('question'):
        qs = 62
        ql = wrap(d, st['question'], F('serif', qs), w - 20)
        while len(ql) > 4 and qs > 44:                    # 440 + 4 lines x 105 stays above the caption rule
            qs -= 2; ql = wrap(d, st['question'], F('serif', qs), w - 20)
        q = st['question']  # a question that lists choices: no line may stand out
        alt = bool(re.search(r'(까요|나요|인가요|입니까)\s*[,，]', q)) or (q.count('?') >= 2 and bool(re.search(r'[,，/]', q.split('?', 1)[1])))
        for k, ln in enumerate(ql):
            d.text((x0, 440 + k * 105), ln, font=F('serif', qs), fill=GREEN if k == len(ql) - 1 and not alt else INK)
        return im
    items = st['items']; n = len(items)
    if not n: return im
    f = min(1.0, (935 - 372) / (n * 175)); pitch = 175 * f; y = 372
    for k, (head, sub) in enumerate(items):
        on = k == active
        hs, ss = round(50 * f), round(34 * f)
        while d.textlength(head, font=F('sans_b', hs)) > w - 40: hs -= 1
        while sub and d.textlength(sub, font=F('sans_r', ss)) > w - 40: ss -= 1
        if on: d.rounded_rectangle((x0 - 15, y, x1, y + pitch - 12 * f), radius=12, fill=HL)  # room under the second line
        d.text((x0 + 13, y + 26 * f), head, font=F('sans_b', hs), fill=GREEN if on else INK)
        if sub: d.text((x0 + 13, y + 100 * f), sub, font=F('sans_r', ss), fill=GRAY)
        if k < n - 1: d.line((x0 + 7, y + pitch - 13 * f, x1 - 23, y + pitch - 13 * f), fill=LINE, width=2)
        y += pitch
    return im

# shots: state switches at the start of its first sentence
CAP = 44
def chunks(text):
    out, cur = [], ''
    for w in text.split(' '):
        c = (cur + ' ' + w).strip()
        if len(c) <= CAP: cur = c
        else: out.append(cur); cur = w
    return out + [cur]
caps = []  # (start, end, text)
for (s0, s1), text in zip(spans, sent):
    cs = chunks(text); n = sum(len(c) for c in cs); t = s0
    for c in cs:
        dt = (s1 - s0) * len(c) / n; caps.append((t, t + dt, c)); t += dt
def caption_at(t):
    cur = ''
    for c0, c1, c in caps:
        if c0 <= t + 1e-6: cur = c
        else: break
    return cur
cuts = []
for k, (first, last, st) in enumerate(SB.S):
    start = 0.0 if k == 0 else spans[first - 1][0]
    end = total if k == len(SB.S) - 1 else spans[SB.S[k + 1][0] - 1][0]
    acts = []
    for j, sn in enumerate(st.get('at', [])): acts.append((spans[sn - 1][0] if sn > first else start, j))
    times = sorted({start} | {t for t, _ in acts if start <= t < end} | {c0 for c0, _, _ in caps if start < c0 < end})
    for m, t0 in enumerate(times):
        t1 = times[m + 1] if m + 1 < len(times) else end
        act = max([j for t, j in acts if t <= t0 + 1e-6], default=-1)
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
                '-vf', 'fps=6,format=yuv420p', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-tune', 'stillimage',
                '-c:a', 'aac', '-ar', '44100', '-ac', '1', '-b:a', '64k', '-movflags', '+faststart', '-shortest', mp4], check=True)
print(json.dumps({'shots': len(cuts), 'photos': sum('photo' in s for _, _, s in SB.S), 'seconds': round(total, 1)}))
