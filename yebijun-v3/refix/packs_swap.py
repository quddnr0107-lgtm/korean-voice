"""Put rebuilt lessons' ciphertext into the still-draft playback releases and drop those lessons' older draft copies.
usage: packs_swap.py REQUEST PACK_DIR   (no key, no plaintext; published releases are never touched)"""
import hashlib, json, os, subprocess, sys, time
from pathlib import Path
REPO = os.environ['GITHUB_REPOSITORY']; R = json.load(open(sys.argv[1])); D = Path(sys.argv[2])
def api(p, *a): return subprocess.run(['gh', 'api', p, *a], check=True, capture_output=True, text=True).stdout
def assets(rid): return [a for p in range(1, 9) for a in json.loads(api(f'repos/{REPO}/releases/{rid}/assets?per_page=100&page={p}'))]
rel = {r['tag_name']: r for p in (1, 2, 3) for r in json.loads(api(f'repos/{REPO}/releases?per_page=100&page={p}'))}
for L in R['lessons']:
    tag = R['pack_releases'][L[:2]]; r = rel[tag]; assert r['draft'] is True, tag + ' is not a draft'
    new = sorted(D.glob(L + '.*')); assert len(new) == 3, new
    for t in range(5):
        if subprocess.run(['gh', 'release', 'upload', tag, *map(str, new), '--repo', REPO, '--clobber']).returncode == 0: break
        time.sleep(20 * (t + 1))
    else: raise SystemExit('upload ' + L)
    have = {a['name']: a for a in assets(r['id']) if a['name'].startswith(L + '.')}
    for f in new: assert have[f.name]['digest'] == 'sha256:' + hashlib.sha256(f.read_bytes()).hexdigest(), f.name
    for n in set(have) - {f.name for f in new}: api(f"repos/{REPO}/releases/assets/{have[n]['id']}", '-X', 'DELETE')
    print(L, 'replaced in draft', tag, len(have) - 3, 'older copies removed', flush=True)
