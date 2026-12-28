"""Self-check: recognise a clip and compare with the text that was meant to be read. Returns numbers only."""
import os, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cmp_ko import cer, norm
_r = {}
def rec(kind):
    import sherpa_onnx as so
    if kind not in _r:
        d = Path(os.environ['ASR_DIR'])
        _r[kind] = (so.OfflineRecognizer.from_sense_voice(model=str(d / 'sv/model.int8.onnx'), tokens=str(d / 'sv/tokens.txt'), language='ko', use_itn=False, num_threads=4) if kind == 'sv'
                    else so.OfflineRecognizer.from_whisper(encoder=str(d / 'wh/turbo-encoder.int8.onnx'), decoder=str(d / 'wh/turbo-decoder.int8.onnx'), tokens=str(d / 'wh/turbo-tokens.txt'), language='ko', task='transcribe', num_threads=4))
    return _r[kind]
def hear(w, sr, kind):
    r = rec(kind); w = np.concatenate([np.zeros(sr // 5, np.float32), np.asarray(w, np.float32), np.zeros(sr // 5, np.float32)]); out = []
    for s in range(0, len(w), 28 * sr):
        st = r.create_stream(); st.accept_waveform(sr, w[s:s + 28 * sr]); r.decode_stream(st); out.append(st.result.text)
    return ' '.join(out)
def check(w, sr, text):
    """(score, extra): score 0 = heard exactly. Two recognisers; the better one counts."""
    a = hear(w, sr, 'sv'); c, e = cer(text, a)
    if c <= .03: return c, e, a
    b = hear(w, sr, 'wh'); c2, e2 = cer(text, b)
    return (c, e, a) if c <= c2 else (c2, e2, b)
def longest_quiet(w, sr):
    k = sr // 20; n = len(w) // k
    if n < 9: return 0.0
    db = 10 * np.log10((np.asarray(w[:n * k]).reshape(n, k) ** 2).mean(1) + 1e-12); loud = db > db.max() - 38
    i = np.flatnonzero(loud); run = best = 0
    for v in loud[i[0]:i[-1] + 1]: run = 0 if v else run + 1; best = max(best, run)
    return best / 20
