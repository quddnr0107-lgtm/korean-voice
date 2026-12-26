"""bisang-media/v1 — 비상계획관 강의 음성·문장 시각표 봉인(공개 저장소에서 돌림).

공개 키(X25519)만 쓴다. 강의마다 새 파일 키 K(32바이트)를 만들고, K 는 받는 쪽(사이트 Worker)의
공개 키로 감싸 색인에 넣는다. 음성·시각표는 K 에서 HKDF 로 뽑은 키로 64KiB 조각마다 AES-GCM.
개인 키는 이 저장소 어디에도 없다 — 이 스크립트는 풀 수 없다.
"""
import base64, hashlib, json, os, re, struct
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = 'bisang-media/v1'
CHUNK = 65536
ID = re.compile(r'^(BP|CD|DS|KH|YB)-[0-9]{3}$')

def enc(v): return json.dumps(v, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii')
def b64(v): return base64.b64encode(v).decode('ascii')
def raw(pub): return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
def hkdf(material, salt, info): return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(material)

def receiver_key(receiver):
    if receiver.get('version') != VERSION or not re.fullmatch('[a-z0-9-]{1,64}', receiver.get('key_id', '')): raise ValueError('receiver')
    key = base64.b64decode(receiver['public_key_b64'], validate=True)
    if len(key) != 32 or hashlib.sha256(key).hexdigest() != receiver['public_sha256']: raise ValueError('receiver pin')
    return key

def wrap(receiver, lesson, file_key):
    recv = receiver_key(receiver); kid = receiver['key_id']
    eph = X25519PrivateKey.generate(); eph_pub = raw(eph.public_key())
    label = enc([VERSION, 'wrap', kid, lesson])
    wk = hkdf(eph.exchange(X25519PublicKey.from_public_bytes(recv)), eph_pub + recv, label)
    nonce = os.urandom(12)
    return {'ephemeral_b64': b64(eph_pub), 'nonce_b64': b64(nonce), 'wrapped_b64': b64(AESGCM(wk).encrypt(nonce, file_key, label))}

def ctx(kid, lesson, kind, object_id): return [VERSION, kid, lesson, kind, object_id]

def seal_object(kid, lesson, kind, file_key, plain):
    if kind not in ('audio', 'timing') or not plain: raise ValueError('object')
    object_id = os.urandom(16).hex(); salt = os.urandom(32); prefix = os.urandom(8)
    c = ctx(kid, lesson, kind, object_id); a = AESGCM(hkdf(file_key, salt, enc(c))); out = []
    for i, start in enumerate(range(0, len(plain), CHUNK)):
        out.append(a.encrypt(prefix + struct.pack('>I', i), plain[start:start + CHUNK], enc(c + [i, len(plain), CHUNK])))
    blob = b''.join(out)
    m = {'object_id': object_id, 'salt_b64': b64(salt), 'nonce_prefix_b64': b64(prefix), 'plain_bytes': len(plain),
         'plain_sha256': hashlib.sha256(plain).hexdigest(), 'cipher_bytes': len(blob), 'cipher_sha256': hashlib.sha256(blob).hexdigest()}
    return m, blob

def seal_lesson(receiver, lesson, audio, timing):
    if not ID.fullmatch(lesson): raise ValueError('lesson id')
    kid = receiver['key_id']; k = os.urandom(32)
    am, ab = seal_object(kid, lesson, 'audio', k, audio)
    tm, tb = seal_object(kid, lesson, 'timing', k, timing)
    return {'wrap': wrap(receiver, lesson, k), 'audio': am, 'timing': tm}, {'audio': ab, 'timing': tb}

# 시험용(사이트 쪽 검사 자료를 만들 때만 씀). 공개 워크플로는 부르지 않는다.
def open_object(private_raw, receiver, lesson, entry, kind, blob):
    kid = receiver['key_id']; recv = receiver_key(receiver); w = entry['wrap']
    eph = base64.b64decode(w['ephemeral_b64']); label = enc([VERSION, 'wrap', kid, lesson])
    wk = hkdf(X25519PrivateKey.from_private_bytes(private_raw).exchange(X25519PublicKey.from_public_bytes(eph)), eph + recv, label)
    k = AESGCM(wk).decrypt(base64.b64decode(w['nonce_b64']), base64.b64decode(w['wrapped_b64']), label)
    m = entry[kind]; c = ctx(kid, lesson, kind, m['object_id']); a = AESGCM(hkdf(k, base64.b64decode(m['salt_b64']), enc(c)))
    prefix = base64.b64decode(m['nonce_prefix_b64']); out = []
    for i, start in enumerate(range(0, len(blob), CHUNK + 16)):
        out.append(a.decrypt(prefix + struct.pack('>I', i), blob[start:start + CHUNK + 16], enc(c + [i, m['plain_bytes'], CHUNK])))
    return b''.join(out)
