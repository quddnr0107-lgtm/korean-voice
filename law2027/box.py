"""Sealed boxes (X25519 + HKDF + ChaCha20-Poly1305). The public log and artifacts only ever hold public keys and ciphertext.
box.py keygen DIR | box.py open DIR BOX OUT | box.py seal PUBFILE IN OUT"""
import os, sys
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization as s
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey as K, X25519PublicKey as P
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305 as C
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
raw = lambda p: p.public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)
def key(shared, a, b): return HKDF(algorithm=hashes.SHA256(), length=32, salt=a + b, info=b'law2027-box/v1').derive(shared)
def seal(pub, data):
    e = K.generate(); ep = raw(e.public_key()); n = os.urandom(12)
    return ep + n + C(key(e.exchange(P.from_public_bytes(pub)), ep, pub)).encrypt(n, data, b'law2027')
def unseal(priv, box):
    k = K.from_private_bytes(priv); pub = raw(k.public_key())
    return C(key(k.exchange(P.from_public_bytes(box[:32])), box[:32], pub)).decrypt(box[32:44], box[44:], b'law2027')
if __name__ == '__main__':
    os.umask(0o077); m, *a = sys.argv[1:]
    if m == 'keygen':
        d = Path(a[0]); (d / 'pub').mkdir(parents=True); k = K.generate(); (d / 'key').write_bytes(k.private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption())); (d / 'pub' / 'pub.hex').write_text(raw(k.public_key()).hex())
    elif m == 'open': Path(a[2]).write_bytes(unseal((Path(a[0]) / 'key').read_bytes(), Path(a[1]).read_bytes()))
    elif m == 'seal': Path(a[2]).write_bytes(seal(bytes.fromhex(Path(a[0]).read_text().strip()), Path(a[1]).read_bytes()))
