"""Find broken sentences in one 경비지도사 voice file (long silence or far too long for its text).
usage: python3 check_audio.py ID WORKDIR
Prints numbers only (sentence index, seconds, character count) — never text or audio."""
import json, os, subprocess, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_one import call

def main(lid, work):
    work = Path(work); os.umask(0o077); work.mkdir(parents=True, exist_ok=True)
    timing = json.loads(call('GET', f'/audio/{lid}.json')[1])
    (work / 'a.mp3').write_bytes(call('GET', f'/audio/{lid}.mp3')[1])
    pcm = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(work / 'a.mp3'), '-ac', '1', '-ar', '24000', '-f', 's16le', '-'],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    hop = 1200  # 50 ms
    rms = np.sqrt(np.convolve(x * x, np.ones(hop) / hop, 'valid')[::hop] + 1e-12)
    loud = 20 * np.log10(rms) > -40
    out = []
    for t in timing['sentence_timing']:
        a, b = t['start_sample'] // hop, t['end_sample'] // hop
        seg = loud[a:b]; dur = (t['end_sample'] - t['start_sample']) / 24000; n = len(t['text'].replace(' ', ''))
        run = best = 0
        for v in seg[4:-4] if len(seg) > 8 else []:
            run = 0 if v else run + 1; best = max(best, run)
        sil = best * hop / 24000
        if sil >= 2.0 or (dur > 6 and dur / max(n, 1) > 0.40):
            out.append([t['index'], round(dur, 1), n, round(sil, 1)])
    print('CHECK', lid, len(timing['sentence_timing']), json.dumps(out, separators=(',', ':')))
    for f in work.iterdir(): f.unlink()

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
