"""Seal a fixed lecture as the site's 48 kbps playback pack (offline, media key in MEDIA_KEY).
usage: pack48.py HOST_NS OUT ID=orig_meta.json,fixed_meta.json,fixed.wav ..."""
import base64, json, os, socket, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parents[1] / 'lecture-premium' / 'code'))
import lecture_crypto as crypto, lecture_pack as pack
from mp3_gapless48 import repair
from namespace_guard import validate_snapshot
import numpy as np
RATE, KEY_ID = 44100, 'integrated-lectures-media-v1'
enc = lambda v: json.dumps(v, ensure_ascii=True, separators=(',', ':'), sort_keys=True).encode()
def need(ok, m):
    if not ok: raise SystemExit('pack48: ' + m)
def pcm(p): return subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(p), '-map', '0:a:0', '-c:a', 'pcm_s16le', '-ar', str(RATE), '-ac', '1', '-f', 's16le', '-'], capture_output=True, check=True).stdout
def bounds(segs, total, limit=60 * RATE):
    st = sorted({s['start_sample'] for s in segs} | {total}); en = sorted({s['end_sample'] for s in segs}); r = [0]
    while r[-1] < total:
        c = [s for s in st if r[-1] < s <= r[-1] + limit] or [s for s in en if r[-1] < s <= r[-1] + limit]
        r.append(max(c) if c else min(total, r[-1] + limit))
    return r
def one(key, ident, orig, fixed, wav, out):
    rec = json.load(open(orig, encoding='utf-8')); fx = json.load(open(fixed, encoding='utf-8')); need(rec['id'] == ident, 'identity')
    raw = pcm(wav); total = len(raw) // 2; need(total == fx['total_samples'], 'samples'); dur = total / RATE
    text = fx['narration_text']; u16 = [0]
    for c in text: u16.append(u16[-1] + (2 if ord(c) > 0xffff else 1))
    old = rec['segments'] if rec['narration_text'] == text and len(rec['segments']) == len(fx['segments']) else None
    segs, cp, prev = [], 0, 0
    for k, g in enumerate(fx['segments']):
        last = k == len(fx['segments']) - 1
        a, b = cp, len(text) if last else fx['segments'][k + 1]['start_cp']
        need(g['start_cp'] <= a + 4 and b > a, 'coverage')
        s0 = max(prev, round(g['start_s'] * RATE)); s1 = total if last else max(s0 + 1, round(g['end_s'] * RATE))
        z = dict(old[k]) if old else {}
        z.update(start_cp=a, end_cp=b, start_utf16=u16[a], end_utf16=u16[b], text=text[a:b], start_sample=s0, end_sample=s1, start_s=s0 / RATE, end_s=s1 / RATE)
        segs.append(z); cp, prev = b, s1
    pid, heads, sealed = os.urandom(16).hex(), [], bytearray(); B = bounds(segs, total)
    with tempfile.TemporaryDirectory() as t:
        for i, (lo, hi) in enumerate(zip(B, B[1:])):
            d = Path(t) / 'p.mp3'
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-y', '-f', 's16le', '-ar', str(RATE), '-ac', '1', '-i', 'pipe:0', '-map_metadata', '-1', '-c:a', 'libmp3lame', '-b:a', '48k', '-write_xing', '1', str(d)], input=raw[lo * 2:hi * 2], check=True)
            n = len(pcm(d)) // 2
            if 1 < n - (hi - lo) <= 46: d.write_bytes(repair(d.read_bytes(), hi - lo, n)); n = len(pcm(d)) // 2
            need(abs(n - (hi - lo)) <= 1, f'part duration {n - (hi - lo)}')
            chunk = d.read_bytes(); h, ct = pack.seal_part(key, chunk, ident, pid, i, lo, hi, len(sealed))
            need(pack.open_part(key, h, ct, expected_id=ident, expected_part_index=i, expected_pack_id=pid) == chunk, 'roundtrip'); sealed += ct; heads.append(h)
    audio = bytes(sealed); man = pack.make_pack_manifest(ident, pid, heads, audio)
    x = np.frombuffer(raw, '<i2') / 32768; peak = float(np.abs(x).max()); need(peak < 1, 'peak')
    keep = {k: rec[k] for k in ('access', 'ai_generated', 'course', 'id', 'title', 'human_listening_verified') if k in rec}
    meta = dict(keep, narration_text=text, segments=segs, sample_rate=RATE, total_samples=total, audio_pack_sha256=man['pack_sha256'], playback_encoding='verified-bora-48k-v2-20261226',
                repaired_from_assembly_sha256=rec.get('assembly_sha256'), validation=dict(finite=True, clipped_samples=0, duration_s=dur, peak=peak, sample_count=total))
    m, sm = crypto.seal(key, enc(meta), ident, 'private-metadata', KEY_ID)
    need(crypto.open_range(key, m, sm, expected_id=ident, expected_kind='private-metadata', expected_key_id=KEY_ID)[0] == enc(meta), 'metadata roundtrip')
    (out / f"{ident}.content.{m['object_id']}.bin").write_bytes(sm); (out / f'{ident}.audio.{pid}.bin').write_bytes(audio)
    (out / f'{ident}.descriptor.json').write_bytes(enc(dict(version='integrated-lecture-output/v2', lesson_id=ident, audio=man, content=m)))
    print(ident, 'playback pack', len(heads), 'parts', round(dur, 1), 's', flush=True)
def main():
    validate_snapshot(os.getuid(), os.getuid(), socket.if_nameindex(), Path('/proc/net/route').read_text(), os.readlink('/proc/self/ns/net'), sys.argv[1], Path('/proc/net/ipv6_route').read_text())
    key = base64.b64decode(os.environ.pop('MEDIA_KEY'), validate=True); need(len(key) == 32, 'key'); out = Path(sys.argv[2]); out.mkdir()
    for a in sys.argv[3:]:
        i, p = a.split('=', 1); one(key, i, *p.split(','), out)
if __name__ == '__main__': main()
