"""Render one 경비지도사 lecture video on a public runner without leaving its content anywhere public.
usage: python3 render_one.py ID WORKDIR FONTDIR
Inputs come from the private 경비지도사 window with a GitHub OIDC token (no stored secret):
storyboard (kit/<ID>.json), photos, the finished voice (audio/<ID>.mp3|json). The MP4 goes back the same way
into private R2 (gyeongbi-video-v1/<ID>.mp4, never overwritten). Prints counts only, never text."""
import hashlib, json, os, re, shutil, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path
HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME.parent))
import speech
BASE = 'https://yebijun.drillstudy.com/gyeongbi/voice-api'
AUD = 'yebijun-gyeongbi-voice'

def token():
    url, bearer = os.environ['ACTIONS_ID_TOKEN_REQUEST_URL'], os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']
    with urllib.request.urlopen(urllib.request.Request(url + '&audience=' + AUD, headers={'Authorization': 'Bearer ' + bearer}), timeout=30) as r:
        return json.load(r)['value']

def call(method, path, body=None, headers=None, ok404=False, tries=6):
    for attempt in range(tries):
        req = urllib.request.Request(BASE + path, data=body, method=method,
                                     headers={'Authorization': 'Bearer ' + token(), 'User-Agent': 'korean-voice-render', **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 and ok404: return 404, b''
            if e.code < 500 and e.code != 429: raise SystemExit(f'{method} {path.split("/")[1]} refused: HTTP {e.code}') from None
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(min(60, 5 * 2 ** attempt))
    raise SystemExit('window unavailable') from None

CAP_TAIL = re.compile(r'[,，]?\s*「\s*\d+(?:의\d+)?\.\s*$')
CAP_ONLY = re.compile(r'\s*「?\s*\d+(?:의\d+)?\.\s*')

def tidy_captions(sent):
    """Captions only: a quoted item number the voice split off ('…」, 「2.') moves to the start of the next caption."""
    out = list(sent); copy = []
    for i in range(len(out) - 1):
        if CAP_ONLY.fullmatch(out[i]):
            out[i + 1] = out[i].strip() + ' ' + out[i + 1]; copy.append(i); continue
        m = CAP_TAIL.search(out[i])
        if m and out[i][:m.start()].strip():
            tok = re.sub(r'^[,，]?\s*', '', m.group(0)).strip()
            out[i] = out[i][:m.start()].rstrip(' ,，'); out[i + 1] = tok + ' ' + out[i + 1]
    for i in reversed(copy): out[i] = out[i + 1]          # a number spoken alone shows the item it starts
    return out

def squeeze(seg, hop=1200, keep=9, longest=18):
    """Shorten pauses inside one sentence: any quiet run over 0.9 s (−40 dB, 50 ms steps) keeps 0.45 s, half at each edge."""
    import numpy as np
    if len(seg) < hop * 12: return seg
    rms = np.sqrt(np.convolve(seg * seg, np.ones(hop) / hop, 'valid')[::hop] + 1e-12)
    loud = 20 * np.log10(rms) > -40
    cuts, i, n = [], 4, len(loud) - 4
    while i < n:
        if loud[i]: i += 1; continue
        j = i
        while j < n and not loud[j]: j += 1
        if j - i > longest: cuts.append(((i + keep // 2) * hop, (j - (keep - keep // 2)) * hop))
        i = j
    if not cuts: return seg
    out, cur = [], 0
    for a, b in cuts: out.append(seg[cur:a]); cur = b
    out.append(seg[cur:])
    return np.concatenate(out)

def splice(lid, work, timing, fixdir):
    """Swap re-rendered sentences (fix_sentences.py output) into the stored voice; shift the timing after each one."""
    squeeze_ix = set(json.loads((HOME / 'squeeze.json').read_text()).get(lid, [])) if (HOME / 'squeeze.json').exists() else set()
    squeeze_ix -= set(timing.get('squeezed_sentences', []))           # never squeeze the same sentence twice
    has_fix = bool(fixdir) and (fixdir / f'{lid}-fix.json').exists()
    if not has_fix and not squeeze_ix: return 0
    import numpy as np
    meta = json.loads((fixdir / f'{lid}-fix.json').read_text()) if has_fix else {'lesson': lid, 'plan_sha256': timing['plan_sha256'], 'sentences': []}
    if meta['lesson'] != lid or meta['plan_sha256'] != timing['plan_sha256']: raise SystemExit(f'{lid}: fix does not match the voice')
    pcm = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(work / 'a.mp3'), '-ac', '1', '-ar', '24000', '-f', 's16le', '-'], capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    if abs(len(x) - timing['sample_count']) > 2400: raise SystemExit(f'{lid}: decoded voice length differs')
    x = x[:timing['sample_count']]
    if len(x) < timing['sample_count']: x = np.concatenate([x, np.zeros(timing['sample_count'] - len(x), np.float32)])
    rows = {r['index']: r for r in meta['sentences'] if r['fixed'] and r['index'] not in set(timing.get('fixed_sentences', []))}  # already spliced in the stored voice
    # A new sentence goes in after sentence "after" (insert_sentences.py). Never twice: a stored voice that already has it skips it.
    inserts = {r['after']: r for r in meta.get('inserts', []) if not timing.get('inserted_sentences')}
    # A sentence whose words changed (replace in the storyboard) swaps its audio and its caption text. Never twice.
    done = set(timing.get('replaced_sentences', []))
    replaces = {r['index']: r for r in meta.get('replaces', []) if r['index'] not in done}
    assert all(r['text'] not in [t['text'] for t in timing['sentence_timing']] for r in inserts.values()), 'insert already present'
    gap = timing['gap_samples']
    squeezed, added, replaced = [], [], []
    pieces, cursor, shift, n = [], 0, 0, 0
    for t in timing['sentence_timing']:
        a, b = t['start_sample'], t['end_sample']
        pieces.append(x[cursor:a]); cursor = b
        r = rows.get(t['index']) or replaces.get(t['index'])
        if r:
            w = np.frombuffer(subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(fixdir / r['file']), '-ac', '1', '-ar', '24000', '-f', 'f32le', '-'],
                                             capture_output=True, check=True).stdout, np.float32)
            if len(w) != r['samples']: raise SystemExit(f'{lid}: bad fix file')
            seg = w; n += 1
            if t['index'] in replaces: t['text'] = r['text']; replaced.append(t['index'])
        else:
            seg = x[a:b]
            if t['index'] in squeeze_ix:
                seg2 = squeeze(seg)
                if len(seg2) < len(seg): seg = seg2; squeezed.append(t['index'])
        t['start_sample'] = a + shift; pieces.append(seg); shift += len(seg) - (b - a); t['end_sample'] = t['start_sample'] + len(seg)
        r = inserts.get(t['index'])
        if r:
            w = np.frombuffer(subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(fixdir / r['file']), '-ac', '1', '-ar', '24000', '-f', 'f32le', '-'],
                                             capture_output=True, check=True).stdout, np.float32)
            if len(w) != r['samples']: raise SystemExit(f'{lid}: bad insert file')
            start = t['end_sample'] + gap
            pieces.append(np.zeros(gap, np.float32)); pieces.append(w); shift += gap + len(w)
            added.append({'index': None, 'after': t['index'], 'start_sample': start, 'end_sample': start + len(w), 'text': r['text']}); n += 1
    pieces.append(x[cursor:])
    y = np.concatenate(pieces)
    if not rows and not squeezed and not added and not replaced: return 0
    if replaced:
        timing['replaced_sentences'] = sorted(done | set(replaced))
        timing['replace_seeds'] = {**timing.get('replace_seeds', {}), **{str(i): replaces[i]['seed'] for i in replaced}}
    if added:   # put the new sentences in place and number everything again; earlier lists follow their sentences
        old = timing['sentence_timing']; new, move = [], {}
        for t in old:
            new.append(t); move[t['index']] = len(new)
            new.extend(r for r in added if r['after'] == t['index'])
        for i, t in enumerate(new, 1): t['index'] = i
        inserted = sorted(i for i, t in enumerate(new, 1) if 'after' in t)
        for t in new: t.pop('after', None)
        timing['sentence_timing'] = new; timing['sentence_count'] = len(new)
        for key in ('fixed_sentences', 'squeezed_sentences'):
            if key in timing: timing[key] = sorted(move[i] for i in timing[key])
        if 'fix_seeds' in timing: timing['fix_seeds'] = {str(move[int(k)]): v for k, v in timing['fix_seeds'].items()}
        rows = {move[k]: v for k, v in rows.items()}; squeezed = [move[i] for i in squeezed]
        timing['inserted_sentences'] = inserted
        timing['insert_seeds'] = {str(i): r['seed'] for i, r in zip(inserted, sorted(inserts.values(), key=lambda r: r['after']))}
    timing['sample_count'] = len(y)
    timing['fixed_sentences'] = sorted(set(timing.get('fixed_sentences', [])) | set(rows))
    timing['fix_seeds'] = {**timing.get('fix_seeds', {}), **{str(k): v['seed'] for k, v in rows.items()}}
    if squeezed: timing['squeezed_sentences'] = sorted(set(timing.get('squeezed_sentences', [])) | set(squeezed))
    if timing['sentence_timing'][-1]['end_sample'] != len(y): raise SystemExit(f'{lid}: spliced timing does not close')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'f32le', '-ar', '24000', '-ac', '1', '-i', '-', '-map_metadata', '-1', '-c:a', 'libmp3lame',
                    '-b:a', '48k', '-ar', '24000', '-ac', '1', '-write_xing', '1', str(work / 'a.mp3')], input=y.astype(np.float32).tobytes(), check=True, capture_output=True)
    for k in ('sha256', 'bytes'): timing.pop(k, None)
    timing['sha256'] = hashlib.sha256((work / 'a.mp3').read_bytes()).hexdigest(); timing['bytes'] = (work / 'a.mp3').stat().st_size
    print(lid, 'spliced', n, 'sentences', 'squeezed', len(squeezed), 'inserted', len(added), 'replaced', len(replaced))
    return n + len(squeezed)

