"""Validate final public media without copying any private Worker or configuration."""
import hashlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import urllib.request
import zipfile
from site_bora_patch import build_day_index, read_sentences
from publish_batches import GitHub

ROOT = Path(__file__).resolve().parent
REPO = 'quddnr0107-lgtm/korean-voice'
TAG = 'chagok-bora-365-48k-v1-20261129'
SOURCE = 'b9a687f677a4acfd0c680a39ca60a95ca1155029'
RUN = 46238920005
LANGS = ('en','ja','ko')

def api(path):
    # Reuse the checkpoint client's bounded retries and auth-safe redirects.
    return GitHub(REPO).request('GET', f'/repos/{REPO}/{path}')

def run_jobs():
    # Large 100-job responses repeatedly returned HTTP 502. Read every smaller page.
    rows, total = [], None
    for page in range(1,100):
        batch = api(f'actions/runs/{RUN}/jobs?filter=latest&per_page=30&page={page}')
        assert isinstance(batch,dict) and isinstance(batch.get('jobs'),list)
        count = batch.get('total_count')
        assert type(count) is int and count >= 0
        if total is None: total = count
        assert count == total, 'job count changed during pagination'
        rows.extend(batch['jobs'])
        assert len(rows) <= total, 'too many jobs'
        if len(rows) == total:
            assert len({row['id'] for row in rows}) == len(rows), 'duplicate job page'
            return {'jobs':rows,'total_count':total}
        assert batch['jobs'], 'incomplete job pagination'
    raise RuntimeError('job pagination limit')

def pages(path):
    out = []
    for page in range(1,100):
        rows = api(f'{path}?per_page=100&page={page}')
        assert isinstance(rows,list)
        out.extend(rows)
        if len(rows)<100: return out
    raise RuntimeError('pagination limit')

def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    from playwright.sync_api import sync_playwright
    run = api(f'actions/runs/{RUN}')
    assert run['head_sha']==SOURCE and run['status']=='completed' and run['conclusion']=='success'
    jobs = run_jobs()
    assert jobs['total_count']==len(jobs['jobs'])==82
    assert all(j['conclusion']=='success' for j in jobs['jobs'])
    assert len([j for j in jobs['jobs'] if j['name'].startswith('Bake shard ')])==80
    stage = pages('releases/462153147/assets')
    origin = [a for a in stage if a['name']=='production-origin.json']
    assert len(origin)==1 and len([a for a in stage if a['name'].endswith('.tar')])==320
    with tempfile.TemporaryDirectory() as temp:
        d=Path(temp)
        origin_path=d/'production-origin.json'
        origin_path.write_bytes(GitHub(REPO).download(origin[0]))
        assert sha(origin_path)==origin[0]['digest'].removeprefix('sha256:')
        assert json.loads(origin_path.read_bytes())['source_commit']==SOURCE
        rel=api('releases/tags/'+TAG)
        assert not rel['draft']
        assets=pages(f'releases/{rel["id"]}/assets')
        summary_name='chagok-bora-release-summary.json'
        names={summary_name}|{f'chagok-bora-{l}-{suffix}' for l in LANGS for suffix in ('365days-48k.zip','cues.json')}
        assert len(assets)==7 and {a['name'] for a in assets}==names
        for a in assets:
            p=d/a['name']
            with urllib.request.urlopen(a['browser_download_url'],timeout=180) as r,p.open('wb') as f:
                while chunk:=r.read(1024*1024): f.write(chunk)
            assert p.stat().st_size==a['size'] and sha(p)==a['digest'].removeprefix('sha256:'),a['name']
        summary=json.loads((d/summary_name).read_bytes())
        assert summary['source_commit']==SOURCE
        index=build_day_index(summary,d,json.loads(read_sentences(ROOT/'sentences.json.gz')))
        checks=[]
        for lang in LANGS:
            cue=json.loads((d/f'chagok-bora-{lang}-cues.json').read_bytes())
            tracks=cue['tracks']
            zpath=d/f'chagok-bora-{lang}-365days-48k.zip'
            pick={1,365,max(tracks,key=lambda t:t['samples'])['day']}
            with zipfile.ZipFile(zpath) as z:
                assert len([n for n in z.namelist() if n.endswith('.mp3')])==365
                for t in tracks:
                    data=z.read(t['file'])
                    assert len(data)==t['bytes'] and hashlib.sha256(data).hexdigest()==t['sha256']
                    if t['day'] in pick:
                        (d/t['file']).write_bytes(data)
                        start=t['zip']['data_offset']
                        stop=start+t['bytes']-1
                        req=urllib.request.Request(cue['bundle']['download_url'],headers={'Range':f'bytes={start}-{stop}','Accept-Encoding':'identity'})
                        with urllib.request.urlopen(req,timeout=90) as r:
                            assert r.status==206 and r.headers['Content-Range']==f'bytes {start}-{stop}/{zpath.stat().st_size}'
                            assert r.headers.get('Content-Encoding','identity')=='identity'
                            assert hashlib.sha256(r.read(t['bytes']+1)).hexdigest()==t['sha256']
                        checks.append({'file':t['file'],'samples':t['samples'],'sha256':t['sha256'],'range_verified':True})
        (d/'index.html').write_text('<button id="start">Play</button><script>window.test=async(file)=>{const c=new AudioContext({sampleRate:24000});await c.resume();const b=await c.decodeAudioData(await (await fetch(file)).arrayBuffer());const s=c.createBufferSource();s.buffer=b;s.connect(c.destination);s.start();await new Promise(r=>setTimeout(r,250));let state=c.state;s.stop();await c.close();return {samples:b.length,channels:b.numberOfChannels,rate:b.sampleRate,state}};document.querySelector("button").onclick=()=>window.result=window.test(window.file)</script>')
        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self,*a,**k): super().__init__(*a,directory=str(d),**k)
        srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        with sync_playwright() as pw:
            browser=pw.chromium.launch()
            page=browser.new_page()
            for t in checks:
                page.goto(f'http://127.0.0.1:{srv.server_port}/')
                page.evaluate('(f)=>window.file=f',t['file'])
                page.click('#start')
                result=page.evaluate('()=>window.result')
                assert result=={'samples':t['samples'],'channels':1,'rate':24000,'state':'running'},(t['file'],result)
                t['chromium']=result
            browser.close()
        srv.shutdown()
        (ROOT/'site-production-index.json').write_text(json.dumps(index,separators=(',',':')),encoding='utf-8')
        proof={'schema':'chagok-bora-site-verification/v1','source_commit':SOURCE,'production_run':RUN,'jobs':len(jobs['jobs']),'staging_tar_count':320,'release_id':rel['id'],'assets':[{k:a[k] for k in ('name','size','digest','browser_download_url')} for a in assets],'summary':summary,'daily_mp3_hashes_verified':1095,'chromium_samples':checks,'index_sha256':sha(ROOT/'site-production-index.json'),'ios_verified':False,'human_listening_performed':False}
        (ROOT/'site-release-verification.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Verified production, seven asset hashes, all 1095 MP3 hashes, original cue coverage, remote ranges and Chromium samples.')
if __name__=='__main__': main()
