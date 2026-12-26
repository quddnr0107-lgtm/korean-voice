"""Apply sample-exact edits to a joined lecture and remap its segment times.
edits: [{"a":int,"b":int,"fill":[{"z":n}|{"p":"file.flac"}],"map":[[old,new_in_fill],...]}] in 44.1 kHz samples of the joined audio, sorted, non-overlapping."""
import json, subprocess, sys
import numpy as np
RATE = 44100; F = 220

def pcm(path):
    raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0', '-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-'],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype='<f4')

def splice(base, edits, patch_dir, load=pcm):
    up = np.linspace(0, 1, F, dtype='f4'); out = []; cur = 0; marks = []; n = 0
    for e in edits:
        a, b = e['a'], e['b']; assert cur <= a <= b <= len(base), ('edit order', a, b, cur)
        left = base[cur:a].copy()
        if cur and len(left) >= F: left[:F] *= up
        if len(left) >= F: left[-F:] *= up[::-1]
        out.append(left); n += len(left); fill = []
        for p in e['fill']: fill.append(np.zeros(p['z'], 'f4') if 'z' in p else load(f"{patch_dir}/{p['p']}"))
        size = sum(map(len, fill)); out += fill
        marks.append((a, b, n, size, [[a, 0]] + [m for m in e.get('map', [])] + [[b, size]])); n += size; cur = b
    left = base[cur:].copy()
    if cur and len(left) >= F: left[:F] *= up
    out.append(left)
    new = np.concatenate(out)
    def at(s):
        shift = 0
        for a, b, start, size, pts in marks:
            if s < a: break
            if s <= b:
                xs, ys = zip(*pts); return start + float(np.interp(s, xs, ys))
            shift = start + size - b
        return s + shift
    return new, at

def main():
    base_wav, meta_in, edits_json, patch_dir, wav_out, meta_out = sys.argv[1:7]; override = sys.argv[7] if len(sys.argv) > 7 else None
    base = pcm(base_wav); m = json.load(open(meta_in, encoding='utf-8')); edits = json.load(open(edits_json))
    assert m['sample_rate'] == RATE and abs(len(base) - m['total_samples']) <= 2304, (len(base), m['total_samples'])
    base = base[:m['total_samples']] if len(base) >= m['total_samples'] else np.r_[base, np.zeros(m['total_samples'] - len(base), 'f4')]
    new, at = splice(base, edits, patch_dir)
    segs = [dict(start_cp=g['start_cp'], end_cp=g['end_cp'], start_s=at(g['start_s'] * RATE) / RATE, end_s=at(g['end_s'] * RATE) / RATE) for g in m['segments']]
    text = m['narration_text']
    if override:  # paragraphs added to the manuscript after the live recording: new text and measured times
        o = json.load(open(override, encoding='utf-8')); assert abs(o['total_samples'] - len(new)) <= 2, (o['total_samples'], len(new)); text, segs = o['narration_text'], o['segments']
    segs[-1]['end_s'] = len(new) / RATE
    assert all(x['start_s'] <= x['end_s'] for x in segs) and all(x['start_s'] <= y['start_s'] + 1e-6 for x, y in zip(segs, segs[1:])), 'segment order'
    peak = float(np.abs(new).max()); assert peak <= 1.0 and np.isfinite(new).all(), peak
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'f32le', '-ar', str(RATE), '-ac', '1', '-i', 'pipe:0', '-c:a', 'pcm_s16le', wav_out],
                   input=new.astype('<f4').tobytes(), check=True)
    json.dump(dict(narration_text=text, segments=segs, total_samples=len(new), sample_rate=RATE), open(meta_out, 'w', encoding='utf-8'), ensure_ascii=False)
    print('edits', len(edits), 'seconds', round(len(base) / RATE, 1), '->', round(len(new) / RATE, 1))

if __name__ == '__main__': main()
