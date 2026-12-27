"""Made-up mini lesson for testing the whole job without keys or real text. smoke.py plan ENGINE IN | base ENGINE IN TAKES PLAIN"""
import json, os, subprocess, sys
from pathlib import Path
import numpy as np
TEXT = '연습용 강의입니다.\n\n안녕하세요. 이것은 녹음 도구를 시험하는 문장입니다. 오늘은 날씨가 맑아서 산책하기 좋습니다.\n\n창문을 열면 시원한 바람이 들어옵니다. 고양이는 햇볕이 드는 자리에서 낮잠을 잡니다.\n\n연습은 여기까지입니다. 수고하셨습니다.\n'
L = 'TB-001'; ind = Path(sys.argv[3])
if sys.argv[1] == 'plan':
    sys.path.insert(0, str(Path(sys.argv[2]) / 'bora-production')); import planning
    p = planning.build_plan(L, TEXT); ind.mkdir(parents=True); k = 1
    json.dump(dict(src=TEXT, units=[k], spoken={str(k): p['units'][k]['spoken']}, trims=[], plan_units=[{q: u[q] for q in ('start_cp', 'end_cp', 'paragraph_id')} for u in p['units']]), open(ind / 'late.json', 'w'))
    st = dict(header=['시험', '연습 강의'], asset_ref='x', blocks={'a': dict(label='시험', title='연습', lines=['첫 줄', '둘째 줄'])},
              scenes=[['1.1', dict(left='a', hl=[0], title='시작', items=[['하나', '설명'], ['둘', '설명']])], ['3.1', dict(left='a', hl=[1], title='가운데', label='재구성 장면', photo='v3/smoke.jpg', items=[])]])
    from PIL import Image
    (ind / 'photos/v3').mkdir(parents=True); Image.new('RGB', (1280, 720), (90, 120, 160)).save(ind / 'photos/v3/smoke.jpg')
    json.dump(st, open(ind / 'story.json', 'w')); print(json.dumps(list(range(len(p['units'])))))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent)); from apply import pcm, RATE
    T, P = Path(sys.argv[4]), Path(sys.argv[5]) / L; P.mkdir(parents=True); late = json.load(open(ind / 'late.json')); out, segs, pos = [], [], 0; U = late['plan_units']
    for k, u in enumerate(U):
        x = pcm(T / f'{L}.u{k:04d}.s5192.flac'); g = 0 if k == 0 else round((.35 if u['paragraph_id'] != U[k - 1]['paragraph_id'] else .18) * RATE)
        out += [np.zeros(g, 'f4'), x]; segs.append(dict(start_cp=u['start_cp'], end_cp=u['end_cp'], start_s=(pos + g) / RATE, end_s=(pos + g + len(x)) / RATE)); pos += g + len(x)
    json.dump(dict(id=L, access='premium-only', ai_generated=True, course='tongbang', title='시험', narration_text=TEXT, segments=segs, total_samples=pos, sample_rate=RATE), open(P / 'metadata.json', 'w'))
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'f32le', '-ar', str(RATE), '-ac', '1', '-i', 'pipe:0', '-c:a', 'pcm_s16le', str(P / 'audio.wav')], input=np.concatenate(out).astype('<f4').tobytes(), check=True)
    for k in range(len(U)): (T / f'{L}.u{k:04d}.s5192.flac').unlink()
    print('smoke base', round(pos / RATE, 1), 's')
