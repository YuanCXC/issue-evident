import ast, collections, gzip, hashlib, io, json, keyword, random, re, sys, tarfile, tokenize, warnings, itertools
from collections import Counter,defaultdict
from pathlib import Path as P
warnings.filterwarnings('ignore', category=SyntaxWarning)
base=P('innovation-lab/candidate/cache'); older=P('innovation-lab/workflow/cache')
cohort=P('innovation-five/terminal/outsider/t27/publish/cohort.json')
scope=P('innovation-five/sourceview/SV4-obligations/scope_ah.json')
archive=P('innovation-five/retrieval/downstream')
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
def parse_doc(src):
 out=defaultdict(list)
 def walk(node,scope):
  if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
   scope=scope+(node.name,)
   if not isinstance(node,ast.ClassDef):out['.'.join(scope)].append(node)
  for sub in ast.iter_child_nodes(node):walk(sub,scope)
 walk(ast.parse(src),());return src.splitlines(),out
def sources(iid,paths):
 if not paths:return {}
 f=archive/(iid+'.tgz');r=tasks[iid]
 assert f.stat().st_size<80000000 and h(f.read_bytes())==r['archive']
 data={};total=0
 with tarfile.open(f,'r:gz') as t:
  for member in t:
   prefix,_,path=member.name.partition('/')
   assert prefix==r['repo'].split('/')[-1]+'-'+r['commit']
   if path not in paths:continue
   assert safe(path) and member.isfile() and not member.issym() and not member.islnk() and path not in data
   assert 0<member.size<4000000
   total+=member.size; assert total<=70000000
   raw=t.extractfile(member).read();enc=tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
   assert enc.lower().replace('_','-') in ('utf-8','utf-8-sig','iso-8859-1','ascii')
   data[path]=parse_doc(raw.decode(enc))
   if len(data)==len(paths):break
 assert data.keys()==paths
 return data
SCOPE=(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda,ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp)
SIMPLE=(ast.Assign,ast.AnnAssign,ast.AugAssign,ast.Expr,ast.Raise,ast.Return,ast.Delete,ast.Assert)
def walk(root):
 if isinstance(root,SCOPE):return
 yield root
 for sub in ast.iter_child_nodes(root):yield from walk(sub)
def blank(n):return isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str)
def parts(root):
 if blank(root):return []
 return [n for n in walk(root) if isinstance(n,(*SIMPLE,ast.expr)) and not isinstance(n,ast.Expr)]
def form(node):return ast.dump(node,include_attributes=False).replace('ctx=Store()','ctx=Load()')
def opname(text):
 s=text.strip()
 if not 0<len(s)<=4096:return None
 if re.match(r'^(if|elif|while)\s+',s):s=s.split(None,1)[1].removesuffix(':').strip()
 try:b=ast.parse(s).body
 except (SyntaxError,ValueError,RecursionError):return None
 if len(b)!=1 or not isinstance(b[0],SIMPLE) or blank(b[0]):return None
 return form(b[0].value if isinstance(b[0],ast.Expr) else b[0])
def token(t):
 if isinstance(t,ast.Name):return t.id
 if isinstance(t,ast.Attribute):
  z=token(t.value);return z+'.'+t.attr if z else ''
 return ''
def named(node,obj):
 return not obj or any(token(x)==obj or isinstance(x,ast.Attribute) and x.attr==obj for x in walk(node))
def words(s):
 return set(re.findall(r'[a-zA-Z_][a-zA-Z0-9_]*',s.lower()))-set(keyword.kwlist)-{'self','cls','true','false','none','return','the','a','to','and','with','of','in','is','it','my','at','can','for','not','this','if','do','as','be','on'}
