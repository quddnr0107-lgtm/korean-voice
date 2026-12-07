"""Exact one-cue synthesis decomposition. Never alters the source or the parent cue map."""
import hashlib
CUE=446
SPLIT=52
SOURCE='005a015e2ec06b67c14040d4f575e29e50f9ec81d5059f03ac04a178a69b3caf'
SPOKEN='617e53d550a85cf7ca84a024e899794089bc7db3c26a670b1c5275ce768cd4e0'
PARTS=('6a9b3e4c5983919171a135ff8213d1da36ebbef2602765eeefa89181955ff877', '4dec70204714d31a180fcee87bee2900b6e02cb13cec7551ac4c3b3b5787c837')
def sha(t):return hashlib.sha256(t.encode()).hexdigest()
def split(text):
    assert sha(text)==SPOKEN and text[SPLIT-2:SPLIT]==', '
    a,b=text[:SPLIT],text[SPLIT:]
    assert a+b==text and (sha(a),sha(b))==PARTS and 0<len(a)<=70 and 0<len(b)<=70
    return a,b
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
    filename='exact-446-joined.wav'
    sf.write(working/filename,whole,24000,subtype='FLOAT')
    restored,rate=sf.read(working/filename,dtype='float32')
    assert rate==24000 and np.array_equal(restored,whole)
    return dict(index=CUE,signal={'samples':len(whole)},wav_file=filename,subcue=dict(index=CUE,split_codepoint=SPLIT,inserted_silence_samples=0,parts=records))
