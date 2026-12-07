"""Exact three-subcue synthesis for one pinned administrative compensation sentence."""
import hashlib
CUE=37
SPLIT=99
SPLITS=(99,176)
SOURCE='4c062866f97a61431b751cd97713b4984940664bf5911bc942d406c3a80a8c48'
SPOKEN='20ea338792b810a573a33e948e91ca5cc451e10513825062d68f9dc4a6d4e11a'
PARTS=('de0d846e07b327540877bdc65257cd2ee9854e000f3b5acfe008d8b54876f521','a45730b65cc09c74ebae03dafcbf49ed6c36f0c17c7e0487e4c95e59bb67768c','add994aeec72f2664347499b76632637d4ef15390b79b11330c3897398322f3a')
def sha(t):return hashlib.sha256(t.encode()).hexdigest()
def split(t):
    assert sha(t)==SPOKEN and all(t[i-1].isspace() for i in SPLITS)
    seq=tuple(t[a:b] for a,b in zip((0,*SPLITS),(*SPLITS,len(t))))
    assert ''.join(seq)==t and tuple(sha(x) for x in seq)==PARTS and [len(x) for x in seq]==[99,77,59]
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
    filename='exact-037-joined.wav'
    sf.write(working/filename,whole,24000,subtype='FLOAT')
    restored,rate=sf.read(working/filename,dtype='float32')
    assert rate==24000 and np.array_equal(restored,whole)
    return dict(index=CUE,signal={'samples':len(whole)},wav_file=filename,subcue=dict(index=CUE,split_codepoint=SPLIT,split_codepoints=list(SPLITS),inserted_silence_samples=0,parts=records))
