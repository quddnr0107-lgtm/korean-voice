"""Rank candidates per sentence by speech recognition against the script; pack best + runners-up. prints ids and numbers only
usage: pick.py ITEMS CANDIDATES MODEL_DIR OUT_TAR"""
import io, json, sys, tarfile
from pathlib import Path
import numpy as np, sherpa_onnx, soundfile as sf
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cmp_ko import cer
items, cand, md = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2]), Path(sys.argv[3]); missing = []; rep = {}
rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(md / 'model.int8.onnx'), tokens=str(md / 'tokens.txt'), language='ko', use_itn=False, num_threads=4)
with tarfile.open(sys.argv[4], 'w') as tar:
    def add(name, b): t = tarfile.TarInfo(name); t.size = len(b); tar.addfile(t, io.BytesIO(b))
    for it in items:
        rows = []
        for f in sorted(cand.glob(it['id'] + '-*.wav')):
            x, sr = sf.read(f, dtype='float32'); s = rec.create_stream(); s.accept_waveform(sr, x); rec.decode_stream(s)
            c, extra = cer(it['text'], s.result.text); dur = len(x) / sr
            rows.append((c > .12 or extra >= 2, round(c, 2), abs(dur - .2 * it['chars'] - .4), f, extra, round(dur, 2), s.result.text))
        rows.sort(key=lambda r: r[:3])
        if not rows: missing.append(it['id']); print(it['id'], 'NONE'); continue
        for n, r in enumerate(rows[:3]): add(f"{it['id']}{'-r%d' % n if n else ''}.wav", r[3].read_bytes())
        rep[it['id']] = [[r[1], r[4], r[5], r[6]] for r in rows]
        print(it['id'], [(r[1], r[4], r[5]) for r in rows], 'DOUBT' if rows[0][0] else 'ok', flush=True)
    add('report.json', json.dumps(rep, ensure_ascii=False).encode())
print('sentences', len(items), 'missing', missing)
