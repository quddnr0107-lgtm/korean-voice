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
                objects['audio'] = verified_pack(data, lesson, media_key)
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

from lecture_pack import seal_part, open_part, make_pack_manifest, validate_pack
import os
import struct

# Independently decoded frame windows and hashes. End positions are exclusive.
WINDOWS = {'RL-005': [(0, 2107, 0, 2425007, 'd80cf3c6fabfac3ae299537ff066937548a6da56a0e1ac79435684649dad4fb9'), (2102, 4057, 2425007, 4671407, '1b365d1ccc088d9744f6caeaea6926939c425c09d524add5202c888cdefcb623'), (4052, 5988, 4671407, 6895919, '6c8dec73a76f1b0c1526a2b305c2fb239fab2f2123fd245cb06ed4d36d8947dc'), (5983, 8085, 6895919, 9311663, 'ea6305fcc6b07430dba9b75fcc5c62710e6d69585ca50ed5f7376a3544fcd541'), (8080, 10025, 9311663, 11546543, '600709d78183373e5cbf9a0cd5051c7217a37bf9712ef8b1400a48f7e204a3e7'), (10020, 11949, 11546543, 13762991, '1fec3fbec802c21c5fb519a52ee7581a1ed10a14d18241509c8922e8f7d4a84e'), (11944, 14011, 13762991, 16138415, 'e87804a4749932a12d54b18bad01edb132ea504de19dad9f176ec00a7e006a9d'), (14006, 16063, 16138415, 18502319, '7327e189569cdf0d11b109dd8ac63f52022604688435438d10bfc7dd99db1284'), (16058, 18158, 18502319, 20915759, '7a4326da2ee62c0603cc5d357784e8f1e0eaab578b5a3ba178becdf88f606a5c'), (18153, 20249, 20915759, 23324591, '21cf55dd0cfce803a68692bdf32f9eda2590d41550718a02b665184f40bd46d7'), (20244, 22311, 23324591, 25700015, 'f6a53e9f27543a617e7ec7c1a63c7dd70e76c1bd2185439a298908a35cce3ad0'), (22306, 24248, 25700015, 27931439, '34fc2ed1cb1bcb0c36d4a1722f6d11d499b509b2437fce4d13a504b91236fc09'), (24243, 26264, 27931439, 30253871, 'ab2f1bd342554cee63af543c17f5184f271cf8a7eb8b04ae5cb3d4feba778e73'), (26259, 28068, 30253871, 32332079, '075d9aa5c2deae1f593330a730bc88a8d72504b64a128f4bb56f2f9cbdffb5c2'), (28063, 30033, 32332079, 34595759, '4b060d4023a409521b46552250a79c615fa2ac1047d07f2949c113fa069a4992'), (30028, 31778, 34595759, 36605999, '5435111c9e0c07f8d1ae6c90ea64f10cb232e7fdb46618fed17b1425a107b8f0'), (31773, 33884, 36605999, 39032111, 'dc4d040108a6d2785bcad897fb365834a1bb2226f3daa7470a4bbbf8ab12f42d'), (33879, 35925, 39032111, 41383343, '8b0370ee465a73f1ce0e0fd9aa009e6b6f6d83c37bd5b35ec9201a2722be6001'), (35920, 37673, 41383343, 43397039, '72ec975b7afcee4bff887eedc7232d00f2f850313f71050f874472904670d6c5'), (37668, 39635, 43397039, 45657263, 'f0c4be02bc30c08fefa80cbb8cabfbc7e9365b11c2f9b976e14f981a1a88ae0d'), (39630, 41315, 45657263, 47592623, '5e33a126c959eab22135c5eaafea00c22775e3cb76aa9ccfa33e92d321ecc13e'), (41310, 43353, 47592623, 49940399, 'e21ee993ab7daaa94f344814ac6c4af5140d6cccd67f3d3effc7bd7c92d4be9b'), (43348, 45329, 49940399, 52216751, 'e60b7200b16baa6df1575aeb4543f123b442af8f62aa4700270db8c8b2bf91ab'), (45324, 47421, 52216751, 54626735, '2fd02233f788843b5718828ba91ff447eeec5490326c49f04715dbd7eec4c10c'), (47416, 49174, 54626735, 56646191, 'b63bd4a841b9a3749b4011007130e2200cfb9e08cb2b1d5aefa9977ddfac8239'), (49169, 51008, 56646191, 58758959, 'db162946d80f292c0cb6204d70ecb1f93e6c5fddbf19e685f5c7268e75275a13'), (51003, 52883, 58758959, 60918959, 'd01958d7eeac3654b72021a9e3a9a5186abcc137e8d572d71652d15a4cc67e1a'), (52878, 54974, 60918959, 63327791, '7f92cbfb11068086d0a42e80bb85aa949590dc19f660ba125b3ee33da9ca52a2'), (54969, 56710, 63327791, 65327663, '90223b526c5758a312b85630b7e5d9ab74604b4e41b9ba5512df84ad480aa6d8'), (56705, 58706, 65327663, 67627055, '26a24e12b0d7f9a86ed4632e1b53e667a2f1446f1040396027585cc6c8e644de'), (58701, 60777, 67627055, 70012847, '8bf2c745d45c8a4e45055ad3fc84393d5cc23e5bc9162dbee5170d9c6e7f09b4'), (60772, 62729, 70012847, 72261551, 'c36378ed715de24535b1d2b3c3029dd3418c2aa67081053693938bfa5cc67121'), (62724, 64831, 72261551, 74683055, 'a3aa935252aa1fbee24f731ae37bcfbe59e837d99353c562c5c13fdaf0e2fe2d'), (64826, 66839, 74683055, 76996271, '7fa0047ad0b9f569938619c7a4c4efe956e6b6e44ac7e6ca64c999185a00e4aa'), (66834, 68912, 76996271, 79384367, 'afcef696547fac80d129b4fd60a3c23321dca54912b4f27648752ace24f6ff76'), (68907, 70939, 79384367, 81719471, '02fcf8d117d1958929bc67b831f2cc205714d9033a15cf77196d9cd60ef285fe'), (70934, 72916, 81719471, 83996975, '0810fe17eaf9d314c669acd3281ddb42668c40d63335ed2b31119b40d93c89ee'), (72911, 74996, 83996975, 86393135, 'fe66716477bbd71892939fb558a8c47182376a7a65702fd9a0d0373d1acee6ef'), (74991, 76973, 86393135, 88670639, 'b6fb5e1b9b763f27f920712aedecab70667d2661ad9c320da4e46cab3f052512'), (76968, 77796, 88670639, 89619525, 'dd51f71ecade5cafd1f139bc0b770176ed5d92c291e1ab18ec46dca5ca911feb')], 'DR-047': [(0, 1974, 0, 2271791, '578a865cb5e76a735dc67097f9de9b9a638427173b66006c8d431389b809208c'), (1969, 4020, 2271791, 4628783, '555e28f7e89d1ecc8a78de6e04571e8d73880fa2bf243986204dd65a0c4fb71e'), (4015, 5950, 4628783, 6852143, '2cde7734fe3f835b0b0db7d4617055815b1b58b23619ced6db0c9c9b471067e8'), (5945, 7889, 6852143, 9085871, 'b3f64c3b46337b4a7e11470120507d8ebddbf552ac39b54f4ad1d3f37e7eec56'), (7884, 9768, 9085871, 11250479, '3df760978d0cdc0c54c24f5f1b1931325f27c52dd9281cec4363eba7291fd68a'), (9763, 11752, 11250479, 13536047, 'ffccfa47de865a497fc4123b746373d9561ed1407cf2178d5e8c3bedeab6139c'), (11747, 13748, 13536047, 15835439, '0269c977548d133fcc2803658f2f2fef33c2296c3f51ebca5bca4d0a58044e58'), (13743, 15761, 15835439, 18154415, '0720d8298f1dcd607241499f1fe2ccbfe527521aaa3531b42c49daba26c99487'), (15756, 17420, 18154415, 20065583, 'ddc32f944ce86a9d1e0f72b3ee08ff33660c7b7e159a4fd7df96d2fee7bc1ee2'), (17415, 19479, 20065583, 22437551, 'ea4a86bc6f65ad0040c6f2abc691546460a91bf6b5ae839228ac3312fab4e58a'), (19474, 21553, 22437551, 24826799, '44109de064e7876f9964ad8952ad62b7c411faff33f60114659419344f6ab235'), (21548, 23449, 24826799, 27010991, '53d4c089bb652199a4a55703b003fe3e99ff1e75be98b6f42932fd1077d8cf56'), (23444, 25217, 27010991, 29047727, 'b5cdf1b0bdfae16aeeca67c422efdd5cb2a9f3263be2b77d84ef8dba564a2484'), (25212, 27069, 29047727, 31181231, 'e4876d05c1bf83dc1d3cfe4fdf7c6e53cba270f33ce56a6c682a6fdf311efd58'), (27064, 29269, 31181231, 33715881, '88797af76284e83158a935bf11b08d48f063ab0da616213de7579f046ab562a8')]}

