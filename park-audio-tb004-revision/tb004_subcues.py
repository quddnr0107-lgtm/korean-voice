"""Exact one-cue synthesis decomposition. Never alters the source or the parent cue map."""
import hashlib
CUE=31
SPLIT=140
SOURCE='51de44285a03178d0eff08820654df2b1261ec22a7bc1d70667ca425a6e106c3'
SPLITS=(68, 140, 209)
PARTS=('6263d7394f7bde7c9e2b217078749bbe9a5a6549fd02dee0558c2e166401b085', '03ce5355f30e66a92f264b07c92923fe78ae66d057a57c7b7548df64577aeb7d', '178b9fa6e471edcc9cb3f90017c50b25eeee6966ffcd4df552769060b5ebe896', '466122a837a6a23c6a31d49607cbbe47f5da5ebba2f6b385c0f29ba7b53a695a')
def sha(t):return hashlib.sha256(t.encode()).hexdigest()
def split(text):
    assert sha(text)==SOURCE and all(text[i-2:i]==', ' for i in SPLITS)
    seq=tuple(text[a:b] for a,b in zip((0,*SPLITS),(*SPLITS,len(text))))
    assert ''.join(seq)==text and tuple(sha(seg) for seg in seq)==PARTS and all(0<len(seg)<=75 for seg in seq)
    return seq
def build(synth,model,profile,chunk,working):
    import numpy as np
    import soundfile as sf
    assert chunk['index']==CUE and chunk['source_sha256']==SOURCE and chunk['spoken_sha256']==SOURCE
    records=[]; buffers=[]
    for part in split(chunk['spoken_text']):
        buf,rate,eos=synth.generate_chunk(model,part,profile)
        signal=synth.validate_pcm(buf,rate,eos)
        assert rate==24000 and signal['samples']==len(buf)==eos['expected_samples']
        buffers.append(np.asarray(buf,dtype='float32'))
        records.append(dict(spoken_sha256=sha(part),samples=len(buf),natural_eos=eos['natural_eos'],eos_id=eos['eos_id'],sequence_tokens=eos['sequence_tokens']))
    whole=np.concatenate(buffers)
    filename='exact-031-joined.wav'
    sf.write(working/filename,whole,24000,subtype='FLOAT')
    restored,rate=sf.read(working/filename,dtype='float32')
    assert rate==24000 and np.array_equal(restored,whole)
    return dict(index=CUE,signal={'samples':len(whole)},wav_file=filename,subcue=dict(index=CUE,split_codepoint=SPLIT,split_codepoints=list(SPLITS),inserted_silence_samples=0,parts=records))