def xy(x,y):return (x.lineno,y.lineno)
def query(c,idx,texts,docs,issue,stats):
 key=(c['path'],c['symbol']);rel=c['relation']
 def skip(reason):stats[reason]+=1;return
 if key not in idx:return skip('off_card')
 if rel not in ('guard','flow','handoff'):return skip('nontyped')
 lines,table=docs[key[0]];seen=texts[key]
 assert all(0<j<=len(lines) and ln==lines[j-1] for j,ln in seen.items())
 fns=table.get(key[1],[])
 if len(fns)!=1:return skip('owner_unknown')
 fn=fns[0]
 if not fn.lineno<=min(seen)<=max(seen)<=fn.end_lineno:return skip('outside_owner')
 if len(seen)>99:return skip('pointer_overflow')
 X,Y=map(opname,(c['when'],c['effect']));obj=c['subject'].strip()
 if not X or not Y:return skip('malformed_op')
 if obj and not all(t.isidentifier() and not keyword.iskeyword(t) for t in obj.split('.')):return skip('malformed_object')
 def shown(a,b):return a<=b and all(i in seen for i in range(a,b+1))
 def vis(n):return shown(n.lineno,n.end_lineno)
 def okpair(x,y):return x.lineno!=y.lineno and shown(min(x.lineno,y.lineno),max(x.end_lineno,y.end_lineno)) and (named(x,obj) or named(y,obj))
 nodes=[n for st in fn.body for n in walk(st)]
 legal=[n for n in nodes if isinstance(n,SIMPLE) and not blank(n)]
 lhs=set();rhs=set();edges=set()
 if rel=='guard':
  rhs.update(y for st in legal if vis(st) for y in parts(st) if vis(y))
  for op in nodes:
   if not isinstance(op,(ast.If,ast.While)) or not shown(op.lineno,op.test.end_lineno):continue
   lhs.add(op.test)
   for st in op.body:
    if isinstance(st,SIMPLE) and shown(op.lineno,st.end_lineno):
     edges.update((op.test,y) for y in parts(st) if y in rhs and okpair(op.test,y))
 if rel=='handoff':
  for op in nodes:
   if not isinstance(op,ast.Call):continue
   Xs=[m for v in op.args+[k.value for k in op.keywords] for m in parts(v) if vis(m)]
   Ys=[m for m in (op.func,op) if vis(m)]
   lhs.update(Xs);rhs.update(Ys)
   if vis(op):edges.update((x,y) for x in Xs for y in Ys if okpair(x,y))
 if rel=='flow':
  nonlocal_names={k for n in nodes if isinstance(n,(ast.Nonlocal,ast.Global)) for k in n.names}
  rhs.update(y for st in legal if vis(st) for y in parts(st) if vis(y))
  for parent in [fn]+nodes:
   for _,block in ast.iter_fields(parent):
    if not (isinstance(block,list) and block and all(isinstance(s,ast.stmt) for s in block)):continue
    for pos,st in enumerate(block):
     if not isinstance(st,ast.Assign) or len(st.targets)!=1 or not isinstance(st.targets[0],ast.Name) or not vis(st):continue
     k=st.targets[0].id
     if k in nonlocal_names or any(isinstance(n,ast.NamedExpr) for n in walk(st)):continue
     xs=[st,st.targets[0],st.value];lhs.update(xs)
     for nxt in block[pos+1:]:
      if not isinstance(nxt,SIMPLE) or not shown(st.lineno,nxt.end_lineno) or any(isinstance(n,ast.NamedExpr) for n in walk(nxt)):break
      for y in parts(nxt):
       if y in rhs and any(isinstance(q,ast.Name) and isinstance(q.ctx,ast.Load) and q.id==k for q in walk(y)):
        edges.update((x,y) for x in xs if okpair(x,y))
      if isinstance(nxt,(ast.Return,ast.Raise)) or any(isinstance(n,ast.Name) and n.id==k and not isinstance(n.ctx,ast.Load) for n in walk(nxt)):break
 a=[n for n in lhs if form(n)==X];b=[n for n in rhs if form(n)==Y]
 if a and b:return skip('both_observed')
 if not a and not b:return skip('neither_observed')
 if len(a)+len(b)!=1:return skip('ambiguous_single')
 stats['single_'+rel]+=1
 side=0 if a else 1;anchor=(a or b)[0]
 linked={xy(x,y) for x,y in edges if (x,y)[side] is anchor}
 if not linked:return skip('no_connected_visible_partner')
 pool={xy(x,y) for x in lhs for y in rhs if okpair(x,y)}
 anchored={xy(x,y) for x in lhs for y in rhs if (x,y)[side] is anchor and okpair(x,y)}
 typed={xy(x,y) for x,y in edges}
 assert linked<=typed<=pool and linked<=anchored<=pool
 near=lambda z:(abs(z[1]-z[0]),z)
 hint=c['line'];hint=hint if type(hint)==int and hint>0 else min(seen)
 terms=list(map(words,(c['when'],c['effect'],issue)));S={j:words(ln) for j,ln in seen.items()}
 def steer(z):
  other=1-side;k=z[other]
  return (-len(S[k]&terms[other]),-len(S[k]&terms[2]),*near(z))
 def general(z):
  return (-sum(len(S[z[j]]&terms[j]) for j in range(2)),-len((S[z[0]]|S[z[1]])&terms[2]),*near(z))
 picks={'full':min(linked,key=steer),'no_edge':min(anchored,key=near),
        'no_anchor':min(typed,key=lambda z:(min(abs(j-hint) for j in z),*near(z))),
        'lex':min(pool,key=general),'nearest_edge':min(linked,key=near)}
 pos={n:j+1 for j,n in enumerate(seen)}
 pairs={arm:[pos[x],pos[y]] for arm,(x,y) in picks.items()}
 pairs['null']=[0,0]
 stats['eligible_'+rel]+=1
 stats['multiple_possible_partners']+=int(len(linked)>=2)
 stats['has_distinct_nonedge_option']+=int(bool(anchored-linked))
 stats['has_distinct_nonanchor_option']+=int(bool(typed-linked))
 return idx[key],pairs,side,len(linked),len(anchored),len(typed),len(pool)
