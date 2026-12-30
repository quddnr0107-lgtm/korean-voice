"""Open the sealed recording of one lesson with the asset key from this job's sealed input. usage: audio.py SEALED INPUT_DIR ID OUT.mp3"""
import base64, io, json, sys, zipfile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
src, d, ident, dst = sys.argv[1:5]; b = open(src, 'rb').read(); k = base64.b64decode(json.load(open(d + '/akey.json'))['key']); o = 5 + 384 + 32 + 12 + 48
assert b[:5] == b'YV3S2'; ctx = b'muhan/yebijun-v3-render/v1/' + ident.encode() + b'-voicefix'
open(dst, 'wb').write(zipfile.ZipFile(io.BytesIO(AESGCM(k).decrypt(b[o:o + 12], b[o + 12:], ctx))).read('audio.mp3')); print(ident, 'recording opened')
