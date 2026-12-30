import re,json,sys,glob
D='영일이삼사오육칠팔구'
def sino(m):
    n=int(m.group().replace(',','')); 
    if n==0: return '영'
    out='';big=['','만','억','조'];i=0
    while n:
        q=n%10000;s=''
        for u,k in ((1000,'천'),(100,'백'),(10,'십'),(1,'')):
            d=q//u;q%=u
            if d: s+=('' if d==1 and u>1 else D[d])+k
        if s: out=(('' if s=='일' and i==1 else s)+big[i])+out
        n//=10000;i+=1
    return out
def norm(s):
    s=re.sub(r'<\|.*?\|>','',s); s=re.sub(r'\d[\d,]*',sino,s); s=re.sub(r'제(?=[일이삼사오육칠팔구십백])','제',s)
    s=s.replace('%','퍼센트')
    return re.sub('[^가-힣]','',s)
def jamo(s):
    o=[]
    for c in s:
        k=ord(c)-0xAC00;o+=[('i',k//588),('v',k%588//28)]+([('f',k%28)] if k%28 else [])
    return o
from rapidfuzz.distance import Levenshtein as L
def ed(a,b): return L.distance(a,b)
def cer(ref,hyp):
    a,b=jamo(norm(ref)),jamo(norm(hyp)); return ed(a,b)/max(1,len(a)), len(norm(hyp))-len(norm(ref))
def load(pat):
    r={}
    for f in glob.glob(pat):
        for l in open(f): k,v=json.loads(l); r[k]=v
    return r
