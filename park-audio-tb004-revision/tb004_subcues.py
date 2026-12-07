"""Exact one-cue synthesis decomposition. Never alters the source or the parent cue map."""
import hashlib
CUE=31
SPLIT=140
SOURCE='51de44285a03178d0eff08820654df2b1261ec22a7bc1d70667ca425a6e106c3'
PARTS=('88b164c6da3a6679ce2274e0e4f12a82142e08d19befba3db3d4865b538db3c9','7db6a7a546e5267053d93413e143b3840dfe65ecb693f3f8b1dfc6f268e798da')
def sha(t):return hashlib.sha256(t.encode()).hexdigest()
def split(text):
    assert sha(text)==SOURCE and text[SPLIT-2:SPLIT]==', '
    a,b=text[:SPLIT],text[SPLIT:]
    assert a+b==text and (sha(a),sha(b))==PARTS and 0<len(a)<=220 and 0<len(b)<=220
    return a,b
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
    return dict(index=CUE,signal={'samples':len(whole)},wav_file=filename,subcue=dict(index=CUE,split_codepoint=SPLIT,inserted_silence_samples=0,parts=records))
