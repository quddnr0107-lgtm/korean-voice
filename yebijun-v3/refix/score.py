"""재녹음 후보 채점. takes.py score SHARD OF → au/rec/score.N ; 폴더 au/rec/t/*.flac + units"""
import os;os.environ['OMP_NUM_THREADS']='1'
import sys,json,glob,re,subprocess,numpy as np;sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from cmpx import norm,jamo
from tts_normalize import normalize
from rapidfuzz.distance import Levenshtein as L
D=os.environ.get('ASR_DIR','/home/claude/asr').rstrip('/')+'/';SR=16000
def cmpr(ref,hyp):
    h=norm(re.sub(r'<\|.*?\|>','',hyp));a,b=jamo(ref),jamo(h);cer=L.distance(a,b)/max(1,len(a))
    ops=[(o.tag,o.src_start,o.src_end,o.dest_start,o.dest_end) for o in L.opcodes(ref,h)]
    anc=[(-1,-1)]+[(s+x,d+x) for t,s,e,d,f in ops if t=='equal' and e-s>=2 for x in range(e-s)]+[(len(ref),len(h))]
    dl=(0,0);ins=(0,0)
    for (p,q),(r,s) in zip(anc,anc[1:]):
        m,n=r-p-1,s-q-1
        if m-n>dl[0]: dl=(m-n,p+1)
        if n-m>ins[0]: ins=(n-m,p+1)
    return round(cer,3),dl,ins,h
def wav(p): return np.frombuffer(subprocess.run(['ffmpeg','-nostdin','-v','error','-i',p,'-ac','1','-ar',str(SR),'-f','f32le','-'],capture_output=True,check=True).stdout,'<f4')
def sig(x):
    """가장 긴 안쪽 쉼(초), 무성 잡음 최장(초), 목소리 높이 중앙값, 크기"""
    n=len(x)//160;db=20*np.log10(np.sqrt((x[:n*160].reshape(-1,160)**2).mean(1))+1e-6);act=np.flatnonzero(db>-40)
    q=db[act[0]:act[-1]+1]<-40;r=np.flatnonzero(np.diff(np.r_[0,q.astype(int),0])).reshape(-1,2);pause=max([b-a for a,b in r],default=0)/100
    F=np.lib.stride_tricks.sliding_window_view(x,800)[::400];f=F-F.mean(1,keepdims=True);e=10*np.log10((f*f).mean(1)+1e-12);S=np.abs(np.fft.rfft(f,2048,axis=1))**2;c=np.fft.irfft(S,axis=1)
    pk=c[:,40:230];v=pk.max(1)/(c[:,0]+1e-9)>.45;f0=SR/(40+pk.argmax(1));m=(e>-38)&~v;r=np.flatnonzero(np.diff(np.r_[0,m.astype(int),0])).reshape(-1,2);nz=max([b-a for a,b in r],default=0)*.025
    vo=v&(e>-30);return dict(pause=round(pause,2),noise=round(nz,2),f0=round(float(np.median(f0[vo])),1) if vo.any() else 0,rms=round(float(10*np.log10((10**(e[e>-40]/10)).mean())),1),dur=round(len(x)/SR,2))
def recs():
    import sherpa_onnx as so
    z=D+'sherpa-onnx-zipformer-korean-2024-06-24/';s=D+'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/'
    A=so.OfflineRecognizer.from_transducer(encoder=z+'encoder-epoch-99-avg-1.int8.onnx',decoder=z+'decoder-epoch-99-avg-1.onnx',joiner=z+'joiner-epoch-99-avg-1.int8.onnx',tokens=z+'tokens.txt',num_threads=1)
    B=so.OfflineRecognizer.from_sense_voice(model=s+'model.int8.onnx',tokens=s+'tokens.txt',language='ko',use_itn=False,num_threads=1)
    def tr(R,x):
        # 28초 넘으면 조용한 곳에서 자른다
        out=[];p=0
        while p<len(x):
            e=min(len(x),p+26*SR)
            if e<len(x):
                w=x[e-8*SR:e];n=len(w)//1600;k=int(np.argmin((w[:n*1600].reshape(-1,1600)**2).mean(1)));e=e-8*SR+k*1600+800
            if e-p>1600: st=R.create_stream();st.accept_waveform(SR,x[p:e]);R.decode_stream(st);out.append(st.result.text)
            p=e
        return ' '.join(out)
    return lambda x:tr(A,x),lambda x:tr(B,x)
ref=lambda spoken:''.join(norm(normalize(spoken)[0]))
def refs(wav16,meta_segs,k):
    """앞뒤 두 단위의 목소리 높이와 크기"""
    f,r=[],[]
    for j in (k-2,k-1,k+1,k+2):
        if 0<=j<len(meta_segs):
            g=meta_segs[j];x=wav16[int(g['start_s']*SR):int(g['end_s']*SR)]
            if len(x)>SR*1.5:
                q=sig(x)
                if q['f0']: f.append(q['f0']);r.append(q['rms'])
    return (float(np.median(f)),float(np.median(r))) if f else (0,0)
def score(files,spoken,rec,f0ref=0,rmsref=0):
    A,B=rec;r=ref(spoken);out=[]
    for p in files:
        x=wav(p);out.append(dict(file=os.path.basename(p),path=p,n=len(r),zf=cmpr(r,A(x)),sv=cmpr(r,B(x)),f0ref=f0ref,rmsref=rmsref,**sig(x)))
    return out
