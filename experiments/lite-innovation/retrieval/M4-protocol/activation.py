"""Input-only M4 diagnostic: how many explicit class/protocol bindings were already in the historical 15?"""
from semantic import *
def diagnose(src,packets):
 D=load(src/'cases.jl');assert len(D)==263
 n=Counter(total=len(D))
 for i,r in D.items():
  pkt=json.load(gzip.open(packets/(i+'.json.gz')));assert pkt['iid']==i and pkt['snapshot_id']==r['snapshot_id']
  q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue']
  direct,classes,ops=example(q)
  n['op_detected']+=bool(ops);n['constructor_detected']+=bool(classes);n['both']+=bool(ops and classes)
  if not direct:continue
  n['receiver_bound']+=1
  old=set(r['rank'][:10]+r['extra']);present=set();provided=set()
  with tarfile.open(src/(i+'.tgz'),'r:gz') as z:
   for f in z:
    prefix,_,p=f.name.partition('/');assert prefix.endswith('-'+r['commit']) and '..' not in p.split('/') and not p.startswith('/')
    if p not in old or not f.isfile() or f.size>3000000 or reject(p):continue
    try:tree=ast.parse(z.extractfile(f).read().decode('utf8',errors='replace'))
    except (SyntaxError,ValueError,RecursionError):continue
    for v in ast.walk(tree):
     if isinstance(v,ast.ClassDef):
      present.add(v.name)
      provided.update((v.name,k.name) for k in v.body if isinstance(k,(ast.FunctionDef,ast.AsyncFunctionDef)))
  n['any_bound_class_in_old']+=any(c in present for c,m in direct)
  n['any_bound_pair_in_old']+=bool(direct&provided)
 return dict(n)
if __name__=='__main__':print(json.dumps(diagnose(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
