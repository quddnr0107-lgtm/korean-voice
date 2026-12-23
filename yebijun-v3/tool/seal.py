"""Seal one rendered MP4 to two owner keys: RSA-3072 (owner copy) and X25519 (R2 upload job).
Envelope v2: 'YV3S2' | RSA-OAEP(aes) 384 | eph X25519 pub 32 | wrap nonce 12 | AESGCM(kek, aes) 48 | nonce 12 | AESGCM(aes, mp4)"""
import base64, json, os, sys
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
req, ident, src, dst = sys.argv[1:5]; R = json.load(open(req))
key = serialization.load_der_public_key(base64.b64decode(R['recipient_public_key'], validate=True))
assert isinstance(key, rsa.RSAPublicKey) and key.key_size == 3072
xpub_raw = base64.b64decode(R['recipient_x25519'], validate=True); assert len(xpub_raw) == 32
ctx = b'muhan/yebijun-v3-render/v1/' + ident.encode('ascii')
aes = AESGCM.generate_key(bit_length=256)
wrapped = key.encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=ctx))
eph = X25519PrivateKey.generate(); eph_raw = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
shared = eph.exchange(X25519PublicKey.from_public_bytes(xpub_raw))
kek = HKDF(hashes.SHA256(), 32, eph_raw + xpub_raw, b'yebijun-v3-wrap/v1').derive(shared)
wn = os.urandom(12); wk = AESGCM(kek).encrypt(wn, aes, ctx)
nonce = os.urandom(12)
with open(src, 'rb') as f: data = f.read()
with open(dst, 'xb') as f: f.write(b'YV3S2' + wrapped + eph_raw + wn + wk + nonce + AESGCM(aes).encrypt(nonce, data, ctx))
print(ident, 'sealed', len(data), 'bytes')
