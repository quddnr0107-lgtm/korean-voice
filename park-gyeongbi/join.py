"""Join one batch's verified 7-sentence parts into complete lesson MP3s with per-sentence timing.
The timing JSON carries sentence text, so it goes only to the private R2 bucket, never to a public place."""
import hashlib, json, os, subprocess, sys
from pathlib import Path
from sentence_ranges import exact_ranges

HOME=Path(__file__).parent
manifest=json.loads((HOME/'manifest.json').read_text())['lessons']
incoming, out, order, sources = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].split(','), Path(sys.argv[4])
run_id=int(os.environ.get('SRC_RUN_ID') or os.environ['GITHUB_RUN_ID'])
out.mkdir(parents=True,exist_ok=False)
GAP=36000

def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def ff(*args):
    return subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror',*args],check=True,stdout=subprocess.PIPE).stdout

def part(lesson,start):
    # A lesson may be joined from its batch run plus a later patch run that rendered only the missing pieces.
    found=[f for f in incoming.glob(f'{lesson}-park-gyeongbi-*-start-{start}') if (f/'receipt.json').exists()]
    found.sort(key=lambda f:int(f.name.split('-park-gyeongbi-')[1].split('-start-')[0]))
    return found[-1] if found else None

def decode(path):
    return ff('-i',str(path),'-map','0:a:0','-ar','24000','-ac','1','-f','s16le','-')

done=[]
for lesson in order:
    meta=manifest[lesson]
    if not all(part(lesson,s) for s in range(0,meta['n'],7)):
        print('INCOMPLETE',lesson); continue
    n=meta['n']
    source=(sources/(lesson+'.txt')).read_bytes()
    assert hashlib.sha256(source).hexdigest()==meta['source_sha256']
    source=source.decode('utf-8')
    ranges=exact_ranges(source,220)
    assert len(ranges)==n
    target=out/(lesson+'.mp3')
    parts, per_sentence, part_runs = [], [], set()
    with (out/(lesson+'.pcm')).open('wb') as pcm:
        for start in range(0,n,7):
            folder=part(lesson,start)
            folder_run=int(folder.name.split('-park-gyeongbi-')[1].split('-start-')[0])
            part_runs.add(folder_run)
            end=min(n,start+7)
            mp3=folder/f'{lesson}-{start+1:03}-{end:03}.mp3'
            r=json.loads((folder/'receipt.json').read_text())
            assert r['lesson']==lesson and r['plan_sha256']==meta['plan_sha256'] and r['run_id']==folder_run
            assert r['first_sentence']==start+1 and r['last_sentence']==end and r['sentence_count']==end-start
            assert r['gap_samples']==GAP and r['sha256']==sha(mp3) and len(r['chunk_samples'])==end-start
            decoded=decode(mp3)
            assert len(decoded)==2*r['sample_count'] and r['sample_count']==sum(r['chunk_samples'])+GAP*(end-start-1)
            if start: pcm.write(bytes(2*GAP))
            pcm.write(decoded)
            parts.append(r['sample_count'])
            per_sentence.extend(r['chunk_samples'])
    raw=out/(lesson+'.pcm')
    samples=sum(parts)+GAP*(len(parts)-1)
    assert raw.stat().st_size==samples*2 and len(per_sentence)==n
    ff('-f','s16le','-ar','24000','-ac','1','-i',str(raw),'-map_metadata','-1','-c:a','libmp3lame','-b:a','48k','-write_xing','1',str(target))
    assert len(decode(target))==samples*2 and 0<target.stat().st_size<150_000_000
    raw.unlink()
    timing, cursor = [], 0
    for i,((a,b),count) in enumerate(zip(ranges,per_sentence)):
        timing.append({'index':i+1,'start_sample':cursor,'end_sample':cursor+count,'text':source[a:b].strip()})
        cursor+=count+GAP
    assert timing[-1]['end_sample']==samples
    result={'lesson':lesson,'sentence_count':n,'source_sha256':meta['source_sha256'],'plan_sha256':meta['plan_sha256'],
            'run_id':run_id,'part_runs':sorted(part_runs),'sample_count':samples,'sha256':sha(target),'bytes':target.stat().st_size,'voice':'Park Sojeong',
            'sample_rate':24000,'channels':1,'bitrate_kbps':48,'gap_samples':GAP,'sentence_timing':timing}
    (out/(lesson+'.json')).write_text(json.dumps(result,ensure_ascii=False,sort_keys=True)+'\n',encoding='utf-8')
    print(lesson,n,samples)
    done.append(lesson)
(out/'done.txt').write_text(' '.join(done)+'\n')
assert done, 'no complete lesson'
