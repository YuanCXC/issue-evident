"""Decision-only extraction. No patch contents, labels, working-tree checkout or target execution."""
from pathlib import Path
from collections import Counter,defaultdict
import gzip,json,hashlib,sys,math,re,subprocess
from localmeta import batches,git
def load(p):return {r['iid']:r for r in map(json.loads,Path(p).read_text().splitlines())}
def sha(b):return hashlib.sha256(b).hexdigest()
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|migrations|docs?|benchmarks?)(?:/|[.\-_]|$)')
forbidden=re.compile(r'(?i)\b(?:security|csrf|auth|permissions?|passwords?|tokens?|credentials?|secrets?|advisory|malware|CVE|vulnerab\w*|exploit\w*|bypass\w*|inject\w*|denial|XSS|SSRF|RCE|dependabot|requirements|dependencies)\b')
def eligible(p):
 b=p.rsplit('/',1)[-1]
 return p.endswith('.py') and not (deny.search(p) or b.startswith(('test_','conftest')) or b.endswith('_test.py') or '..' in p.split('/') or p.startswith('/'))
stop=set('and for are but else file code test tests docs changes changed changelog change fix fixes fixed fixing bug add added adding additions remove removed some make makes use uses using when with this that the from its can will not through instead before after original these than new all how does was python django matplotlib sympy issue issues reported merge pull request simple also set version update updated ci build other which into only clean path error errors top now about example trying use has required missing current with does wrong class true false none files default name value object type data function returns should line return support avoid first more refactor refactoring ticket regression behavior source during through better added extra too why print output line result problem different behavior working work have get fails exception import from see out all time used model models self need method application use seem normal example possible would like since tests failed wanted same want following actual expected under doing without allow properly allow any list run defined things dict one need many test currently check manager two following get next able actual last patch clean cleanup changes style new can'.split())
def words(s):
 a=re.sub(r'([a-z])([A-Z])',r'\1 \2',s).lower()
 return {v for v in re.findall(r'[a-z][a-z0-9]{2,70}',a) if v not in stop}
def history(d,root,issue_no):
 rows=git(d,'log','--first-parent','--format=%H%x09%at%x09%ct%x09%P','--max-count=66','--no-patch',root).decode('ascii').splitlines()
 seq=[r.split('\t') for r in rows];assert seq[0][0]==root
 if len(seq)<66:return [],dict(short_history=1)
 for a,b in zip(seq,seq[1:]):assert a[3].split()[0]==b[0]
 first=seq[0];cut=int(first[2]);counts=Counter(slots=64)
 valid={}
 for j,(h,at,ct,par) in enumerate(seq[1:-1],1):
  if len(par.split())!=1:counts['merge']+=1;continue
  if int(at)>=cut or int(ct)>=cut:counts['time']+=1;continue
  valid[h]=j
 if not valid:return [],dict(counts)
 msg=git(d,'log','--no-walk=unsorted','--no-patch','--format=%H%x09%s',*valid).decode('utf-8','replace')
 topics={};refs=set();titles=set()
 for line in msg.split('\n'):
  if not line:continue
  h,subject=line.split('\t',1);assert h in valid
  if forbidden.search(subject):counts['blocked_subject']+=1;continue
  ticket=set(re.findall(r'(?i)(?:#|gh[- :]+|pr[- :]+)([0-9]{2,})',subject))
  signature=' '.join(subject.lower().split())
  if re.search(r'(?i)\b(?:back[ -]?port\w*|revert\w*|cherry[ -]?pick\w*|forward[ -]?port\w*)\b',subject) or ticket&refs or signature in titles or str(issue_no) in ticket:
   counts['repeats']+=1;continue
  refs.update(ticket);titles.add(signature)
  topics[h]=words(subject)
 assert counts['blocked_subject']+counts['repeats']+len(topics)==len(valid)
 if not topics:return [],dict(counts)
 current={p for p in git(d,'ls-tree','-r','--name-only','-z',root).decode('utf-8','replace').split('\0') if eligible(p)}
 inp=('\n'.join(topics)+'\n').encode()
 chunks=subprocess.check_output(['git','--no-lazy-fetch','-c','core.hooksPath=/dev/null','diff-tree','--stdin','--name-only','-r','--no-renames','--no-ext-diff','--no-textconv','-z'],cwd=d,input=inp,stderr=subprocess.PIPE,timeout=60)
 paths=defaultdict(set);key=None
 for raw in chunks.split(b'\0'):
  v=raw.decode('utf-8','replace')
  if v in topics:key=v
  elif v in current:
   assert key in topics;paths[key].add(v)
 events=[(valid[h],topics[h],paths[h]) for h in topics if paths[h]]
 counts['no_eligible_path']=len(topics)-len(events);counts['events']=len(events)
 assert sum(v for k,v in counts.items() if k!='slots')==64
 return sorted(events),dict(counts)
