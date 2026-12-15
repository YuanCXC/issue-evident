import collections, gzip, hashlib, json, keyword, random, re, sys, math
from fractions import Fraction
from collections import Counter,defaultdict
from pathlib import Path as P
base=P('innovation-lab/candidate/cache'); older=P('innovation-lab/workflow/cache')
cohort=P('innovation-five/terminal/outsider/t27/publish/cohort.json')
scope=P('innovation-five/sourceview/SV4-obligations/scope_ah.json')

sys.path.insert(0,str((base/'deps').resolve()))
import tokenizers
assert tokenizers.__version__=='0.22.1' and __debug__
def h(b):return hashlib.sha256(b).hexdigest()
def b1(b):return hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()
def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def check(path,s):
 b=path.read_bytes(); assert h(b)==s;return b
def check_blob(rel,path=None):
 b=(path or base/rel).read_bytes();assert b1(b)==pins[rel];return b
def project(rel,key,path=None):
 sel={}
 for row in check_blob(rel,path).splitlines():
  i=re.search(rb'"iid"\s*:\s*"([A-Za-z0-9_-]+)"',row)[1].decode()
  if i not in tasks:continue
  x=json.loads(row);assert x['iid']==i and i not in sel
  sel[i]=x[key]
 assert sel.keys()==tasks.keys()
 return sel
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
extra=project(r2+'execution.jsonl','extra')
plan=project(r2+'plan.jsonl','checks',older/'200_plan.jsonl')
ref=project(r+'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl','arms')
idf=json.loads(check_blob(r+'168-s3-string-ids/20261203T143256-pilot/interface.json'))
first='<|im_start|>system\n'+idf['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
end='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
instruction=idf['instruction']
tok=tokenizers.Tokenizer.from_str(check(base/'tokenizer.json','aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4').decode())
def meter(raw):return len(tok.encode(first+raw+end,add_special_tokens=False).ids)
deny=re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets?|credentials?|advisories|crypto?|vulnerabilit\w*|test(?:ing|s)?|vendor|external|exploit\w*|passwords?)(?:/|[.\-_]|$)')
def safe(p):return p.endswith('.py') and not deny.search(p) and not p.startswith('/') and '..' not in p.split('/') and not EXCL.search(p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
OBS=project(r+'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl','facts')
def unpack(iid):
 rel=r+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'+iid+'.json.gz'
 packet=json.loads(gzip.decompress(check_blob(rel)))
 assert packet['iid']==iid and packet['snapshot_id']==tasks[iid]['snapshot_id'] and len(plan[iid])==3
 lib=packet['library']+extra[iid];D=ref[iid]['D']
 cards=[lib[k] for k in D['table']];keys=[tuple(c['key']) for c in cards]
 assert len(set(keys))==len(cards) and len(cards) in (25,26)
 if any(not safe(p) or BAD.search(p+'.'+q) for p,q in keys):return 'path_or_symbol_guard'
 issue=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue']
 if GUARD.search(issue):return 'issue_guard'
 if any(GUARD.search(js(c)) or BAD.search(c['path']+'.'+c['symbol']) for c in plan[iid]):return 'plan_guard'
 body=[];idx={};texts={}
 for j,c in enumerate(cards):
  ns=c['source_lines'];lines={int(k):v for k,v in re.findall(r'^([0-9]+): (.*)$',c['text'],re.MULTILINE)}
  assert list(lines)==ns and ns==sorted(set(ns)) and ns
  path,name=keys[j]
  idx[path,name]='LOC_'+chr(65+j);texts[path,name]=lines
  body.append(dict(id=idx[path,name],path=path,qname=name,lines=ns,source='\n'.join(lines.values())))
 random.Random('198-source-final-'+iid).shuffle(body)
 orig=instruction+js(dict(issue=issue,candidates=body))
 assert h(orig.encode())==D['sha256'] and meter(orig)==D['estimate']
 cols=['id','path','qname','lines','source'];compressed=dict(issue=issue,columns=cols,candidates=[list(c.values()) for c in body])
 assert [dict(zip(cols,row,strict=True)) for row in json.loads(js(compressed))['candidates']]==body
 return issue,idx,texts,orig,compressed
ARMS=('full','no_debt','raw','count','bm25','near','null')
COMPARE=ARMS[1:-1]
REVIEW='review 是 [原计划点名的候选, 独立复核候选]。请结合题面和各自源码，核对两者是否真的相关，再对全部候选作答。点名不表示正确，两者均不强制入选。未指定时照常判断。\n'
STOP=set(keyword.kwlist)|{'self','cls','true','false','none','return','the','a','to','and','with','of','in','is','it','my','at','can','for','not','this','if','do','as','be','on','that','its','are','an','or','your','you','have','will','was','be','by','has','when','why','which','what','we'}
def terms(s):
 return [t for n in re.findall(r'[a-zA-Z_][a-zA-Z0-9_]*',s) for t in re.sub(r'(?<=[a-z])(?=[A-Z])','_',n).lower().split('_') if len(t)>1 and t not in STOP]
def bm(issue,keys,shown):
 q=set(terms(issue));counts=[Counter(terms(name)*2+terms('\n'.join(shown[path,name].values()))) for path,name in keys]
 N=len(keys);avg=sum(sum(row.values()) for row in counts)/N
 df=Counter(t for row in counts for t in row if t in q);assert avg>0
 def score(row):
  norm=1.2*(0.25+0.75*sum(row.values())/avg)
  return sum(math.log(1+(N-df[t]+0.5)/(df[t]+0.5))*2.2*row[t]/(norm+row[t]) for t in sorted(q&row.keys()))
 return [score(row) for row in counts]
def pair(i,inp):
 issue,idx,seen,orig,comp=inp
 keys=list(idx);ids=list(idx.values());n=len(ids)
 P=[]
 for c in plan[i]:
  key=c['path'],c['symbol']
  if key in idx and keys.index(key) not in P:P.append(keys.index(key))
 checks=[c[k] for c in plan[i] for k in ('symbol','subject','when','effect','reject')]
 tokens=set(t for s in checks for t in re.findall(r'[^\W\d]\w*',s))
 def writes(fact):
  k,v=fact
  return v in tokens if k=='symbol' else any(v in s for s in checks)
 act=ref[i]['D'];checks_by_card=[];raws=[]
 for pos,j in enumerate(act['table']):
  line_nums=set(seen[keys[pos]]);raw=set();checked=set()
  for e in OBS[i].get(str(j),[]):
   assert set(e['lines'])<=line_nums
   if e['fact'][0] not in ('symbol','literal'):continue
   kind,v=e['fact'];assert isinstance(v,str) and v
   raw.add((kind,v))
   if e['lines']:checked.add((kind,v))
  checks_by_card.append(checked);raws.append(raw)
 A=next((p for p in P if not checks_by_card[p]),None)
 outside=[p for p in range(n) if p not in P]
 stats=dict(named=len(P),no_support_named=sum(not checks_by_card[p] for p in P),checked_seats=sum(bool(c) for c in checks_by_card),raw_seats=sum(bool(c) for c in raws))
 def build(table):
  freq=Counter(f for slot in table for f in slot)
  accounted=set().union(*(table[p] for p in P))|{f for f in freq if writes(f)}
  rem=[xs-accounted for xs in table]
  def calculate(sets):
   return [sum((Fraction(1,freq[f]) for f in vals),Fraction()) for vals in sets]
  return rem,calculate(rem),calculate(table)
 debt,full,nod=build(checks_by_card);_,raw,_=build(raws)
 stats.update(checked_outside=sum(bool(checks_by_card[p]) for p in outside),residual_slots=sum(bool(debt[p]) for p in outside),covered_distinct=len(set().union(*checks_by_card)),unplanned_distinct=len(set().union(*debt)))
 if A is None:return 'no_A',stats,None
 if not any(full[p]>0 for p in outside):return 'no_unplanned_evidence',stats,None
 score=bm(issue,keys,seen)
 def winner(values):return max(outside,key=lambda p:values[p])
 def near(p):
  return (0,abs(min(seen[keys[p]])-min(seen[keys[A]])),p) if keys[p][0]==keys[A][0] else (1,0,p)
 picks=dict(full=winner(full),no_debt=winner(nod),raw=winner(raw),count=winner(list(map(len,checks_by_card))),bm25=winner(score),near=min(outside,key=near),null=None)
 assert full[picks['full']]>0 and all(p in outside for p in picks.values() if p is not None)
 assert not checks_by_card[A] and debt[picks['full']] and not any(writes(f) for f in debt[picks['full']])
 # All opponents judged under common, neutral framing; no adversarial choice is announced as fact.
 prompts={k:instruction+REVIEW+js(dict(comp,review=[ids[A],ids[p] if p is not None else '未指定'])) for k,p in picks.items()}
 for k,t in prompts.items():
  z=json.loads(t[len(instruction+REVIEW):]);pair=z.pop('review');assert z==comp and pair[0]==ids[A] and pair[1]==(ids[picks[k]] if picks[k] is not None else '未指定')
 costs={k:meter(t) for k,t in prompts.items()}
 distinct=list(dict.fromkeys(prompts.values()))
 assert len(distinct)==len(set(picks.values()))
 equiv={k:distinct.index(v)+1 for k,v in prompts.items()}
 lead=picks['full'];items=debt[lead]
 metadata=dict(ops=picks,A=A,prompt_class=equiv,actual=costs,unplanned_on_B=len(items),kind=dict(Counter(f[0] for f in items)),
               score_tied=sum(full[p]==full[lead] for p in outside))
 if len(set(costs.values()))!=1 or max(max(costs.values()),meter(instruction+js(comp)))>act['estimate']:
  return 'meter_stop',stats,metadata
 return 'active',stats,metadata
def run():
 ts=[]
 for n,i in enumerate(ordered):
  if i not in tasks:
   ts.append(dict(t=n,status='protected'));continue
  inp=unpack(i);t=dict(t=n,g=groups.index(tasks[i]['repo']))
  if isinstance(inp,str):t['status']=inp;ts.append(t);continue
  issue,idx,seen,orig,comp=inp
  state,details,heads=pair(i,inp);t.update(status=state,stats=details,D=ref[i]['D']['estimate'],compact=meter(instruction+js(comp)),N=len(idx),L=sum(map(len,seen.values())))
  if heads:t.update(heads)
  ts.append(t)
 assert len(ts)==177
 a=[t for t in ts if t['status']=='active'];b=[t for t in ts if 'stats' in t]
 totals=Counter(t['status'] for t in ts)
 different={k:sum(t['ops'][k]!=t['ops']['full'] for t in a) for k in COMPARE}
 repos={k:len({t['g'] for t in a if t['ops'][k]!=t['ops']['full']}) for k in COMPARE}
 active_groups=len({t['g'] for t in a});passed=len(a)>=8 and active_groups>=2 and min(different.values())>=4
 grouped=Counter()
 for t in b:grouped.update(t['stats'])
 costs={k:sum(t['actual'][k] for t in a) for k in ARMS};costs.update(D=sum(t['D'] for t in a),compact=sum(t['compact'] for t in a))
 inputs=dict(shared_all_active=sum(len(set(t['prompt_class'].values()))+2 for t in a),independent_all_active=len(a)*(len(ARMS)+2))
 evidence=Counter()
 for t in a:evidence.update(t['kind'])
 summary=dict(dev=177,screened=len(b),cards=sum(t['N'] for t in b),rows=sum(t['L'] for t in b),totals=totals,stats=grouped,active_repos=active_groups,different=different,different_repos=repos,gate=passed,costs_active=costs,costs_reviewed={k:sum(t[k] for t in b) for k in ('D','compact')},conditional_inputs_only=inputs,model_calls=0,fact_kinds=evidence,top_ties=sum(t['score_tied']>1 for t in a))
 return dict(summary=summary,traces=ts)
if __name__=='__main__':print(json.dumps(run(),ensure_ascii=True,sort_keys=True,separators=(',',':')))
