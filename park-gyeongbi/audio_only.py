"""Fail-closed publisher-side gate. No input or remote access."""
import hashlib, json, math, subprocess, sys
from pathlib import Path

def verify(path: Path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size < 128*1024*1024:
        raise ValueError('invalid MP3 path or size')
    args = ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)]
    md = json.loads(subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=30))
    streams = md['streams']
    if len(streams) != 1:
        raise ValueError('audio-only stream required')
    st = streams[0]
    if tuple(st.get(k) for k in ('codec_type','codec_name','sample_rate','channels','bit_rate')) != ('audio','mp3','24000',1,'48000'):
        raise ValueError('not mono 24 kHz MP3 48 kbps')
    if (set(md['format'].get('tags', {})) - {'encoder'}) or st.get('tags'):
        raise ValueError('unexpected metadata')
    second = float(md['format']['duration'])
    if not math.isfinite(second) or second <= 0:
        raise ValueError('invalid duration')
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(path),'-f','null','-'], capture_output=True, check=True, timeout=120)
    return {'sha256': hashlib.file_digest(path.open('rb'), 'sha256').hexdigest(),
            'bytes': path.stat().st_size, 'seconds': second, 'mono': True, 'kbps': 48}

if __name__ == '__main__':
    try:
        print(json.dumps(verify(Path(sys.argv[1]))))
    except Exception:
        sys.exit('Public audio gate rejected the file')
