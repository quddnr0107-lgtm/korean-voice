"""Listen to every sentence of the given lectures with two recognizers and compare with the script.
usage: asr_all.py PREFIX MODELS WORK ID...    log: numbers only; transcripts go only to the private store (bisang-audio-v5/<ID>.json)"""
import json, os, subprocess, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cmp_ko import cer
R = {}
def rec(kind, md):
    import sherpa_onnx as so
    if kind not in R:
        d = Path(md)
        R[kind] = so.OfflineRecognizer.from_sense_voice(model=str(d / 'sv/model.int8.onnx'), tokens=str(d / 'sv/tokens.txt'), language='ko', use_itn=False, num_threads=1) if kind == 'sv' else \
            so.OfflineRecognizer.from_whisper(encoder=str(d / 'wh/turbo-encoder.int8.onnx'), decoder=str(d / 'wh/turbo-decoder.int8.onnx'), tokens=str(d / 'wh/turbo-tokens.txt'), language='ko', task='transcribe', num_threads=1)
    return R[kind]
def hear(job):
    kind, md, path, rows = job; x = np.load(path, mmap_mode='r'); r = rec(kind, md); out = []
    for i, a, b in rows:
        seg = np.asarray(x[a:b], np.float32) / 32768; txt = []
        for s in range(0, len(seg), 28 * 24000):
            st = r.create_stream(); st.accept_waveform(24000, seg[s:s + 28 * 24000]); r.decode_stream(st); txt.append(st.result.text)
        out.append((i, ' '.join(txt)))
    return out
def main():
    import window
    pre, md, work = sys.argv[1], sys.argv[2], Path(sys.argv[3]); work.mkdir(parents=True, exist_ok=True); fixed = set(json.loads((Path(__file__).parent / 'lessons.json').read_text())) | set(json.loads((Path(__file__).parent / 'gy-lessons.json').read_text()))
    with ProcessPoolExecutor(4) as ex:
        for lid in sys.argv[4:]:
            base = pre if pre.startswith(('bisang-audio-src', 'bisang-audio-v3/')) or lid in fixed else 'bisang-audio-src-20261219/'
            meta = json.loads(window.get(f'{base}{lid}.json')); (work / 'a.mp3').write_bytes(window.get(f'{base}{lid}.mp3'))
            pcm = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(work / 'a.mp3'), '-ac', '1', '-ar', '24000', '-f', 's16le', '-'], capture_output=True, check=True).stdout
            np.save(work / 'a.npy', np.frombuffer(pcm, np.int16)); T = {t['index']: t for t in meta['sentence_timing']}; rows = [(t['index'], t['start_sample'], t['end_sample']) for t in meta['sentence_timing']]
            def run(kind, rs): return dict(p for part in ex.map(hear, [(kind, md, str(work / 'a.npy'), rs[i:i + 12]) for i in range(0, len(rs), 12)]) for p in part)
            sv = run('sv', rows); sc = {i: cer(T[i]['text'], sv[i]) for i in sv}
            doubt = [r for r in rows if sc[r[0]][0] > .1 or sc[r[0]][1] >= 2 or sc[r[0]][1] <= -2]; wh = run('wh', doubt); bad = []
            for i, a, b in doubt:
                w = cer(T[i]['text'], wh[i]); c, e = sc[i]
                if min(c, w[0]) > .08 or min(e, w[1]) >= 1 or max(e, w[1]) <= -2: bad.append([i, round((b - a) / 24000, 1), len(T[i]['text'].replace(' ', '')), round(c, 2), e, round(w[0], 2), w[1]])
            print('HEARD', lid, json.dumps([len(rows), len(doubt), bad], separators=(',', ':')), flush=True)
            if os.environ.get('REPORT'):
                try: window.put(f"bisang-audio-{'v5' if 'src' in pre else 'v4'}/{lid}.json", json.dumps({'lesson': lid, 'base': base, 'bad': bad, 'heard': {i: [sv[i], wh[i]] for i, *_ in bad}}, ensure_ascii=False).encode())
                except SystemExit: pass  # an earlier listening record is kept
if __name__ == '__main__': main()