def pick(q,O,P,events):
 Q=words(q);n=len(events);df=Counter(t for j,w,b in events for t in w)
 titles=[sum(math.log((n+1)/(df[w]+.5)) for w in sorted(Q&terms)) for _,terms,_ in events]
 avg=sum(titles)/max(1,n);top=set(O[:10]);seen=set(O);idx={f:j for j,f in enumerate(P)}
 touched=defaultdict(list)
 for k,(j,w,B) in enumerate(events):
  for f in B-seen:touched[f].append(k)
 freq={f:len(L) for f,L in touched.items()};rec={f:events[L[0]][0] for f,L in touched.items()}
 key=lambda f:(rec[f],idx.get(f,9999),f)
 pool=sorted(touched,key=key)
 rank=lambda f:idx.get(f,9999)
 v={a:Counter() for a in ('sum','max','freq','recent','rank','H1','u1','H2','u2','breadth')}
 for f,L in touched.items():
  m=len(L);total=sum(titles[k] for k in L)
  v['sum'][f]=total;v['max'][f]=max(titles[k] for k in L);v['freq'][f]=m;v['recent'][f]=-rec[f];v['rank'][f]=-rank(f)
  if n>m and n>1:
   scale=math.sqrt(m*(n-m)/(n-1));v['H1'][f]=(total-m*avg)/scale;v['u1'][f]=total/scale
  for k in L:
   B=events[k][2];w=1/max(1,len(B)-1)
   v['breadth'][f]+=titles[k]*w
   if B&top:v['H2'][f]+=titles[k]*w;v['u2'][f]+=w
 def make(m,d):
  names=['sum','max','freq','recent','rank']+(['breadth'] if m=='H2' else [])
  scoring={k:v[k] for k in names};scoring.update(full=v[m],minus=v[d])
  active=int(any(x>1e-12 for x in v[m].values()))
  choices={arm:sorted(pool,key=lambda f:-z[f])[:active] for arm,z in scoring.items()}
  return dict(n=active,arms=choices,positive={arm:sum(z[f]>1e-12 for f in pool) for arm,z in scoring.items() if arm not in ('rank','recent')})
 return dict(pool=pool,H1=make('H1','u1'),H2=make('H2','u2'),topic_events=sum(x>0 for x in titles))
def frozen():
 for ln in Path('lock.sha256').read_text().splitlines():
  h,p=ln.split();assert h==sha(Path(p).read_bytes())
def run(R,meta,src,packets):
 frozen();P=load(R/'pool.jl');A=load(R/'imports.jl');I=load(R/'cross.jl');S=load(meta);assert S.keys()==I.keys() and len(I)==263
 out=Path('stage.jl');existing=load(out) if out.exists() else {}
 for repo,roots,name in batches(meta):
  if not (src/(name+'.json')).exists():continue
  d=src/name;look={}
  for i,row in sorted(S.items()):
   if i in existing or row['repo']!=repo or row['commit'] not in roots:continue
   root=row['commit'];O=P[i]['files'][:10]+A[i]['extra'];assert not P[i]['skip'] and len(set(O))==len(O)==15
   events,counts=history(d,root,i.rsplit('-',1)[1])
   p=json.load(gzip.open(packets/(i+'.json.gz')));assert p['iid']==i and p['snapshot_id']==row['snapshot_id']
   q=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
   v=dict(iid=i,counts=counts,**pick(q,O,P[i]['files'],events))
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
  for m in ('H1','H2'):
   assert v[m]['n'] in (0,1) and all(len(w)==v[m]['n'] and set(w)<=set(v['pool']) for w in v[m]['arms'].values())
 for m in ('H1','H2'):
  active=[i for i,v in S.items() if v[m]['n']]
  D=Counter(P[i]['split'] for i in active if S[i][m]['arms']['full']!=S[i][m]['arms']['minus'])
  summary[m]=dict(active=len(active),different=sum(D.values()),split=dict(D),informative=len(active)>=8 and sum(D.values())>=4 and len(D)==2)
 b=''.join(json.dumps(S[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(S)).encode();Path('decisions.jl').write_bytes(b)
 summary.update(digest=sha(b),n=len(S),counts=dict(g),pool_cases=sum(bool(v['pool']) for v in S.values()),pool_total=sum(len(v['pool']) for v in S.values()),topic_cases=sum(v['topic_events']>0 for v in S.values()))
 Path('sealed.json').write_text(json.dumps(summary,sort_keys=True,indent=2)+'\n');print(summary)
if __name__=='__main__':{'run':run,'seal':seal}[sys.argv[1]](*map(Path,sys.argv[2:]))
