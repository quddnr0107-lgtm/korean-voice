"""Private window client (GitHub OIDC, no stored secret). Prints counts only, never content."""
import hashlib, json, os, time, urllib.error, urllib.request
BASE = 'https://yebijun.drillstudy.com/gyeongbi/voice-api/bisang/'

def token():
    req = urllib.request.Request(os.environ['ACTIONS_ID_TOKEN_REQUEST_URL'] + '&audience=yebijun-bisang-fix', headers={'Authorization': 'Bearer ' + os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})
    with urllib.request.urlopen(req, timeout=30) as r: return json.load(r)['value']

def call(method, key, body=None, headers=None, ok404=False, tries=6):
    for n in range(tries):
        try:
            req = urllib.request.Request(BASE + key, data=body, method=method, headers={'Authorization': 'Bearer ' + token(), 'User-Agent': 'korean-voice-render', **(headers or {})})
            with urllib.request.urlopen(req, timeout=600) as r: return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 and ok404: return 404, b''
            if e.code < 500 and e.code != 429: raise SystemExit(f'window refused: HTTP {e.code} {method} {key}') from None
        except (urllib.error.URLError, TimeoutError, ConnectionError): pass
        time.sleep(min(60, 5 * 2 ** n))
    raise SystemExit('window unavailable')

def get(key): return call('GET', key)[1]
def exists(key): return call('GET', key + '?head=1', ok404=True)[0] == 200
def put(key, data):
    return json.loads(call('PUT', key, data, {'Content-Type': 'application/octet-stream', 'X-Content-SHA256': hashlib.sha256(data).hexdigest()})[1])['status']