def main(lid, work, fonts):
    work = Path(work); os.umask(0o077); work.mkdir(parents=True, exist_ok=True)
    status, raw = call('GET', f'/video/{lid}.mp4', ok404=True)
    if status == 200: print(lid, 'already stored'); return
    sb = json.loads(call('GET', f'/kit/{lid}.json')[1].decode().replace('\u2715', '\u00d7'))  # ✕ has no glyph in Noto CJK
    sb.pop('insert', None)                              # the new sentence's text is used by insert_sentences.py, not drawn
    sb.pop('replace', None)                             # so are the changed sentences' words
    timing = json.loads(call('GET', f'/audio/{lid}.json')[1])
    (work / 'a.mp3').write_bytes(call('GET', f'/audio/{lid}.mp3')[1])
    fixed = splice(lid, work, timing, Path(os.environ['FIX_DIR']) if os.environ.get('FIX_DIR') else None)
    sent = [t['text'] for t in timing['sentence_timing']]
    for old, new in speech.RULES.get(lid, []):          # screen shows the written form, voice keeps the spoken one
        sent = [s.replace(new, old) for s in sent]
    sent = tidy_captions(sent)
    if sb['id'] != lid or sb['states'][-1]['to'] != len(sent) or sb['states'][0]['from'] != 1:
        raise SystemExit(f'{lid}: storyboard does not match the voice ({len(sent)} sentences)')
    ph = work / 'photos'; ph.mkdir()
    for key in sorted({v['image'] for v in sb['photos'].values()}):
        (ph / f'{key}.jpg').write_bytes(call('GET', f'/photo/{key}.jpg')[1])
    (work / 'sb.json').write_text(json.dumps(sb, ensure_ascii=False), encoding='utf-8')
    (work / 'sent.json').write_text(json.dumps(sent, ensure_ascii=False), encoding='utf-8')
    (work / 't.json').write_text(json.dumps(timing), encoding='utf-8')
    f = Path(fonts)
    p = subprocess.run([sys.executable, '-I', str(HOME / 'render_v3.py'), str(work / 'sb.json'), str(work / 'sent.json'), str(work / 'out'),
                        '--sans-r', str(f / 'NotoSansCJK-Regular.ttc'), '--sans-b', str(f / 'NotoSansCJK-Bold.ttc'), '--serif', str(f / 'NotoSerifCJK-Regular.ttc'),
                        '--timing', str(work / 't.json'), '--audio', str(work / 'a.mp3'), '--photos', str(ph)], capture_output=True, text=True)
    if p.returncode: raise SystemExit(f'{lid}: render failed (exit {p.returncode})')
    mp4 = (work / 'out' / 'lecture.mp4').read_bytes()
    dur = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(work / 'out' / 'lecture.mp4')], capture_output=True, text=True).stdout.strip()
    audio_s = timing['sample_count'] / timing['sample_rate']
    if abs(float(dur) - audio_s) > 2: raise SystemExit(f'{lid}: video {dur}s vs voice {audio_s:.1f}s')
    status, raw = call('PUT', f'/video/{lid}.mp4', mp4, {'Content-Type': 'application/octet-stream', 'X-Content-SHA256': hashlib.sha256(mp4).hexdigest()})
    print(lid, json.loads(raw).get('status'), len(mp4), 'bytes', dur, 's', len(sb['states']), 'states')
    if fixed and os.environ.get('FIXED_OUT'):         # the patched voice goes on (draft release) to be stored by the voice workflow
        dest = Path(os.environ['FIXED_OUT']); dest.mkdir(parents=True, exist_ok=True)
        shutil.copy(work / 'a.mp3', dest / f'{lid}.mp3'); (dest / f'{lid}.json').write_text(json.dumps(timing, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    shutil.rmtree(work)

def prep(lid, spec_path):
    """Write the storyboard's new sentence (and where it goes) into a 0600 file for insert_sentences.py. Prints counts only."""
    os.umask(0o077)
    sb = json.loads(call('GET', f'/kit/{lid}.json')[1])
    timing = json.loads(call('GET', f'/audio/{lid}.json')[1])
    ins = sb.get('insert')
    n = len(timing['sentence_timing'])
    rp = sb.get('replace')
    if rp and not ins:   # changed words for existing sentences: same count, and each stored sentence must still be the old one
        texts = {t['index']: t['text'] for t in timing['sentence_timing']}
        if sb['states'][-1]['to'] != n or len({r['index'] for r in rp}) != len(rp): raise SystemExit(f'{lid}: storyboard and voice disagree')
        for r in rp:
            if not (1 <= r['index'] <= n) or not all(k in texts[r['index']] for k in r['must']) or r['text'] == texts[r['index']]:
                raise SystemExit(f'{lid}: sentence to replace is not the expected one')
        Path(spec_path).write_text(json.dumps({'replace': [{'index': r['index'], 'text': r['text']} for r in rp], 'n': n,
                                               'plan_sha256': timing['plan_sha256']}, ensure_ascii=False), encoding='utf-8')
        print(lid, 'replace', len(rp), 'of', n); return
    if not ins: raise SystemExit(f'{lid}: storyboard has no new sentence')
    if not (1 <= ins['after'] < n) or sb['states'][-1]['to'] != n + 1: raise SystemExit(f'{lid}: storyboard and voice disagree')
    Path(spec_path).write_text(json.dumps({'after': ins['after'], 'text': ins['text'], 'n': n, 'plan_sha256': timing['plan_sha256']}, ensure_ascii=False), encoding='utf-8')
    print(lid, 'insert after', ins['after'], 'of', n)

if __name__ == '__main__':
    if sys.argv[1] == 'prep': prep(sys.argv[2], sys.argv[3])
    else: main(*sys.argv[1:4])
