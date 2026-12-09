import hashlib, json, os, re, subprocess, sys
from pathlib import Path

HOME=Path(__file__).parent
manifest=json.loads((HOME/'manifest.json').read_text())['lessons']
order=['RL-020','DR-045','DR-047','DR-076']
incoming=Path(sys.argv[1])
run_id=int(os.environ['GITHUB_RUN_ID'])
out=Path(sys.argv[2])
out.mkdir(parents=True,exist_ok=False)

def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def ff(*args):
    return subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror',*args],check=True,stdout=subprocess.PIPE).stdout

def decode(path):
    return ff('-i',str(path),'-map','0:a:0','-ar','24000','-ac','1','-f','s16le','-')

for lesson in order:
    meta=manifest[lesson]
    n=meta['n']
    target=out/(lesson+'.mp3')
    receipts=[]
    with (out/(lesson+'.pcm')).open('wb') as pcm:
        for start in range(0,n,7):
            folder=incoming/f'{lesson}-pr1220-audio-{run_id}-start-{start}'
            end=min(n,start+7)
            mp3=folder/f'{lesson}-{start+1:03}-{end:03}.mp3'
            r=json.loads((folder/'receipt.json').read_text())
            assert r['lesson']==lesson and r['plan_sha256']==meta['plan_sha256'] and r['run_id']==run_id
            assert r['first_sentence']==start+1 and r['last_sentence']==end and r['sentence_count']==end-start
            assert r['gap_samples']==36000 and r['sha256']==sha(mp3)
            decoded=decode(mp3)
            assert len(decoded)==2*r['sample_count'] and r['sample_count']>0
            if start: pcm.write(bytes(72000))
            pcm.write(decoded)
            receipts.append(r['sample_count'])
    raw=out/(lesson+'.pcm')
    samples=sum(receipts)+36000*(len(receipts)-1)
    assert raw.stat().st_size==samples*2
    ff('-f','s16le','-ar','24000','-ac','1','-i',str(raw),'-map_metadata','-1','-c:a','libmp3lame','-b:a','48k','-write_xing','1',str(target))
    assert len(decode(target))==samples*2 and 0<target.stat().st_size<150_000_000
    raw.unlink()
    result={'lesson':lesson,'sentence_count':n,'source_sha256':meta['source_sha256'],'plan_sha256':meta['plan_sha256'],'run_id':run_id,'sample_count':samples,'sha256':sha(target),'bytes':target.stat().st_size,'voice':'Park Sojeong','sample_rate':24000,'channels':1,'bitrate_kbps':48}
    (out/(lesson+'.json')).write_text(json.dumps(result,sort_keys=True)+'\n')
    print(lesson,n,samples)
