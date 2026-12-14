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
def texts(cards):
 return '\n'.join(t for card in cards for _,t in lines(card))
def read_input():
 d=Data();bg=defaultdict(dict)
 for iid in sorted(d.ref):
  if split(iid)=='discovery':
   p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
   bg[iid.split('__')[0]][iid]=words(json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'])
 return d,bg
def cand(d,bg,iid):
 p=d.packet(iid);lib=p['lib'];keys=p['keys'];base=p['base'];table=p['table']
 q=words(p['issue']);r={'iid':iid,'split':split(iid),'base':base,'cost':p['estimate'],'hash':p['sha'],'width':len(base)}
 assert len(table)==len(set(base))
 def protect(t):
  return (t in p['fallback'] or str(t) in p['facts'] or re.search(r'(?<!\w)'+re.escape(keys[t][1].split('.')[-1])+r'(?!\w)',p['issue']))
 pos=sorted((n for n,j in enumerate(table) if n>=len(p['fallback']) and not protect(j)),key=lambda n:(d.m.count(compact(render(lib[table[n]],n))),n), reverse=True)
 if not pos:
  r.update(reason='no removable slot',A={},B={});return r
 seat=pos[0];slot=table[seat];old=render(lib[slot],seat)
 lim=d.m.count(compact(old));smax=d.m.count(old['source']);lmax=len(old['lines'])
 r.update(seat=seat,oldslot=slot,old=base[seat],oldtokens=smax,oldlines=lmax)
 nBound=len(p['bound']);by=defaultdict(list)
 for i,k in enumerate(keys[:nBound]):by[k].append(i)
 assert len(by)==nBound
 for i,k in enumerate(keys[nBound:],nBound):
  if k in by:by[k].append(i)
 rank={k:v[0] for k,v in by.items()}
 seen=set(base);paths={k[0] for k in base}
 src={k:texts(lib[i] for i in v) for k,v in by.items()}
 content={k:(words(v)|words(k[1])) for k,v in src.items()}
 freq=Counter(t for vs in content.values() for t in vs if t in q)
 def qids(k):return {w for w in content[k]&q if freq[w]<=max(4,nBound//10)}
 def info(w):return math.log((nBound+1)/(1+freq[w]))
 known={}
 def feasible(k):
  if k not in known:
   known[k]=None
   for j in by[k]:
    c=render(lib[j],seat)
    if not c['lines'] or len(c['lines'])>lmax:continue
    if d.m.count(compact(c))>lim or d.m.count(c['source'])>smax:continue
    # Exact whole-prompt check on the selected representative of each arm follows below.
    known[k]=j;break
  return known[k] is not None
 memo={}
 def encode(k):
  if k in memo:return memo[k]
  idx=known[k];new=table.copy();new[seat]=idx;h,t=d.m.meter(iid,p['issue'],lib,new)
  assert len(set(keys[j] for j in new))==len(base) and t<=r['cost'],(iid,t,r['cost'])
  card=render(lib[idx],seat);z={'key':k,'index':idx,'tokens':t,'hash':h,'srctokens':d.m.count(card['source']),'lines':len(card['lines'])}
  assert z['srctokens']<=smax and z['lines']<=lmax
  memo[k]=z;return z
 # A. Unambiguous within the frozen 194 catalogue. This is not a full-program resolver.
 names=defaultdict(list)
 for k in by:names[k[1].split('.')[-1]].append(k)
 def adjacent(k):
  res=set()
  for line in src[k].splitlines():
   line=line.split('#')[0]
   if line.lstrip().startswith(('def ','class ','"""',"'''",'async def ')):continue
   for hit in CALL.finditer(line):
    nm=hit.group(1);matches=names.get(nm,[])
    if not matches or nm in STOP or nm.startswith('__'):continue
    prefix=line[:hit.start()].rstrip()
    selfcall=prefix.endswith(('self.','cls.'))
    if selfcall:
     par=k[1].rpartition('.')[0]
     use=[x for x in matches if x[0]==k[0] and x[1].rpartition('.')[0]==par]
    else:
     use=[x for x in matches if x[0]==k[0] and '.' not in x[1]] or matches
    if len(use)==1 and use[0]!=k:res.add(use[0])
  return sorted(res)
 seeds={k:qids(k) for k in base if k in by and qids(k)}
 hops=defaultdict(list); direct=Counter()
 for seed in seeds:
  for mid in adjacent(seed):
   direct[mid]+=1;hops[mid].append((seed,))
   for end in adjacent(mid):
    if end!=seed:hops[end].append((seed,mid))
 meets=defaultdict(list);dist={}
 filepool=defaultdict(list)
 for k,ps in hops.items():
  if k[0] in paths:continue
  dist[k]=min(map(len,ps));filepool[k[0]].append(k)
  for a,b in itertools.combinations(ps,2):
   shared=seeds[a[0]] & seeds[b[0]]
   if shared and not (set(a)&set(b)):meets[k].append([a,b,sorted(shared)])
 raw=sum(len(v)>=2 and any(meets[k] for k in v) for v in filepool.values())
 aout={'seed_n':len(seeds),'reachable':len(dist),'meeting_n':sum(bool(v) for v in meets.values()),'raw_file_n':raw}
 r['A']=aout
 viable=[]
 def scoremeet(k):
  return len({root[0] for a,b,_ in meets[k] for root in (a,b)})
 for f,ks in filepool.items():
  if len(ks)<2 or not any(meets[k] for k in ks):continue
  ks=[k for k in ks if feasible(k)]
  if len(ks)>=2 and any(meets[k] for k in ks):viable.append(ks)
 if viable:
  choices=min(viable,key=lambda ks:(-max(scoremeet(x) for x in ks),min(rank[x] for x in ks)))
  def shortest(k):return dist[k],rank[k]
  ab=min(choices,key=shortest);dc=min(choices,key=lambda k:(-direct[k],shortest(k)))
  full=min(choices,key=lambda k:(-scoremeet(k),shortest(k)))
  aout.update(n=len(choices),choices=[(k,scoremeet(k),dist[k],direct[k],rank[k]) for k in choices],witness=meets[full][0],full=encode(full),abl=encode(ab),support=encode(dc))
 # B. Compute the number of unlabeled sibling queries mentioning each matched term.
 seenq=[s for oid,s in bg[iid.split('__')[0]].items() if oid!=iid]
 pop=Counter(t for s in seenq for t in s&q)
 braw={k:x for k in by if k[0] in paths and k not in seen and (x:=sorted(qids(k)))}
 bout={'raw_n':len(braw),'background_n':len(seenq)};r['B']=bout
 if len(braw)>=2 and len(seenq)>=2:
  options={}
  for k,ts in braw.items():
   if not feasible(k):continue
   j=known[k]; c=render(lib[j],seat)
   # The displayed candidate or its name has to provide the evidence.
   ts=sorted(set(ts)&(words(c['source'])|words(c['qname'])))
   if not ts:continue
   raw=sum(info(t) for t in ts)
   full=sum(info(t)/(1+pop[t]) for t in ts)
   options[k]=(full,raw,len(ts),rank[k],[(t,pop[t]) for t in ts])
  bout.update(n=len(options))
  if len(options)>=2:
   def winner(ix):
    return min(options,key=lambda k:(-options[k][ix],rank[k]))
   choices={'full':winner(0),'abl':winner(1),'count':winner(2),'order':min(options,key=lambda k:rank[k])}
   for name,k in choices.items():
    bout[name]={**encode(k),'scores':options[k][:4]}
 return r
def main():
 t=time.time();D,bg=read_input(); records=[]
 assert 'protocol.txt' in Path('precommitted.sha256').read_text()
 for i,iid in enumerate(sorted(D.ref)):
  records.append(cand(D,bg,iid))
  if i%25==0:print('done',i+1,round(time.time()-t,1),flush=True)
 out=Path('results/predictions.jsonl')
 out.write_text(''.join(compact(z)+'\n' for z in records),encoding='utf8')
 print('prediction_sha',hashlib.sha256(out.read_bytes()).hexdigest())
 for family in ['A','B']:
  rows=[r[family] for r in records]
  print(family,'eligible',sum('full' in arm for arm in rows),'choices differ',sum('full' in arm and arm['full']['key']!=arm['abl']['key'] for arm in rows))
 print('time',time.time()-t)
if __name__=='__main__':main()

