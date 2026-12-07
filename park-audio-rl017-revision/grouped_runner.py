"""Bounded KoreaVoice pilot. Public egress is one verified MP3 and a receipt."""
import argparse, hashlib, json, os, socket, subprocess, tempfile, time
from pathlib import Path
import namespace_guard as ns
import audio_only

LESSON='RL-017'
SCRIPT='839030e9f1f51b1ac6d5d35c5b6480d0f42c1193bdc806c857378d340deaf7e2'
PLAN='b7b3ebf8763b660f7b727bf063212457e7c73fa1ad6d704c82757158a1dad497'
STARTS=(0, 5, 11, 15, 20, 25, 29, 35, 41, 47, 52, 57, 61, 67, 71, 77, 82, 86, 90, 95, 100, 105, 109, 113, 118, 124, 128, 133, 138, 142, 148, 153, 157, 162)

def require(ok):
    if not ok: raise ValueError('invalid pilot scope')

def main():
    args=argparse.ArgumentParser()
    args.add_argument('--host-netns', required=True)
    args.add_argument('--uid',type=int,required=True)
    args.add_argument('--start',type=int,action='append',required=True)
    for name in ('source','model','out'):
        args.add_argument('--'+name,type=Path,required=True)
    a=args.parse_args()
    require(1<=len(a.start)<=3 and a.start==sorted(set(a.start)))
    require(all(start in STARTS for start in a.start))
    require(not a.out.exists())
    os.umask(0o077)
    ns.validate_snapshot(os.getuid(),a.uid,socket.if_nameindex(),Path('/proc/net/route').read_text(),
                         os.readlink('/proc/self/ns/net'),a.host_netns,Path('/proc/net/ipv6_route').read_text())
    require(not any(os.environ.get(k) for k in ['GH_TOKEN','GITHUB_TOKEN','ADMIN_LAW_PREMIUM_SOURCE_KEY_B64','ADMIN_LAW_PREMIUM_MEDIA_KEY_B64']))
    import synthesize_park_sojeong as synth
    from sentence_ranges import exact_ranges
    synth.source_ranges=exact_ranges
    source=a.source.read_bytes()
    require(hashlib.sha256(source).hexdigest()==SCRIPT)
    plan=synth.make_plan(source,LESSON)
    require(plan['plan_sha256']==PLAN and len(plan['chunks'])==167 and not plan['unreviewed_flag_ids'])
    profile=synth.load_profile()
    synth.validate_plan(plan,source,profile)
    synth.require_renderable(plan)
    synth.verify_model(a.model,profile)
    before=time.monotonic()
    model=synth.load_model(a.model,profile)
    print(f"PARK_BENCH model_ready_ms={round((time.monotonic()-before)*1000)}",flush=True)
    for start in a.start:
        before=time.monotonic()
        count=(*STARTS,167)[STARTS.index(start)+1]-start
        out=a.out/f'start-{start:03}'
        with tempfile.TemporaryDirectory() as td:
            working=Path(td)/'private-audio'
            working.mkdir()
            rows=[]
            for chunk in plan['chunks'][start:start+count]:
                wave,rate,eos=synth.generate_chunk(model,chunk['spoken_text'],profile)
                rows.append(synth.save_chunk(working,chunk,wave,rate,eos))
            require(len(rows)==count and [r['index'] for r in rows]==list(range(start,start+count)))
            import numpy as np
            import soundfile as sf
            wavefile=Path(td)/'staged.wav'
            with sf.SoundFile(wavefile,mode='w',samplerate=24000,channels=1,subtype='FLOAT') as f:
                written=0
                for idx,row in enumerate(rows):
                    if idx:
                        f.write(np.zeros(36000,dtype='float32'))
                        written+=36000
                    raw, rate=sf.read(working/row['wav_file'],dtype='float32')
                    require(rate==24000 and raw.ndim==1 and len(raw)==row['signal']['samples'])
                    f.write(np.asarray(raw))
                    written+=len(raw)
            out.mkdir(parents=True,exist_ok=False)
            mp3=out/f'RL-017-{start+1:03}-{start+count:03}.mp3'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(wavefile),'-map','0:a:0','-map_metadata','-1',
                            '-c:a','libmp3lame','-b:a','48k','-ar','24000','-ac','1','-write_xing','1',str(mp3)],
                           check=True,capture_output=True,timeout=60)
            require(synth.decode_sample_count(mp3)==written)
            receipt=audio_only.verify(mp3)
            receipt.update({'lesson':LESSON,'sentence_count':count,'first_sentence':start+1,'last_sentence':start+count,'chunk_samples':[r['signal']['samples'] for r in rows],'gap_samples':36000,'run_id':int(os.environ['GITHUB_RUN_ID']),
                            'status':'partial_not_full_lecture','sample_count':written,'plan_sha256':PLAN})
            (out/'receipt.json').write_text(json.dumps(receipt,sort_keys=True)+'\n')
        print(f"PARK_BENCH range={start} elapsed_ms={round((time.monotonic()-before)*1000)}",flush=True)

if __name__=='__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Pilot stopped: source, isolation, synthesis, or export verification failed') from None
