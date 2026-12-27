"""Complete the v2 playback release drafts: copy unchanged lessons' ciphertext from v1, check every digest, write index.json. No key, no plaintext."""
import hashlib, json, os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
REPO = os.environ['GITHUB_REPOSITORY']; N = dict(TB=25, RL=34, DR=78, MS=166)
def api(p): return json.loads(subprocess.run(['gh', 'api', p], check=True, capture_output=True, text=True).stdout)
def assets(rid):
    out, pg = [], 1
    while True:
        a = api(f'repos/{REPO}/releases/{rid}/assets?per_page=100&page={pg}'); out += a; pg += 1
        if len(a) < 100: return {x['name']: x for x in out if x['state'] == 'uploaded'}
def get(a, path):
    with open(path, 'wb') as f: subprocess.run(['gh', 'api', '-H', 'Accept: application/octet-stream', f"repos/{REPO}/releases/assets/{a['id']}"], check=True, stdout=f)
def up(tag, *files):
    for t in range(5):
        if subprocess.run(['gh', 'release', 'upload', tag, *files, '--repo', REPO, '--clobber']).returncode == 0: return
    raise SystemExit('upload ' + tag)
R = json.load(open(sys.argv[1] if len(sys.argv) > 1 else 'yebijun-v3/refix/packs-request.json')); rel = [r for p in (1, 2) for r in api(f'repos/{REPO}/releases?per_page=100&page={p}')]; T = tempfile.mkdtemp()
for c in R['courses']:
    old, new = f'bora-48k-{c.lower()}-v1-20261128', f'bora-48k-{c.lower()}-v2-20261226'; rid = {r['tag_name']: r for r in rel}; assert rid[new]['draft'], new
    O, V = assets(rid[old]['id']), assets(rid[new]['id']); ids = [f'{c}-{k:03d}' for k in range(1, N[c] + 1)]; fixed = [i for i in ids if i in R['fixed']]
    miss = [i for i in fixed if i + '.descriptor.json' not in V]; assert not miss, ('fixed lessons without a new pack', miss)
    def copy(i):
        if i in R['fixed'] or i + '.descriptor.json' in V: return
        names = sorted((n for n in O if n.startswith(i + '.')), key=lambda n: n.endswith('.json')); assert len(names) == 3, names
        for n in names: get(O[n], f'{T}/{n}'); assert 'sha256:' + hashlib.sha256(open(f'{T}/{n}', 'rb').read()).hexdigest() == O[n]['digest'], n; up(new, f'{T}/{n}'); os.remove(f'{T}/{n}')
    with ThreadPoolExecutor(4) as ex: list(ex.map(copy, ids))
    V = assets(rid[new]['id']); rows = []
    def row(i):
        get(V[i + '.descriptor.json'], f'{T}/{i}.d'); b = open(f'{T}/{i}.d', 'rb').read(); d = json.loads(b); assert d['lesson_id'] == i and len(b) <= 512 * 1024
        a, m = d['audio'], d['content']; A = V[f"{i}.audio.{a['object_id']}.bin"]; M = V[f"{i}.content.{m['object_id']}.bin"]
        assert A['size'] == a['pack_bytes'] and A['digest'] == 'sha256:' + a['pack_sha256'], i; assert M['size'] > 0
        return dict(id=i, descriptor_url=f'https://github.com/{REPO}/releases/download/{new}/{i}.descriptor.json', sha256=hashlib.sha256(b).hexdigest())
    with ThreadPoolExecutor(8) as ex: rows = list(ex.map(row, ids))
    b = json.dumps(dict(version='integrated-lecture-index/v2', release_tag=new, count=len(ids), lessons=rows), sort_keys=True, separators=(',', ':')).encode(); open(f'{T}/index.json', 'wb').write(b); assert len(b) <= 128 * 1024
    up(new, f'{T}/index.json'); print('INDEX', c, new, len(ids), 'fixed', len(fixed), hashlib.sha256(b).hexdigest(), flush=True)
