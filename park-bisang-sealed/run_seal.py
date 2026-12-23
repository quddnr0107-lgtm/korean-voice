"""298편 봉인 실행기. 평문은 러너 임시 폴더에서만 잠깐 있고, 봉인본(.bin)과 색인만 남긴다."""
import hashlib, json, os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import bisang_seal as s

root = Path(__file__).parent
out = Path(sys.argv[1]); tmp = Path(sys.argv[2]); release = sys.argv[3]
out.mkdir(parents=True, exist_ok=True); tmp.mkdir(parents=True, exist_ok=True)
receiver = json.loads((root / 'receiver.json').read_text()); s.receiver_key(receiver)
lessons = json.loads((root / 'lessons.json').read_text())
assert len({l['id'] for l in lessons}) == len(lessons) == 298
index = {'version': s.VERSION, 'key_id': receiver['key_id'], 'repository': os.environ['GITHUB_REPOSITORY'], 'release': release, 'lessons': {}}
for n, l in enumerate(lessons, 1):
    lid = l['id']
    for f in tmp.glob('*'): f.unlink()
    subprocess.run(['gh', 'release', 'download', l['tag'], '-p', lid + '.mp3', '-p', lid + '.json', '-D', str(tmp)], check=True)
    audio = (tmp / (lid + '.mp3')).read_bytes(); timing = (tmp / (lid + '.json')).read_bytes()
    assert len(audio) == l['audio_bytes'] and hashlib.sha256(audio).hexdigest() == l['audio_sha256'], lid + ' audio pin'
    assert len(timing) == l['timing_bytes'] and hashlib.sha256(timing).hexdigest() == l['timing_sha256'], lid + ' timing pin'
    entry, blobs = s.seal_lesson(receiver, lid, audio, timing)
    for kind, blob in blobs.items():
        (out / f"{lid}.{kind}.{entry[kind]['object_id']}.bin").write_bytes(blob)
    index['lessons'][lid] = entry
    del audio, timing
    if n % 25 == 0: print('sealed', n, flush=True)
for f in tmp.glob('*'): f.unlink()
(out / 'bisang-sealed-index.json').write_text(json.dumps(index, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n')
print('done', len(index['lessons']), 'index sha256', hashlib.sha256((out / 'bisang-sealed-index.json').read_bytes()).hexdigest())
