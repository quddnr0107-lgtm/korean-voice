"""Bounded KoreaVoice pilot. Public egress is one verified MP3 and a receipt."""
import argparse, hashlib, json, os, socket, subprocess, tempfile
from pathlib import Path
import namespace_guard as ns
import audio_only

LESSON='RL-031'
SCRIPT='f6984d8c4eaf4148eb51136d2b652b4c8b330fe7c973d89805c9a0b714c4b394'
PLAN='8a100bdd99ab825216cda4c8bf471ed3813522ae37c3a47257b273279e9b30dd'
STARTS=(0, 5, 10, 14, 19, 23, 27, 31, 36, 41, 46, 51, 55, 60, 65, 69, 73, 78, 83, 89, 94, 99, 104, 108, 112, 116, 120, 124, 128, 132, 137, 141, 145, 149)

def require(ok):
    if not ok: raise ValueError('invalid pilot scope')

def main():
    args=argparse.ArgumentParser()
    args.add_argument('--host-netns', required=True)
    args.add_argument('--uid',type=int,required=True)
    args.add_argument('--start',type=int,required=True)
    for name in ('source','model','out'):
        args.add_argument('--'+name,type=Path,required=True)
    a=args.parse_args()
    require(a.start in STARTS)
    count=(*STARTS,154)[STARTS.index(a.start)+1]-a.start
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
    require(plan['plan_sha256']==PLAN and len(plan['chunks'])==154 and not plan['unreviewed_flag_ids'])
    with tempfile.TemporaryDirectory() as td:
        working=Path(td)/'private-audio'
        working.mkdir()
        profile=synth.load_profile()
        synth.validate_plan(plan,source,profile)
        synth.require_renderable(plan)
        synth.verify_model(a.model,profile)
        model=synth.load_model(a.model,profile)
        rows=[]
        for chunk in plan['chunks'][a.start:a.start+count]:
            wave,rate,eos=synth.generate_chunk(model,chunk['spoken_text'],profile)
            rows.append(synth.save_chunk(working,chunk,wave,rate,eos))
        del model
        require(len(rows)==count and [r['index'] for r in rows]==list(range(a.start,a.start+count)))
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
        a.out.mkdir(parents=True,exist_ok=False)
        mp3=a.out/f'RL-031-{a.start+1:03}-{a.start+count:03}.mp3'
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(wavefile),'-map','0:a:0','-map_metadata','-1',
                        '-c:a','libmp3lame','-b:a','48k','-ar','24000','-ac','1','-write_xing','1',str(mp3)],
                       check=True,capture_output=True,timeout=60)
        require(synth.decode_sample_count(mp3)==written)
        receipt=audio_only.verify(mp3)
        receipt.update({'lesson':LESSON,'sentence_count':count,'first_sentence':a.start+1,'last_sentence':a.start+count,'chunk_samples':[r['signal']['samples'] for r in rows],'gap_samples':36000,'run_id':int(os.environ['GITHUB_RUN_ID']),
                        'status':'partial_not_full_lecture','sample_count':written,'plan_sha256':PLAN})
        (a.out/'receipt.json').write_text(json.dumps(receipt,sort_keys=True)+'\n')

if __name__=='__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Pilot stopped: source, isolation, synthesis, or export verification failed') from None
