"""Talk to the private 경비지도사 voice window with a GitHub OIDC token (no stored secret).
Prints counts only: never a sentence, a token or a response body."""
import hashlib, json, os, sys, time, urllib.error, urllib.request
from pathlib import Path

BASE = 'https://yebijun.drillstudy.com/gyeongbi/voice-api'
AUD = 'yebijun-gyeongbi-voice'
HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import speech

def _token():
    url, bearer = os.environ['ACTIONS_ID_TOKEN_REQUEST_URL'], os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']
    req = urllib.request.Request(url + '&audience=' + AUD, headers={'Authorization': 'Bearer ' + bearer})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)['value']

def _call(method, path, body, headers, tries=6):
    for attempt in range(tries):
        req = urllib.request.Request(BASE + path, data=body, method=method,
                                     headers={'Authorization': 'Bearer ' + _token(), 'User-Agent': 'korean-voice-render', **headers})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise SystemExit(f'voice window refused: HTTP {e.code}') from None
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(min(60, 5 * 2 ** attempt))
    raise SystemExit('voice window unavailable') from None

def fetch(lessons, dest):
    """Write each lesson's speech text to dest/<id>.txt (0600) after checking it against the manifest."""
    manifest = json.loads((HOME / 'manifest.json').read_text())['lessons']
    dest = Path(dest); os.umask(0o077); dest.mkdir(parents=True, exist_ok=True)
    for i in range(0, len(lessons), 20):
        part = lessons[i:i + 20]
        _, raw = _call('POST', '/source', json.dumps({'lessons': part}).encode(), {'Content-Type': 'application/json'})
        got = json.loads(raw)['lessons']
        if set(got) != set(part): raise SystemExit('voice window returned other lessons')
        for lesson in part:
            text = speech.speech(lesson, '\n\n'.join(got[lesson]) + '\n').encode('utf-8')
            if hashlib.sha256(text).hexdigest() != manifest[lesson]['source_sha256']:
                raise SystemExit(f'{lesson}: script changed since the manifest was made')
            (dest / (lesson + '.txt')).write_bytes(text)
    print('speech texts ready:', len(lessons))

def upload(directory, lessons):
    directory = Path(directory)
    for lesson in lessons:
        for ext in ('mp3', 'json'):
            data = (directory / f'{lesson}.{ext}').read_bytes()
            status, raw = _call('PUT', f'/audio/{lesson}.{ext}', data,
                                {'Content-Type': 'application/octet-stream', 'X-Content-SHA256': hashlib.sha256(data).hexdigest()})
            print(lesson, ext, json.loads(raw).get('status'), len(data))

if __name__ == '__main__':
    cmd, *rest = sys.argv[1:]
    if cmd == 'fetch': fetch(rest[0].split(','), rest[1])
    elif cmd == 'upload': upload(rest[1], rest[0].split())
    else: raise SystemExit('usage: voice_api.py fetch|upload')
