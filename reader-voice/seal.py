"""tar 를 받는 쪽 공개 키(X25519)로 봉인한다. 개인 키는 이 저장소에 없다. usage: seal.py RECEIVERS DIR OUT.bin"""
import base64, io, json, os, sys, tarfile
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
buf = io.BytesIO(); tar = tarfile.open(fileobj=buf, mode='w'); tar.add(sys.argv[2], arcname='.'); tar.close()
k = os.urandom(32); n = os.urandom(12); head = {'v': 'reader-voice/v1', 'nonce': n.hex(), 'to': {}}
for name, pub in json.loads(Path(sys.argv[1]).read_text()).items():
    pub = base64.b64decode(pub); e = X25519PrivateKey.generate(); ep = e.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    wk = HKDF(hashes.SHA256(), 32, ep + pub, b'reader-voice/v1').derive(e.exchange(X25519PublicKey.from_public_bytes(pub))); wn = os.urandom(12)
    head['to'][name] = {'eph': ep.hex(), 'nonce': wn.hex(), 'key': AESGCM(wk).encrypt(wn, k, None).hex()}
h = json.dumps(head).encode(); Path(sys.argv[3]).write_bytes(len(h).to_bytes(4, 'big') + h + AESGCM(k).encrypt(n, buf.getvalue(), h)); print('sealed', Path(sys.argv[3]).stat().st_size)
