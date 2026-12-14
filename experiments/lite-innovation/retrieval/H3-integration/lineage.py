"""Git tree-only integration analysis, restricted to exact recorded parent hashes."""
from offline import words,eligible,forbidden,load,sha,frozen
from localmeta import batches,git
from pathlib import Path
from collections import Counter,defaultdict
import subprocess,sys,gzip,re,json,math
def changes(d,pairs):
 if not pairs:return {}
 target={a.encode() for a,b in pairs}
 assert len(target)==len(pairs)
 raw=subprocess.check_output(['git','--no-lazy-fetch','-c','protocol.allow=never','-c','core.hooksPath=/dev/null','diff-tree','--stdin','--raw','--no-abbrev','-r','--no-renames','--no-ext-diff','--no-textconv','-z'],cwd=d,input=''.join(a+' '+b+'\n' for a,b in pairs).encode(),stderr=subprocess.PIPE,timeout=90)
 seq=iter(raw.split(b'\0'));key=None;out=defaultdict(dict)
 for item in seq:
  if not item:continue
  if item in target:key=item.decode('ascii');continue
  assert item[0:1]==b':' and key is not None
  path=next(seq).decode('utf-8','replace')
  if not eligible(path):continue
  before,after,obj1,obj2,status=item.split()
  if after.startswith(b'100') and status in (b'A',b'M',b'T'):out[key][path]=obj2
 return out
def subject(d,ids):
 if not ids:return {}
 a=git(d,'log','--no-walk=unsorted','--no-patch','--format=%H%x09%s',*sorted(set(ids))).decode('utf8','replace')
 b={k:v for k,v in [x.split('\t',1) for x in a.split('\n') if x]};assert set(b)==set(ids)
 return b
def integration(d,root,issue_no):
 log=git(d,'log','--first-parent','--format=%H%x09%at%x09%ct%x09%P','--max-count=66','--no-patch',root).decode('ascii').splitlines()
 seq=[r.split('\t') for r in log];assert seq[0][0]==root and len(seq)==66
 for a,b in zip(seq,seq[1:]):assert a[3].split()[0]==b[0]
 cut=int(seq[0][2]);stats=Counter(slots=64);pre={}
 for j,(h,at,ct,par) in enumerate(seq[1:-1],1):
  if len(par.split())!=2:stats['not_pair']+=1;continue
  if max(int(at),int(ct))>=cut:stats['time']+=1;continue
  pre[h]=(j,*par.split())
 if not pre:return [],dict(stats)
 tips=sorted({v[2] for v in pre.values()});log2=git(d,'log','--no-walk=unsorted','--no-patch','--format=%H%x09%at%x09%ct%x09%P',*tips).decode('ascii').splitlines()
 parents={}
 for row in log2:
  h,at,ct,par=row.split('\t')
  if max(int(at),int(ct))<cut and len(par.split())==1:parents[h]=par
 valid={h:z for h,z in pre.items() if z[2] in parents};stats['ineligible_tip']=len(pre)-len(valid)
 text=subject(d,list(valid)+[t[2] for t in valid.values()]);titles=set();tickets=set();seen=set();good={}
 for h,(j,p,t) in valid.items():
  pair=text[h]+' '+text[t]
  if forbidden.search(pair):stats['blocked']+=1;continue
  sig=' '.join(text[t].lower().split());nums=set(re.findall(r'(?i)(?:#|gh[- :]+|pr[- :]+)([0-9]{2,})',pair))
  if t in seen or sig in titles or nums&tickets or issue_no in nums or re.search(r'(?i)\b(?:back[ -]?port\w*|revert\w*|cherry[ -]?pick\w*|forward[ -]?port\w*)\b',pair):
   stats['repeats']+=1;continue
  titles.add(sig);tickets.update(nums);seen.add(t);good[h]=(j,p,t,words(text[t]))
 if not good:return [],dict(stats)
 now={}
 for x in git(d,'ls-tree','-r','-z',root).split(b'\0'):
  if not x:continue
  info,path=x.split(b'\t',1);path=path.decode('utf-8','replace')
  if eligible(path) and info.startswith(b'100'):now[path]=info.split()[2]
 net=changes(d,[(h,v[1]) for h,v in good.items()]);end=changes(d,[(v[2],parents[v[2]]) for v in good.values()])
 out=[]
 for h,(j,p,t,w) in good.items():
  v={f:o for f,o in net.get(h,{}).items() if f in now}
  if not v:stats['no_path']+=1;continue
  branch=end.get(t,{});same_path=set(branch)&set(v);exact={f for f in same_path if branch[f]==v[f]};survive={f for f,o in v.items() if now[f]==o}
  out.append((j,w,set(v),same_path,exact,survive))
 stats['events']=len(out)
 assert sum(v for k,v in stats.items() if k!='slots')==64
 return out,dict(stats)
