import ast, collections, gzip, hashlib, io, json, keyword, random, re, sys, tarfile, tokenize, warnings, itertools
from collections import Counter,defaultdict
from pathlib import Path as P
warnings.filterwarnings('ignore', category=SyntaxWarning)
base=P('innovation-lab/candidate/cache'); older=P('innovation-lab/workflow/cache')
cohort=P('innovation-five/terminal/outsider/t27/publish/cohort.json')
scope=P('innovation-five/sourceview/SV4-obligations/scope_ah.json')
archive=P('innovation-five/retrieval/downstream')
def h(b):return hashlib.sha256(b).hexdigest()
def b1(b):return hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()
def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def check(path,s):
 b=path.read_bytes(); assert h(b)==s;return b
def check_blob(rel,path=None):
 b=(path or base/rel).read_bytes();assert b1(b)==pins[rel];return b
meta=json.loads(check(cohort,'3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'))
use=set(json.loads(check(scope,'60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7')))
tasks={i:r for i,r in meta.items() if h(('AH|'+i).encode()) in use}
assert len(tasks)==len(use)==177 and all(v['split']=='discovery' for v in tasks.values())
ordered=sorted(tasks,key=lambda i:h(('b1rows/'+i).encode()))
rows=[json.loads(row) for row in check(P('innovation-five/slice/RD1-public/observations.jl'),'9f5867f56e6da55fd50d6b34f6653d2fcc522b43517fcdc84e1a7b0e4912295d').splitlines()]
groups=sorted({v['repo'] for v in tasks.values()},key=lambda x:h(('b1group/'+x).encode()))
assert all(row['g']==groups.index(tasks[i]['repo']) for i,row in zip(ordered,rows,strict=True))
tasks={i:tasks[i] for i,row in zip(ordered,rows) if not row['blocked']}
assert len(tasks)==171
GUARD=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?|rce|xxe|xss|unsafe|privilege|spoofing|directory.traversal|sandbox.escape|arbitrary.code|malware)\b')
BAD=re.compile(r'(?i)(authenticat|password|vulnerab|credential|security|injection|crypto|secret|signing|sqli|xss|session|token|backdoor|malicious)')
EXCL=re.compile(r'(?i)(?:^|/)(?:examples?|third_party|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)')
tree=json.loads(check(P('innovation-five/retrieval/git-tree.json'),'a59d08bb30b345b3808f442931e61b6d749d8aa866d3e45d7d6a22b3e8b6ccd3'))
assert tree['sha']=='e136f62d289b4b92af3a233667f77d8f6e83e987' and not tree['truncated']
pins={x['path']:x['sha'] for x in tree['tree'] if x['type']=='blob'}
assert h(js(sorted(pins.items())).encode())=='c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
r='runs/s3-function-locator/'; r2=r+'200-s3-evidence-queries/20261207-executable-checks/'
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets?|credentials?|advisories|crypto?|vulnerabilit\w*|test(?:ing|s)?|vendor|external|exploit\w*|passwords?)(?:/|[.\-_]|$)')
def safe(p):return p.endswith('.py') and not deny.search(p) and not p.startswith('/') and '..' not in p.split('/') and not EXCL.search(p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
ARMS=('full','fixed','included','head_only','singletons')
def trial(iid):
 rel=r+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'+iid+'.json.gz'
 p=json.loads(gzip.decompress(check_blob(rel)));assert p['iid']==iid and p['snapshot_id']==tasks[iid]['snapshot_id']
 if GUARD.search(json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']):return dict(status='issue_guard')
 opts=[o['id'] for o in p['options']];N=len(opts);assert len(set(opts))==N and 4<=N<=6
 lib=p['library'];base=p['fallback']
 ks=[tuple(c['key']) for c in lib];core=set(ks[j] for j in base);assert len(core)==len(base) in (19,20)
 assert set(ks[:len(p['bound'])])==set(map(tuple,p['bound']))
 index=range(len(p['bound']))
 routes={tuple(j['options']):j['arms']['behavior'] for j in p['plans']}
 assert set(routes)==set(itertools.chain.from_iterable(itertools.permutations(opts,u) for u in (1,2,3)))
 if any(b is None for b in routes.values()):return dict(status='incomplete')
 def ok(k):return safe(k[0]) and not BAD.search('.'.join(k))
 if not all(map(ok,core)):return dict(status='core_guard')
 def project(arm):
  chosen={}
  for j in itertools.chain(arm['cards'],index):
   k=ks[j]
   if k not in core and k not in chosen:chosen[k]=j
   if len(chosen)==6:break
  assert len(chosen)==6 and not (set(chosen)&core)
  return chosen
 packed={z:project(x) for z,x in routes.items()}
 selected=set().union(*(set(v) for v in packed.values()))
 if not all(map(ok,selected)):return dict(status='extra_guard')
 heads={o['id']:o['arms']['behavior']['heads'] for o in p['options']}
 def lines(j):
  ns=lib[j]['source_lines'];assert ns and sorted(set(ns))==ns
  return ns
 def sees(ev,v):
  k,line=ev;return k in v and line in lines(v[k])
 byarm={a:[] for a in ARMS};invalid=Counter();guaranteed=Counter();catalog={}
 for o in opts:
  others=[e for e in opts if e!=o]
  no={z:v for z,v in packed.items() if o not in z}
  yes={z:v for z,v in packed.items() if o in z}
  assert (o,) in yes and tuple(others[:3]) in no
  common=set.intersection(*(set(v) for v in yes.values()))
  without=set().union(*(set(v) for v in no.values()))
  singles={k for e in others for k in packed[e,]}
  competitors={ks[j] for e in others for j in heads[e] if ks[j] in selected}
  candidates=[(ks[j],ln) for j in heads[o] if ks[j] in packed[o,] for ln in lines(j) if ln in lines(packed[o,][ks[j]])]
  win={a:None for a in ARMS}
  for ev in candidates:
   k,ln=ev;always=k in common and all(sees(ev,v) for v in yes.values())
   valid=always and k not in without
   test=dict(full=valid,fixed=k not in no[tuple(others[:3])],included=always,head_only=k not in competitors,singletons=k not in singles)
   for a,t in test.items():
    if t and win[a] is None:
     if ev not in catalog:catalog[ev]=len(catalog)+1
     win[a]=catalog[ev]
     if not valid:invalid[a]+=1
     else:guaranteed[a]+=1
  for a in ARMS:byarm[a].append(win[a] or 0)
 assert invalid['full']==0
 assert len({v for v in byarm['full'] if v})==sum(bool(v) for v in byarm['full'])
 return dict(status='reviewed',options=N,routes=len(routes),arms=byarm,invalid=invalid,verified=guaranteed)
def run():
 traces=[]
 for n,i in enumerate(ordered):
  if i not in tasks:traces.append(dict(t=n,status='protected'));continue
  obs=trial(i);traces.append(dict(t=n,g=groups.index(tasks[i]['repo']),**obs))
 ct=Counter(row['status'] for row in traces);rows=[t for t in traces if t['status']=='reviewed']
 def n(t,a):return sum(bool(v) for v in t['arms'][a])
 active=[t for t in rows if n(t,'full')>=2]
 differences={a:sum(t['arms'][a]!=t['arms']['full'] for t in rows) for a in ARMS[1:]}
 differences2={a:sum(t['arms'][a]!=t['arms']['full'] for t in active) for a in ARMS[1:]}
 dist=Counter(n(t,'full') for t in rows)
 invalid=Counter();v=Counter()
 for t in rows:invalid.update(t['invalid']);v.update(t['verified'])
 k=len({t['g'] for t in active})
 passed=len(active)>=8 and k>=2 and min(differences.values())>=4
 summary=dict(status=ct,plans=sum(t['routes'] for t in rows),options=sum(t['options'] for t in rows),dist=dist,
              eligible=len(active),repos=k,announced={a:sum(n(t,a) for t in rows) for a in ARMS},violations=invalid,
              valid=v,differences=differences,active_differences=differences2,gate=passed,model_calls=0)
 return dict(summary=summary,traces=traces)
if __name__=='__main__':print(json.dumps(run(),ensure_ascii=True,sort_keys=True,separators=(',',':')))
