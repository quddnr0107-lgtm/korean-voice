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

MS_PINS = Path(__file__).resolve().parents[2] / 'yebijun-v3' / 'ms-descriptors.json'

def index_rows(directory, course):
    tag, pinned = RELEASES[course]
    if course == 'MS':  # the MS release is a draft without index.json; descriptor digests are pinned in the repo
        index = json.loads(MS_PINS.read_text())
        if index.get('release_tag') != tag:
            raise ValueError('pinned descriptor tag')
        return {row['id']: row['sha256'] for row in index['lessons']}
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

_ASSETS = {}

def _asset_ids(tag):
    """name -> asset id; works for draft releases too (gh release download cannot see drafts by tag)."""
    if tag not in _ASSETS:
        rels = json.loads(subprocess.run(['gh', 'api', '--paginate', '--slurp', f'repos/{REPOSITORY}/releases?per_page=100'],
                                         check=True, capture_output=True, text=True).stdout)
        rid = [r['id'] for page in rels for r in page if r['tag_name'] == tag]
        if len(rid) != 1: raise ValueError(f'release not found: {tag}')
        pages = json.loads(subprocess.run(['gh', 'api', '--paginate', '--slurp', f'repos/{REPOSITORY}/releases/{rid[0]}/assets?per_page=100'],
                                          check=True, capture_output=True, text=True).stdout)
        _ASSETS[tag] = {a['name']: a['id'] for page in pages for a in page}
    return _ASSETS[tag]

def _fetch(tag, directory, name):
    ids = _asset_ids(tag)
    if name not in ids: raise ValueError(f'asset not found: {name}')
    with open(directory / name, 'xb') as f:
        subprocess.run(['gh', 'api', '-H', 'Accept: application/octet-stream', f'repos/{REPOSITORY}/releases/assets/{ids[name]}'],
                       check=True, stdout=f)

def download(root, ident):
    course = course_of(ident); tag = RELEASES[course][0]
    directory = root / ident; directory.mkdir(mode=0o700, parents=True)
    if course != 'MS': _fetch(tag, directory, 'index.json')
    rows = index_rows(directory, course)
    _fetch(tag, directory, delivery.descriptor_name(ident))
    d = descriptor_for(directory, ident, rows[ident])
    if not os.environ.get('META_ONLY'): _fetch(tag, directory, delivery.media_name(ident, 'audio', d['audio']))
    _fetch(tag, directory, delivery.media_name(ident, 'content', d['content']))

def open_lesson(root, out, ident, media_key):
    course = course_of(ident); directory = root / ident
    d = descriptor_for(directory, ident, index_rows(directory, course)[ident])
    audio, content = d['audio'], d['content']
    an, cn = delivery.media_name(ident, 'audio', audio), delivery.media_name(ident, 'content', content)
    meta_only = bool(os.environ.get('META_ONLY'))
    blob = None if meta_only else delivery.read(directory / an, delivery.cap_for(an)); meta = delivery.read(directory / cn, delivery.cap_for(cn))
    if not meta_only: delivery.check_media(audio, blob, ident, 'audio')
    delivery.check_media(content, meta, ident, 'private-metadata')
    raw, _ = crypto.open_range(media_key, content, meta, expected_id=ident, expected_kind='private-metadata',
                               expected_key_id=delivery.KEY_ID)
    record = delivery.loads(raw)
    if record['id'] != ident or record['audio_pack_sha256'] != audio['pack_sha256'] or not record['segments']:
        raise ValueError('audio and timing identity')
    target = out / ident; target.mkdir(mode=0o700, parents=True)
    (target / 'metadata.json').write_bytes(raw)
    if meta_only:
        print(f'{ident}: opened metadata, {len(record["segments"])} segments', flush=True); return
    names = []
    for part in audio['parts']:
        s = part['pack_offset']; e = s + part['cipher_bytes']
        mp3 = pack.open_part(media_key, part, blob[s:e], expected_id=ident, expected_part_index=part['part_index'],
                             expected_pack_id=audio['object_id'])
        name = f"part-{part['part_index']:03d}.mp3"; (target / name).write_bytes(mp3); names.append(name)
    (target / 'parts.txt').write_text(''.join(f"file '{n}'\n" for n in names))
    (target / 'parts.json').write_text(json.dumps(dict(sample_rate=audio['sample_rate'], total_samples=audio['total_samples'],
        parts=[dict(file=n, samples=p['end_sample'] - p['start_sample']) for n, p in zip(names, audio['parts'])])))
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