def choose(q,O,P,events):
 Q=words(q);n=len(events);df=Counter(t for v in events for t in v[1])
 topic=[sum(math.log((n+1)/(df[k]+.5)) for k in sorted(Q&v[1])) for v in events]
 ix={f:j for j,f in enumerate(P)};touched=defaultdict(list)
 for j,entry in enumerate(events):
  for f in entry[2]-set(O):touched[f].append(j)
 pool=sorted(touched,key=lambda f:(events[touched[f][0]][0],ix.get(f,9999),f));v={k:Counter() for k in ('H3','H4','minus','path','latest','max','recent','freq','rank')}
 for f,L in touched.items():
  v['freq'][f]=len(L);v['recent'][f]=-events[L[0]][0];v['rank'][f]=-ix.get(f,9999)
  v['max'][f]=max(topic[j] for j in L);v['minus'][f]=sum(topic[j] for j in L)
  v['latest'][f]=topic[L[0]]
  for name,ixv in [('path',3),('H3',4),('H4',5)]:
   v[name][f]=sum(topic[j] for j in L if f in events[j][ixv])
 def branch(m,alt):
  k=int(any(y>0 for y in v[m].values()))
  values={a:v[a] for a in ('minus','max','recent','freq','rank')};values.update(full=v[m],alt=v[alt])
  return dict(n=k,arms={a:sorted(pool,key=lambda f:-cnt[f])[:k] for a,cnt in values.items()})
 return dict(pool=pool,H3=branch('H3','path'),H4=branch('H4','latest'),topic_events=sum(y>0 for y in topic),eligible_occurrences={k:sum(len(e[j]) for e in events) for k,j in [('net',2),('path',3),('matched',4),('surviving',5)]})
def run(R,meta,src,packets):
 frozen();P=load(R/'pool.jl');A=load(R/'imports.jl');I=load(R/'cross.jl');S=load(meta);assert S.keys()==I.keys() and len(I)==263
 out=Path('stage.jl');existing=load(out) if out.exists() else {}
 for repo,roots,name in batches(meta):
  if not (src/(name+'.json')).exists():continue
  d=src/name;look={}
  for i,row in sorted(S.items()):
   if i in existing or row['repo']!=repo or row['commit'] not in roots:continue
   root=row['commit'];O=P[i]['files'][:10]+A[i]['extra'];assert not P[i]['skip'] and len(set(O))==len(O)==15
   events,counts=integration(d,root,i.rsplit('-',1)[1])
   p=json.load(gzip.open(packets/(i+'.json.gz')));assert p['iid']==i and p['snapshot_id']==row['snapshot_id']
   q=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
   v=dict(iid=i,counts=counts,**choose(q,O,P[i]['files'],events))
   with out.open('a') as stream:stream.write(json.dumps(v,sort_keys=True,separators=(',',':'))+'\n')
   existing[i]=v
  print(name,len(existing),flush=True)
def seal(R):
 frozen();S=load('stage.jl');P=load(R/'pool.jl');I=load(R/'cross.jl');A=load(R/'imports.jl')
 assert len(I)==263 and S.keys()==I.keys() and len(Path('stage.jl').read_text().splitlines())==263
 summary={};g=Counter()
 for i,v in S.items():
  g.update(v['counts']);O=P[i]['files'][:10]+A[i]['extra']
  assert not set(v['pool'])&set(O)
  for m in ('H3','H4'):
   assert v[m]['n'] in (0,1) and all(len(w)==v[m]['n'] and set(w)<=set(v['pool']) for w in v[m]['arms'].values())
 for m in ('H3','H4'):
  active=[i for i,v in S.items() if v[m]['n']]
  D=Counter(P[i]['split'] for i in active if S[i][m]['arms']['full']!=S[i][m]['arms']['minus'])
  summary[m]=dict(active=len(active),different=sum(D.values()),split=dict(D),informative=len(active)>=8 and sum(D.values())>=4 and len(D)==2)
 b=''.join(json.dumps(S[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(S)).encode();Path('decisions.jl').write_bytes(b)
 summary['path_counts']={k:sum(v['eligible_occurrences'][k] for v in S.values()) for k in ('net','path','matched','surviving')}
 summary.update(digest=sha(b),n=len(S),counts=dict(g),pool_cases=sum(bool(v['pool']) for v in S.values()),pool_total=sum(len(v['pool']) for v in S.values()),topic_cases=sum(v['topic_events']>0 for v in S.values()))
 Path('sealed.json').write_text(json.dumps(summary,sort_keys=True,indent=2)+'\n');print(summary)
if __name__=='__main__':{'run':run,'seal':seal}[sys.argv[1]](*map(Path,sys.argv[2:]))
