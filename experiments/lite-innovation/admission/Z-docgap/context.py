"""Candidate-only frozen replay. Only the scoring program reads gold."""
from core import *
import math,keyword,collections,statistics,time
from collections import defaultdict, Counter
DESIGN={'pylint-7080','django-11001','django-12470','pytest-5221','django-13315','pylint-6506','sphinx-8801','django-11630','matplotlib-25442','matplotlib-22711','django-11910','django-16041','scikit-learn-25570'}
def split(iid):
 if iid.rsplit('__',1)[-1] in DESIGN:return 'design'
 return 'audit' if int(digest('candidate-20261214:'+iid),16)%3==0 else 'discovery'
STOP=set(keyword.kwlist)|set('self cls args kwargs true false none data object set dict list raise main python import file line files from into test tests any other code name module model method error iss use does not when how running with class return print show try need key default can the then than you what issue have this one only that some will all input else match for would function called like also version out now which but first current new and type except call to str bool value string int private using your type are date was get has where here use see two test these getattr path isinstance result class new value start end all other __init__ init index __call__ update __new__ length float len run example expected actual same its else before after check following'.split())
RX=re.compile(r'[A-Za-z_]\w*',re.ASCII)
CALL=re.compile(r'(?<!\w)([a-zA-Z_]\w*)\s*\(')
def words(s):
 return {a for w in RX.findall(s.lower().replace('-','_')) if len(a:=w.strip('_'))>=3 and a not in STOP}
SKIP={'django__django-'+str(i) for i in (10914,11283,12700,13321,13551,16139,16400,16527)}
def filehash(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def verify(search=''):
 for f,h in json.loads(Path('digests.json').read_text()).items():
  if '/159-' not in f:assert filehash(f)==h,f
 if search:
  for row in Path(search).read_text().splitlines():
   h,f=row.split();assert filehash(f)==h,f
class Context:
 def __init__(self,d,iid):
  self.d=d;self.iid=iid;self.active=False
  if iid in SKIP:
   self.result=dict(iid=iid,split=split(iid),excluded=True,base=d.check[iid]['keys'])
   return
  p=d.packet(iid);self.p=p;lib=self.lib=p['lib'];keys=self.keys=p['keys'];base=self.base=p['base'];table=self.table=p['table'];self.q=words(p['issue'])
  r=self.result=dict(iid=iid,split=split(iid),excluded=False,base=base,cost=p['estimate'],hash=p['sha'],width=len(base))
  def protect(t):
   return t in p['fallback'] or str(t) in p['facts'] or re.search(r'(?<!\w)'+re.escape(keys[t][1].split('.')[-1])+r'(?!\w)',p['issue'])
  self.count=Counter(k[0] for k in base)
  pos=sorted((n for n,j in enumerate(table) if n>=len(p['fallback']) and not protect(j)),key=lambda n:(self.count[base[n][0]]>=2,d.m.count(compact(render(lib[table[n]],n))),n),reverse=True)
  if not pos:return
  self.seat=seat=pos[0];slot=table[seat];self.old=old=render(lib[slot],seat)
  self.lim=d.m.count(compact(old));self.smax=d.m.count(old['source']);self.lmax=len(old['lines'])
  r.update(seat=seat,oldslot=slot,old=base[seat],oldtokens=self.smax,oldlines=self.lmax,oldcard=self.lim)
  n=len(p['bound']);by=self.by=defaultdict(list)
  for i,k in enumerate(keys[:n]):by[k].append(i)
  assert len(by)==n
  for i,k in enumerate(keys[n:],n):
   if k in by:by[k].append(i)
  self.rank={k:v[0] for k,v in by.items()};self.seen=set(base);self.paths=set(self.count)
  self.content={k:words(k[1])|words('\n'.join(lib[i]['text'].split('\n',1)[1] for i in v)) for k,v in by.items()}
  freq=Counter(t for vs in self.content.values() for t in vs if t in self.q)
  self.weights={t:math.log((n+1)/(1+f)) for t,f in freq.items() if f<=max(4,n//10)}
  self.known={};self.memo={};self.active=True
 def info(self,ws):return round(sum(self.weights.get(w,0) for w in sorted(ws)),9)
 def feasible(self,k):
  if k not in self.known:
   ok=[]
   for j in self.by[k]:
    c=render(self.lib[j],self.seat)
    if not c['lines'] or len(c['lines'])>self.lmax:continue
    ts=(words(c['source'])|words(c['qname']))&self.weights.keys()
    ok.append((-len(ts),-len(c['lines']),j,c,ts))
   self.known[k]=None
   for _,_,j,c,ts in sorted(ok):
    if self.d.m.count(compact(c))>self.lim or self.d.m.count(c['source'])>self.smax:continue
    self.known[k]=(j,c,ts);break
  return self.known[k]
 def encode(self,k):
  if k in self.memo:return self.memo[k]
  j,c,ts=self.known[k];new=self.table.copy();new[self.seat]=j;h,t=self.d.m.meter(self.iid,self.p['issue'],self.lib,new)
  assert k not in self.seen and self.keys[j]==k and len(set(self.keys[j] for j in new))==len(self.base) and t<=self.result['cost']
  z={'key':k,'index':j,'tokens':t,'hash':h,'srctokens':self.d.m.count(c['source']),'lines':len(c['lines']),'card':self.d.m.count(compact(c))}
  assert z['srctokens']<=self.smax and z['lines']<=self.lmax and z['card']<=self.lim
  self.memo[k]=z;return z
 def arms(self,options,scorers):
  ks=list(options);out={}
  for name,score in scorers.items():
   key=max(ks,key=lambda k:(score(options[k]),-self.rank[k]))
   out[name]={**self.encode(key),'signals':options[key]}
  return {'choices':len(ks),'pool':sorted(self.rank[k] for k in ks),'arms':out}
def run(label,fn):
 verify('frozen_'+label+'.sha256')
 t=time.time();d=Data();out=Path('results/'+label+'.jsonl');rows=[];assert SKIP<=d.ref.keys()
 for i,iid in enumerate(sorted(d.ref)):
  x=Context(d,iid)
  if x.active:x.result['methods']=fn(x)
  rows.append(x.result)
  if (i+1)%50==0:print('predicted',i+1,round(time.time()-t,1),'s',flush=True)
 out.write_text(''.join(compact(z)+'\n' for z in rows),encoding='utf8')
 h=filehash(out);print('sha256',h);Path('results/'+label+'.sha256').write_text(h+'  '+str(out)+'\n')
 for name in label:
  arms=[r.get('methods',{}).get(name,{}).get('arms',{}) for r in rows];arms=[a for a in arms if a]
  print(name,'triggered',len(arms),'differing decisions',{k:sum(a[k]['key']!=a['full']['key'] for a in arms) for k in arms[0]} if arms else {})
