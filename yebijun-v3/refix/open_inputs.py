"""Open this job's sealed inputs offline. The bundle key is itself sealed to the existing owner receiver (source key).
usage: open_inputs.py HOST_NS REQUEST ENC_DIR OUT ID..."""
import base64, hashlib, io, json, os, socket, sys, zipfile
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parents[1] / 'lecture-premium' / 'code'))
import lecture_crypto as crypto
from namespace_guard import validate_snapshot
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
validate_snapshot(os.getuid(), os.getuid(), socket.if_nameindex(), Path('/proc/net/route').read_text(), os.readlink('/proc/self/ns/net'), sys.argv[1], Path('/proc/net/ipv6_route').read_text())
source = base64.b64decode(os.environ.pop('ADMIN_LAW_PREMIUM_SOURCE_KEY_B64'), validate=True)
R = json.load(open(sys.argv[2])); w = R['input_key']
key = crypto.open_input(source, json.loads((HERE / 'receiver-public.json').read_text()), json.loads((HERE / 'receiver-wrapped.json').read_text()), w['record'], base64.b64decode(w['cipher_b64'], validate=True), w['context_id'])
del source; assert len(key) == 32
for i in sys.argv[5:]:
    b = Path(sys.argv[3], i + '.bin').read_bytes(); assert hashlib.sha256(b).hexdigest() == R['inputs'][i], 'input digest ' + i
    z = zipfile.ZipFile(io.BytesIO(AESGCM(key).decrypt(b[:12], b[12:], b'yebijun-voicefix/' + i.encode()))); out = Path(sys.argv[4], i); out.mkdir(parents=True)
    for n in z.namelist():
        assert not n.startswith('/') and '..' not in n; p = out / n; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(z.read(n))
    (out / 'patches').mkdir(exist_ok=True); print(i, 'inputs opened', len(z.namelist()), 'files', flush=True)
