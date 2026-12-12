"""Import the two approved lectures. Caller supplies keys inside the protected job."""
import json
from hashlib import sha256
from lecture_crypto import PINNED_PUBLIC, open_input, open_range, seal

MANIFEST_SHA = '1d9401962ef7a7bad2f3dcb44ed4aeb1379ef469c0bc1be4089ac205222a3860'
KEY_ID = 'integrated-lectures-media-v1'

def verified_media(data, lesson, kind, media_key):
    manifest, ciphertext = seal(media_key, data, lesson, kind, KEY_ID)
    recovered, _ = open_range(media_key, manifest, ciphertext, expected_id=lesson,
                              expected_kind=kind, expected_key_id=KEY_ID)
    if recovered != data:
        raise ValueError('media round-trip failed')
    return manifest, ciphertext

def import_approved(source, output, wrapped_receiver, source_key, media_key):
    raw = (source / 'manifest.json').read_bytes()
    if sha256(raw).hexdigest() != MANIFEST_SHA:
        raise ValueError('unapproved source manifest')
    lessons = json.loads(raw)
    if [row['lesson'] for row in lessons] != ['RL-005', 'DR-047']:
        raise ValueError('unexpected lecture list')
    output.mkdir(mode=0o700, exist_ok=False)
    descriptors = {}
    for row in lessons:
        lesson = row['lesson']
        metadata = {}
        objects = {}
        for item in row['files']:
            pieces = []
            for record in item['chunks']:
                cipher = (source / (record['cipher_sha256'] + '.enc')).read_bytes()
                pieces.append(open_input(source_key, PINNED_PUBLIC, wrapped_receiver,
                                         record, cipher, lesson))
            data = b''.join(pieces)
            if len(data) != item['size'] or sha256(data).hexdigest() != item['sha256']:
                raise ValueError('approved file mismatch')
            if item['file'].endswith('.mp3'):
                objects['audio'] = verified_media(data, lesson, 'audio', media_key)
            else:
                metadata[item['file']] = data.decode('utf-8')
        encoded = json.dumps(metadata, ensure_ascii=False).encode()
        objects['private-metadata'] = verified_media(encoded, lesson, 'private-metadata', media_key)
        descriptors[lesson] = {}
        for kind, (manifest, ciphertext) in objects.items():
            filename = sha256(ciphertext).hexdigest() + '.enc'
            (output / filename).write_bytes(ciphertext)
            descriptors[lesson][kind] = dict(file=filename, manifest=manifest)
    # A failed or incomplete run has no usable index.
    (output / 'index.json').write_text(json.dumps(descriptors), encoding='utf-8')