def verified_pack(source, lesson, key):
    position = 10 + sum((value & 127) << (7 * (3-i)) for i, value in enumerate(source[6:10]))
    frames = []
    while position < len(source):
        if source[position:position+2] != b'\xff\xfb':
            raise ValueError('unexpected MP3 framing')
        frames.append(position)
        rate = [0,32,40,48,56,64,80,96,112,128,160,192,224,256,320][source[position+2] >> 4]
        if not rate:
            raise ValueError('invalid MP3 bitrate')
        position += 144000 * rate // 44100 + ((source[position+2] >> 1) & 1)
    header = source[frames[0]:frames[1]]
    info, encoder = header.index(b'Info'), header.index(b'Lavf')
    frames = frames[1:] + [position]
    pack_id = os.urandom(16).hex()
    parts, payload = [], bytearray()
    for i, (first, stop, start, end, pin) in enumerate(WINDOWS[lesson]):
        h = bytearray(header)
        size = len(h) + frames[stop] - frames[first]
        delay = 4079 if i else int.from_bytes(h[encoder+21:encoder+24], 'big') >> 12
        padding = (stop-first)*1152 - delay - (end-start)
        struct.pack_into('>II', h, info+8, stop-first, size)
        h[info+16:info+116] = bytes(min(255, 256*(len(h)+frames[first+(stop-first)*j//100]-frames[first])//size) for j in range(100))
        h[encoder+21:encoder+24] = ((delay << 12) | padding).to_bytes(3,'big')
        h[encoder+28:encoder+32] = size.to_bytes(4,'big')
        plain = bytes(h) + source[frames[first]:frames[stop]]
        if sha256(plain).hexdigest() != pin:
            raise ValueError('approved segment mismatch')
        part, cipher = seal_part(key, plain, lesson, pack_id, i, start, end, len(payload))
        if open_part(key, part, cipher, expected_id=lesson, expected_part_index=i, expected_pack_id=pack_id) != plain:
            raise ValueError('segment verification failed')
        parts.append(part)
        payload.extend(cipher)
    blob = bytes(payload)
    manifest = make_pack_manifest(lesson, pack_id, parts, blob)
    validate_pack(manifest, blob)
    return manifest, blob
