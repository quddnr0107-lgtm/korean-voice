"""Join the live audio parts sample-exactly: decode each MP3 part, trim/pad it to its declared sample count.
(Stream-copy concatenation keeps every part's encoder padding, so the audio drifts behind the segment clock.)"""
import json, subprocess, sys
src, dst = sys.argv[1:3]
P = json.load(open(f'{src}/parts.json')); rate = P['sample_rate']; out = bytearray(); raw = 0
for p in P['parts']:
    pcm = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', f"{src}/{p['file']}", '-map', '0:a:0', '-ac', '1',
                          '-ar', str(rate), '-f', 's16le', '-'], capture_output=True, check=True).stdout
    raw += len(pcm) // 2; want = p['samples'] * 2
    out += pcm[:want] + bytes(max(0, want - len(pcm)))
assert len(out) // 2 == P['total_samples'], (len(out) // 2, P['total_samples'])
subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 's16le', '-ar', str(rate), '-ac', '1', '-i', 'pipe:0', dst],
               input=bytes(out), check=True)
print('joined', len(P['parts']), 'parts:', P['total_samples'], 'samples (decoded parts held', raw - P['total_samples'], 'extra)')
