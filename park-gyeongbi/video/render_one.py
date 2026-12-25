"""Render one 경비지도사 lecture video on a public runner without leaving its content anywhere public.
usage: python3 render_one.py ID WORKDIR FONTDIR
Inputs come from the private 경비지도사 window with a GitHub OIDC token (no stored secret):
storyboard (kit/<ID>.json), photos, the finished voice (audio/<ID>.mp3|json). The MP4 goes back the same way
into private R2 (gyeongbi-video-v1/<ID>.mp4, never overwritten). Prints counts only, never text."""
import hashlib, json, os, shutil, subprocess, sys, time, urllib.error, urllib.request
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

def main(lid, work, fonts):
    work = Path(work); os.umask(0o077); work.mkdir(parents=True, exist_ok=True)
    status, raw = call('GET', f'/video/{lid}.mp4', ok404=True)
    if status == 200: print(lid, 'already stored'); return
    sb = json.loads(call('GET', f'/kit/{lid}.json')[1].decode().replace('\u2715', '\u00d7'))  # ✕ has no glyph in Noto CJK
    timing = json.loads(call('GET', f'/audio/{lid}.json')[1])
    (work / 'a.mp3').write_bytes(call('GET', f'/audio/{lid}.mp3')[1])
    sent = [t['text'] for t in timing['sentence_timing']]
    for old, new in speech.RULES.get(lid, []):          # screen shows the written form, voice keeps the spoken one
        sent = [s.replace(new, old) for s in sent]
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
    shutil.rmtree(work)

if __name__ == '__main__':
    main(*sys.argv[1:4])
