"""글을 공개로 두지 않고 러너에 넘긴다. 러너가 한 번 쓸 열쇠를 만들어 공개 키만 가지에 올리면, 받은 쪽이 그 키로 잠근 글을 올린다. 개인 키는 러너 메모리에만 있다.
usage: meet.py GO SHARD OUT_JSON WAIT_MINUTES   (GIT_REPO = 쓰기 권한이 있는 주소, 로그에 찍지 않음)"""
import base64, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization as s
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
go, n, out, wait = sys.argv[1], sys.argv[2], Path(sys.argv[3]), float(sys.argv[4]) * 60; url = os.environ['GIT_REPO']
raw = lambda p: p.public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)
def git(d, *a): return subprocess.run(['git', '-C', d, *a], capture_output=True)
key = X25519PrivateKey.generate(); d = tempfile.mkdtemp(); git(d, 'init', '-q'); git(d, 'config', 'user.name', 'github-actions'); git(d, 'config', 'user.email', 'github-actions@users.noreply.github.com')
(Path(d) / 'key').write_text(base64.b64encode(raw(key.public_key())).decode()); git(d, 'add', 'key'); git(d, 'commit', '-qm', f'hello {go} {n}')
for i in range(6):
    if not git(d, 'push', '-qf', url, f'HEAD:refs/heads/data/reader-voice-hello-{go}-{n}').returncode: break
    time.sleep(5 + 7 * i)
else: sys.exit('hello failed')
print('waiting', flush=True); t = time.time()
while time.time() - t < wait:
    if not git(d, 'fetch', '-q', '--depth=1', url, f'data/reader-voice-text-{go}').returncode:
        b = git(d, 'show', f'FETCH_HEAD:{n}.bin')
        if not b.returncode:
            h, x = b.stdout[:44], b.stdout[44:]; ep = h[:32]
            k = HKDF(hashes.SHA256(), 32, ep + raw(key.public_key()), b'reader-voice-text/v1').derive(key.exchange(X25519PublicKey.from_public_bytes(ep)))
            out.write_bytes(AESGCM(k).decrypt(h[32:], x, f'{go}/{n}'.encode())); print('items', len(json.loads(out.read_text()))); sys.exit()
    time.sleep(25)
sys.exit('no text came')
