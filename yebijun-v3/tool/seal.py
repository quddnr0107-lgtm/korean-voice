"""Seal one rendered MP4 to the owner's RSA-3072 key (same envelope as owner_video_export.seal)."""
import base64, json, os, sys
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
req, ident, src, dst = sys.argv[1:5]
key = serialization.load_der_public_key(base64.b64decode(json.load(open(req))['recipient_public_key'], validate=True))
assert isinstance(key, rsa.RSAPublicKey) and key.key_size == 3072
ctx = b'muhan/yebijun-v3-render/v1/' + ident.encode('ascii')
aes = AESGCM.generate_key(bit_length=256)
wrapped = key.encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=ctx))
nonce = os.urandom(12)
with open(src, 'rb') as f: data = f.read()
with open(dst, 'xb') as f: f.write(wrapped + nonce + AESGCM(aes).encrypt(nonce, data, ctx))
print(ident, 'sealed', len(data), 'bytes')
