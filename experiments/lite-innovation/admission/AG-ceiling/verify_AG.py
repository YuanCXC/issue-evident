"""Verify the aggregate bound using independent card construction and the frozen AE eligibility functions."""
from predict_AE import *
def construction(i,k,u):
 path,name=k
 root=A/(i+'.tgz');assert filehash(root)==SHA[i]
 with tarfile.open(root,'r:gz') as z:
  for info in z:
   top,_,p=info.name.partition('/')
   if p!=path or not info.isfile():continue
   assert top.endswith('-'+MAN[i][1]) and p.endswith('.py') and not p.startswith('/') and '..' not in p.split('/') and info.size<=3000000
   text=z.extractfile(info).read().decode('utf-8','replace');break
  else:raise ValueError('Not in pre-fix archive')
 definition=[]
 def visit(node,prefix):
  if type(node) in (ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef):
   prefix+=node.name
   if prefix==name and type(node)!=ast.ClassDef:definition.append(node)
   prefix+='.'
  for child in ast.iter_child_nodes(node):visit(child,prefix)
 visit(ast.parse(text),'')
 assert len(definition)==1
 f=definition[0];start=f.lineno;end=min(f.end_lineno,start+7)
 taken={n:line for n,line in enumerate(text.splitlines(),1) if start<=n<=end and line.strip()}
 body='\n'.join(f'{t}: {v}' for t,v in taken.items())
 return dict(text=u['donor']['id']+' '+'::'.join(k)+'\n'+body+'\n\n',source_lines=list(taken),key=list(k))
def sub(i,targets,u,s,d,inv):
 p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()))
 O=targets-set(map(tuple,p['bound']))
 c=Counter(missing=len(O),universe=0,wide_lines=0,wide_tokens=0,prompt=0,S_net_ceiling=0,wide_net_ceiling=0,joint_no_loss_cases=0)
 if not O:return c
 data=(inv/(i+'.bin')).read_bytes();assert hashlib.sha256(data).hexdigest()==u['inventory']
 hs={data[j:j+16].hex() for j in range(0,len(data),17)};assert len(hs)==u['outside']
 found=[k for k in O if digest(json.dumps(list(k),separators=(',',':')))[:32] in hs]
 c['universe']=len(found)
 if not found or not u['donor']:return c
 x=Context(d,i);chosen=s.get('methods',{}).get('S',{}).get('arms',{})
 if chosen:assert x.active and reseat(x) and x.seat==s['seat']
 old=tuple(u['donor']['key'])
 B=set(map(tuple,p['bound']));exact_wide={len(B&targets)}
 S=set(x.base);exact_shown=set();both=set()
 if chosen:
  S.remove(x.base[x.seat]);S.add(tuple(chosen['full']['key']))
 exact_shown.add(len(S&targets));both.add(len(S&targets))
 for k in found:
  card=construction(i,k,u)
  if len(card['source_lines'])>u['donor']['lines']:continue
  c['wide_lines']+=1
  if d.m.count(card['text'])>u['donor']['tokens']:continue
  c['wide_tokens']+=1
  W=(B-{old})|{k};assert len(W)==len(B);exact_wide.add(len(W&targets))
  if not chosen:continue
  stage,_=reason_for_slot(x,s,card,old,{name:chosen[name] for name in ('full','interval','lex')})
  if stage!='fit':continue
  meta=record(d,i,x.p,s,None,card)
  if meta['tokens']>s['cost']:continue
  c['prompt']+=1
  V=(set(x.base)-{x.base[x.seat]})|{k};assert len(V)==len(S)
  exact_shown.add(len(V&targets))
  if old not in targets and (S&targets)<=(V&targets):both.add(len(V&targets))
 c['S_net_ceiling']=max(exact_shown)-len(S&targets)
 c['wide_net_ceiling']=max(exact_wide)-len(B&targets)
 c['joint_no_loss_cases']=max(both)-len(S&targets)
 return c
def main():
 verify('freeze_AG.sha256');u=Path(os.environ.get('AG_UPSTREAM','decisions.jl'));iv=Path(os.environ.get('AG_INVENTORY',u.parent/'inventory'))
 assert filehash(u)==Path('upstream_AG.sha256').read_text().strip()
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)] and filehash(DATA)==PREV
 D=Data();G=readmap(lab);U=readmap(u);S=readmap(DATA)
 assert U.keys()==SCOPE.keys()
 reports=json.loads(Path('results/AG.json').read_text())
 rows={i:sub(i,set(map(tuple,G[i]['targets'])),U[i],S[i],D,iv) for i in sorted(U)}
 for group in ('all','discovery','audit'):
  out=Counter()
  for i,v in rows.items():
   if group=='all' or SCOPE[i]==group:out.update(v)
  assert out=={k:reports[group][k] for k in out}
  print(group,dict(out))
if __name__=='__main__':main()