ARMS=('full','no_edge','no_anchor','lex','nearest_edge','null')
CONTROLS=('no_edge','no_anchor','lex')
DETAIL='review=[id,关系,假设左端,假设右端,左行位,右行位]；假设未证实，行位按卡内顺序从01计，00表示无提示。仅供复核，不代表已知因果或排除理由。\n'
def run():
 totals=Counter(dev=177,protected=6);diff=Counter();sumcost=Counter();oldcost=Counter();counts=Counter();traces=[];repos=set();changed_repos=defaultdict(set);needed=Counter()
 for n,i in enumerate(ordered):
  if i not in tasks:
   traces.append(dict(t=n,status='protected'));continue
  inp=unpack(i);group=groups.index(tasks[i]['repo']);trace=dict(t=n,g=group)
  if isinstance(inp,str):
   totals[inp]+=1;trace['status']=inp;traces.append(trace);continue
  issue,idx,seen,orig,comp=inp
  rawbase=instruction+js(comp)
  billed=ref[i]['D']['estimate'];compact=meter(rawbase)
  totals['reviewed']+=1;totals['cards']+=len(idx);totals['visible_rows']+=sum(map(len,seen.values()))
  oldcost['D']+=billed;oldcost['compact']+=compact
  wanted={c['path'] for c in plan[i] if (c['path'],c['symbol']) in idx}
  docs=sources(i,wanted);totals['files']+=len(docs)
  stat=Counter();options=[]
  for j,c in enumerate(plan[i]):
   obs=query(c,idx,seen,docs,issue,stat)
   if obs:options.append((j,c,obs))
  counts.update(stat)
  trace.update(stats=stat,D=billed,compact=compact,N=len(idx),L=sum(map(len,seen.values())),options=len(options))
  if not options:
   trace['status']='no_partner';totals['no_partner']+=1;traces.append(trace);continue
  totals['structural_eligible']+=1
  j,c,(cid,pairs,side,*pools)=options[0];digs={};costs={}
  rawset=set()
  for arm,v in pairs.items():
   review=[cid,c['relation'],c['when'],c['effect'],*[str(w).zfill(2) for w in v]]
   raw=instruction+DETAIL+js(dict(comp,review=review))
   sec=json.loads(raw[len(instruction+DETAIL):])
   assert sec.pop('review')==review and sec==comp
   digs[arm]=h(raw.encode());costs[arm]=meter(raw)
   rawset.add(raw)
  assert len(rawset)==len(set(map(tuple,pairs.values())))==len(set(digs.values()))
  trace.update(first=j,rel=c['relation'],side=side,pools=pools,positions=pairs,actual=costs,prompt_class={k:list(dict.fromkeys(digs.values())).index(v)+1 for k,v in digs.items()})
  if len(set(costs.values()))!=1 or max(compact,max(costs.values()))>billed:
   totals['budget_abstain']+=1;trace['status']='budget_abstain';traces.append(trace);continue
  trace['status']='active';traces.append(trace);repos.add(group)
  totals['active']+=1;sumcost.update(costs);sumcost.update(D=billed,compact=compact)
  for arm in pairs:
   if pairs[arm]!=pairs['full']:
    assert digs[arm]!=digs['full'];diff[arm]+=1;changed_repos[arm].add(group)
  needed['active_if_all_review_arms_share_exact_per_item_prompt']+=len(rawset)
  needed['active_with_compact_and_D']+=len(rawset|{orig,rawbase})
  needed['active_deliberately_separate']+=len(ARMS)+2
 assert len(traces)==177
 assert sum(totals[k] for k in ['protected','path_or_symbol_guard','issue_guard','plan_guard','reviewed'])==177
 assert totals['active']+totals['budget_abstain']+totals['no_partner']==totals['reviewed']
 assert totals['reviewed']*3==sum(counts[k] for k in ('off_card','nontyped','owner_unknown','outside_owner','pointer_overflow','malformed_op','malformed_object','both_observed','neither_observed','ambiguous_single','no_connected_visible_partner','eligible_guard','eligible_flow','eligible_handoff'))
 passed=totals['active']>=8 and len(repos)>=2 and all(diff[arm]>=4 for arm in CONTROLS)
 summary=dict(totals=totals,plans=counts,active_repos=len(repos),different={arm:diff[arm] for arm in (*CONTROLS,'nearest_edge','null')},different_repos={arm:len(changed_repos[arm]) for arm in (*CONTROLS,'nearest_edge','null')},gate=passed,nearest_stress=diff['nearest_edge']>=4,costs_reviewed=oldcost,costs_active=sumcost,conditional_inputs_only=needed,model_calls=0)
 return dict(summary=summary,traces=traces)
if __name__=='__main__':
 out=run()
 print(json.dumps(out,ensure_ascii=True,sort_keys=True,separators=(',',':')))
