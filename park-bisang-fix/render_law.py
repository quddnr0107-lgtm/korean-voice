"""Render one lecture video with the repaired voice and store it privately. usage: render_fix.py AUDIO_VERSION VIDEO_VERSION ID WORK FONTDIR"""
import hashlib, json, subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import window
av, vv, lid, work, f = sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5])
key = f'bisang-video-{vv}/{lid}.mp4'
if window.exists(key): print(lid, 'already stored'); raise SystemExit(0)
(work / 'photos').mkdir(parents=True); kit = json.loads(window.get('bisang-fix-kit-v1/shards.json'))['lessons'][lid]
raw = window.get(f'bisang-audio-{av}/{lid}.json'); timing = json.loads(raw)
if len(timing['sentence_timing']) != len(kit['sent']) or kit['sb']['states'][-1]['to'] != len(kit['sent']): raise SystemExit(f'{lid}: storyboard does not match the voice')
(work / 't.json').write_bytes(raw); (work / 'a.mp3').write_bytes(window.get(f'bisang-audio-{av}/{lid}.mp3'))
for n in ('sb', 'sent'): (work / f'{n}.json').write_text(json.dumps(kit[n], ensure_ascii=False), encoding='utf-8')
for p in kit['photos']: (work / 'photos' / f'{p}.jpg').write_bytes(window.get(f'bisang-fix-kit-v1/photos/{p}.jpg'))
t0 = time.time()
r = subprocess.run([sys.executable, '-I', str(HERE / ('render_v3_gy.py' if lid in json.loads((HERE / 'gy-lessons.json').read_text()) else 'render_v3.py')), str(work / 'sb.json'), str(work / 'sent.json'), str(work / 'out'), '--sans-r', str(f / 'NotoSansCJK-Regular.ttc'), '--sans-b', str(f / 'NotoSansCJK-Bold.ttc'),
                    '--serif', str(f / 'NotoSerifCJK-Regular.ttc'), '--timing', str(work / 't.json'), '--audio', str(work / 'a.mp3'), '--photos', str(work / 'photos')], capture_output=True, text=True)
mp4 = next(iter(sorted((work / 'out').glob('*.mp4'))), None)
if r.returncode or not mp4: raise SystemExit(f'{lid}: render failed (exit {r.returncode})')
dur = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(mp4)], capture_output=True, text=True).stdout)
if abs(dur - timing['sample_count'] / 24000) > 2: raise SystemExit(f'{lid}: video {dur}s, voice {timing["sample_count"] / 24000}s')
data = mp4.read_bytes(); print('VIDEO', lid, window.put(key, data), len(data), round(dur, 1), 'render_s', round(time.time() - t0), 'sha', hashlib.sha256(data).hexdigest()[:12])
