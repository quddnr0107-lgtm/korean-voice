"""Bounded KoreaVoice pilot. Public egress is one verified MP3 and a receipt."""
import argparse, hashlib, json, os, socket, subprocess, tempfile
from pathlib import Path
import namespace_guard as ns
import audio_only

LESSON='RL-010'
SCRIPT='a2bb6aa1d271ad71e69d083d74552f682628de3abcaa18b20c31993c2e4fcaac'
PLAN='2fbefcc4f0cd6465de424c6c5d6b9d453460a6479c2c6c737d6f3fb6af3d4bc2'
STARTS=(0, 7, 13, 20, 27, 34, 41, 48, 55, 62, 69, 76, 83, 90, 97, 104, 111, 118, 125, 132, 139, 145, 152, 159, 166, 173, 180, 187, 193, 199, 206, 213, 220, 226, 233, 240, 247, 254, 261, 268, 275, 282, 289, 296, 303, 310, 317, 324, 331, 338, 345, 352, 359, 366, 373, 380, 387, 394, 401, 408, 415, 422, 429, 436, 443, 450, 457, 464)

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
    count=(*STARTS,471)[STARTS.index(a.start)+1]-a.start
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
    require(plan['plan_sha256']==PLAN and len(plan['chunks'])==471 and not plan['unreviewed_flag_ids'])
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
        mp3=a.out/f'RL-010-{a.start+1:03}-{a.start+count:03}.mp3'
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
