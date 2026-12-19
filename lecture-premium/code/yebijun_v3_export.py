"""Owner-only: open the live Bora lecture audio inside the protected job for v3 video rendering.
download: fetch encrypted release inputs (network, no key).
open:     decrypt to plaintext files under RUNNER_TEMP (key, no network)."""
import argparse, base64, hashlib, json, os, socket, subprocess
from pathlib import Path
import delivery, lecture_crypto as crypto, lecture_pack as pack
from namespace_guard import validate_snapshot

REPOSITORY = 'quddnr0107-lgtm/korean-voice'
RELEASES = {  # course -> (tag, pinned index sha256 or None)
    'TB': ('bora-fp32-tb-single-pass-v1-20261114', '174fce697dc12f9aa3d6da7d6e98ddd8e9c1a3c79ac7e6ba39ef1b9de2dd1290'),
    'DR': ('bora-fp32-dr-single-pass-v1-20261114', '96010d3c26f0b27180162c2cda9488f1a81622defdff57593e3167202181984d'),
    'RL': ('bora-fp32-rl-single-pass-v1-20261114', '4be4c78bfbb45affd31ecdad418b750397b6fe37856fa563caa4b8f1a99131ef'),
    'RL-027': ('bora-fp32-rl027-art15p3-v2-20261119', '2370ff56cce9c4ffa23d53fae1ec9c9580d6d4c28dc035187816bba524331fc7'),
    'MS': ('bora-fp32-ms-single-pass-v1-20261114', None),
}

def course_of(ident):
    return 'RL-027' if ident == 'RL-027' else ident[:2]

def index_rows(directory, course):
    tag, pinned = RELEASES[course]
    raw = delivery.read(directory / 'index.json', 256 * 1024)
    if pinned and hashlib.sha256(raw).hexdigest() != pinned:
        raise ValueError('release index digest')
    index = delivery.loads(raw)
    if index.get('release_tag') != tag:
        raise ValueError('release index tag')
    return {row['id']: row['sha256'] for row in index['lessons']}

def descriptor_for(directory, ident, digest):
    raw = delivery.read(directory / delivery.descriptor_name(ident), 512 * 1024)
    if crypto.digest(raw) != digest:
        raise ValueError('release descriptor digest')
    return delivery.check_descriptor(delivery.loads(raw), ident)

def download(root, ident):
    course = course_of(ident); tag = RELEASES[course][0]
    directory = root / ident; directory.mkdir(mode=0o700, parents=True)
    cmd = ['gh', 'release', 'download', tag, '--repo', REPOSITORY, '--dir', str(directory)]
    subprocess.run([*cmd, '--pattern', 'index.json'], check=True)
    rows = index_rows(directory, course)
    subprocess.run([*cmd, '--pattern', delivery.descriptor_name(ident)], check=True)
    d = descriptor_for(directory, ident, rows[ident])
    subprocess.run([*cmd, '--pattern', delivery.media_name(ident, 'audio', d['audio']),
                    '--pattern', delivery.media_name(ident, 'content', d['content'])], check=True)

def open_lesson(root, out, ident, media_key):
    course = course_of(ident); directory = root / ident
    d = descriptor_for(directory, ident, index_rows(directory, course)[ident])
    audio, content = d['audio'], d['content']
    an, cn = delivery.media_name(ident, 'audio', audio), delivery.media_name(ident, 'content', content)
    blob = delivery.read(directory / an, delivery.cap_for(an)); meta = delivery.read(directory / cn, delivery.cap_for(cn))
    delivery.check_media(audio, blob, ident, 'audio'); delivery.check_media(content, meta, ident, 'private-metadata')
    raw, _ = crypto.open_range(media_key, content, meta, expected_id=ident, expected_kind='private-metadata',
                               expected_key_id=delivery.KEY_ID)
    record = delivery.loads(raw)
    if record['id'] != ident or record['audio_pack_sha256'] != audio['pack_sha256'] or not record['segments']:
        raise ValueError('audio and timing identity')
    target = out / ident; target.mkdir(mode=0o700, parents=True)
    (target / 'metadata.json').write_bytes(raw)
    names = []
    for part in audio['parts']:
        s = part['pack_offset']; e = s + part['cipher_bytes']
        mp3 = pack.open_part(media_key, part, blob[s:e], expected_id=ident, expected_part_index=part['part_index'],
                             expected_pack_id=audio['object_id'])
        name = f"part-{part['part_index']:03d}.mp3"; (target / name).write_bytes(mp3); names.append(name)
    (target / 'parts.txt').write_text(''.join(f"file '{n}'\n" for n in names))
    print(f'{ident}: opened {len(names)} parts, {len(record["segments"])} segments', flush=True)

def main():
    p = argparse.ArgumentParser(); sub = p.add_subparsers(dest='action', required=True)
    a = sub.add_parser('download'); a.add_argument('root', type=Path); a.add_argument('ids', nargs='+')
    b = sub.add_parser('open'); b.add_argument('root', type=Path); b.add_argument('out', type=Path)
    b.add_argument('expected_uid', type=int); b.add_argument('host_namespace'); b.add_argument('ids', nargs='+')
    x = p.parse_args()
    if x.action == 'download':
        for i in x.ids: download(x.root, i)
        return
    validate_snapshot(os.getuid(), x.expected_uid, socket.if_nameindex(), Path('/proc/net/route').read_text(),
                      os.readlink('/proc/self/ns/net'), x.host_namespace, Path('/proc/net/ipv6_route').read_text())
    key = base64.b64decode(os.environ.pop('ADMIN_LAW_PREMIUM_MEDIA_KEY_B64'), validate=True)
    if len(key) != 32: raise ValueError('media key not configured')
    for i in x.ids: open_lesson(x.root, x.out, i, key)

if __name__ == '__main__':
    main()
