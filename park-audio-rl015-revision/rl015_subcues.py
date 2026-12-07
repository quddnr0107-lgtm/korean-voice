"""Exact three-subcue synthesis for one pinned administrative compensation sentence."""
import hashlib
CUE=31
SPLIT=75
SPLITS=(75,140)
SOURCE='7a5498f449ada48f0a23a86b07fb0e96fda0d027626d6cdf097094d68e9801c9'
SPOKEN='7a5498f449ada48f0a23a86b07fb0e96fda0d027626d6cdf097094d68e9801c9'
PARTS=('3bd0c458ba4e43fd75cc82f3842b18c3c3ca812fe4d39675d1f73606e83671a8','f548fc9d5de9e1aadd14e2e69af64386ef625d03d1b227b8d97ae51c2b933a5e','b8bdbd7ad9e125606a2b17ed37257803bcc86b7dafd41cf581529ea0060b543f')
def sha(t):return hashlib.sha256(t.encode()).hexdigest()
def split(t):
    assert sha(t)==SPOKEN and all(t[i-1].isspace() for i in SPLITS)
    seq=tuple(t[a:b] for a,b in zip((0,*SPLITS),(*SPLITS,len(t))))
    assert ''.join(seq)==t and tuple(sha(x) for x in seq)==PARTS and [len(x) for x in seq]==[75,65,88]
    return seq
def build(synth,model,profile,chunk,working):
    import numpy as np
    import soundfile as sf
    assert chunk['index']==CUE and chunk['source_sha256']==SOURCE and chunk['spoken_sha256']==SPOKEN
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
