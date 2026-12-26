"""Manuscripts for one chunk: from the private repo, or from the live lecture's own record. Prints ids and API error lines only."""
import hashlib, json, os, subprocess, sys, time, urllib.parse
mode, req, n, out, arg = sys.argv[1:6]; R = json.load(open(req)); ids = [i for i, _ in R['chunks'][int(n)]]
digest = lambda t: hashlib.sha256(t.strip().encode()).hexdigest()
def save(i, t):
    if digest(t) != R['manuscripts'][i]['text_sha256']: print(i, mode, 'text differs'); return False
    open(os.path.join(out, i + '.txt'), 'w', encoding='utf-8').write(t); return True
if mode == 'private':
    missing = []
    for i in ids:
        ok = False
        for t in range(4):
            p = subprocess.run(['gh', 'api', '-H', 'Accept: application/vnd.github.raw', f"repos/{R['private_repo']}/contents/{urllib.parse.quote(R['manuscripts'][i]['path'])}?ref={R['manuscript_commit']}"], capture_output=True)
            if p.returncode == 0: ok = save(i, p.stdout.decode('utf-8')); break
            print(i, 'try', t + 1, p.stderr.decode('utf-8', 'replace').strip().splitlines()[-1][:160], flush=True); time.sleep(5 + 15 * t)
        if not ok: missing.append(i)
    open(arg, 'w').write(' '.join(i for i in missing if i not in R['no_live_text'])); print('fetched', len(ids) - len(missing), 'missing', missing)
else:
    for i in ids:
        p = os.path.join(arg, i, 'metadata.json')
        if not os.path.exists(os.path.join(out, i + '.txt')) and os.path.exists(p): print(i, 'live text', save(i, json.load(open(p, encoding='utf-8'))['narration_text']))
