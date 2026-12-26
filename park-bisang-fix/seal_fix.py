"""Seal all 298 lectures (repaired ones from the new private folder, the rest from the private originals) with the site's public key.
usage: seal_fix.py AUDIO_VERSION OUT RELEASE SHARD OF   writes .bin files and part-index-<shard>.json; no plain text leaves memory"""
import hashlib, json, os, sys
from pathlib import Path
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H))
import bisang_seal as s, window
av, out, release, n, k = sys.argv[1], Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5]); out.mkdir(parents=True, exist_ok=True)
receiver = json.loads((H / 'receiver.json').read_text()); s.receiver_key(receiver)
fixed = set(json.loads((H / 'lessons.json').read_text())); ids = json.loads((H / 'all-lessons.json').read_text()); assert len(ids) == 298 and fixed <= set(ids)
if len(sys.argv) > 6 and sys.argv[6]: assert set(sys.argv[6].split(',')) <= set(ids); ids = sys.argv[6].split(',')  # 몇 편만 다시 봉인
index, cat = {}, {}
for lid in ids[n::k]:
    base = f'bisang-audio-{av}/{lid}' if lid in fixed else f'bisang-audio-src-20261219/{lid}'
    audio, timing = window.get(base + '.mp3'), window.get(base + '.json'); meta = json.loads(timing)
    assert meta['lesson'] == lid and meta['bytes'] == len(audio) and meta['sha256'] == hashlib.sha256(audio).hexdigest(), lid
    entry, blobs = s.seal_lesson(receiver, lid, audio, timing)
    for kind, blob in blobs.items(): (out / f"{lid}.{kind}.{entry[kind]['object_id']}.bin").write_bytes(blob)
    index[lid] = entry; cat[lid] = {'bytes': len(audio), 'sha256': meta['sha256'], 'timingBytes': len(timing), 'timingSha256': hashlib.sha256(timing).hexdigest(), 'seconds': round(meta['sample_count'] / 24000)}
(out / f'part-index-{n:02d}.json').write_text(json.dumps({'version': s.VERSION, 'key_id': receiver['key_id'], 'repository': os.environ['GITHUB_REPOSITORY'], 'release': release, 'lessons': index}, sort_keys=True))
(out / f'part-catalog-{n:02d}.json').write_text(json.dumps(cat, sort_keys=True)); print('sealed', len(index))
