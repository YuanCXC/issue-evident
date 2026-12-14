"""Deliberately loose read-only envelope; not a replacement policy."""
from ar import *
def broad(i,p):
 stat=Counter()
 if not TRIG.search(p['issue']):return stat
 by=defaultdict(lambda:defaultdict(list));other=defaultdict(lambda:defaultdict(list));old=set(p['base'])
 for n,(f,q) in enumerate(p['base']):
  if safe(f) and q.count('.')==1:
   cl,name=q.split('.');by[f][cl].append((name,n))
 for j,(f,q) in enumerate(p['keys'][:len(p['bound'])]):
  if (f,q) not in old and f in by and q.count('.')==1:
   cl,name=q.split('.')
   if len(by[f][cl])>=2:other[f][cl].append((name,j))
 targets=set(other)
 if not targets:return stat
 for f,buf in files(i,p,targets):
  try:tree=ast.parse(buf.decode('utf-8'))
  except (UnicodeError,SyntaxError,ValueError,RecursionError):continue
  for cl in tree.body:
   if not isinstance(cl,ast.ClassDef) or cl.name not in other[f]:continue
   providers=defaultdict(set);scope=defaultdict(list)
   for v in cl.body:
    if isinstance(v,F):scope[v.name].append(v)
   for nm,seat in by[f][cl.name]:
    providers[nm].add(seat)
    for fn in scope[nm]:
     for z in ast.walk(fn):
      if isinstance(z,ast.Attribute) and isinstance(z.ctx,ast.Store) and isinstance(z.value,ast.Name) and z.value.id=='self':
       providers[z.attr].add(seat)
   for nm,j in other[f][cl.name]:
    vis={l for l,_ in lines(p['lib'][j])};hits=set();seen=set()
    for fn in scope[nm]:
     for z in ast.walk(fn):
      if not isinstance(z,ast.Attribute) or not isinstance(z.ctx,ast.Load):continue
      if not isinstance(z.value,ast.Name) or z.value.id!='self':continue
      if z.lineno in vis and z.end_lineno in vis:
       seen.add(z.attr)
       if z.attr in providers:hits.update(providers[z.attr])
    stat['candidate_rows']+=1
    stat['any_self_attr']+=int(len(seen)>0)
    stat['two_member_names']+=int(len(seen)>=2)
    stat['one_provider']+=int(len(hits)>=1)
    stat['two_providers']+=int(len(hits)>=2)
 return stat
def run():
 for f in ('AR-concept.sha256','probe.sha256','eligibility.sha256'):check_file(f)
 verify_files();d=Reader()
 indexed={r['id']:r['steps'] for r in map(json.loads,Path('results/eligibility.jl').read_text().splitlines())}
 assert indexed.keys()==SCOPE
 counts=Counter();cases=Counter()
 for i in sorted(d.ref):
  p=d.packet(i);t=broad(i,p);s=indexed[kh(i)]
  assert t['one_provider']>=s.get('at_least_one_visible',0)
  assert t['two_providers']>=s.get('two_visible_not_directional',0)
  counts.update(t);cases.update(k for k,v in t.items() if v)
 for k in ('candidate_rows','any_self_attr','two_member_names','one_provider','two_providers'):counts[k]+=0
 g=dict(n=len(indexed),counts=counts,cases={k:cases[k] for k in counts})
 Path('results/upper.json').write_text(json.dumps(g,indent=1,sort_keys=True)+'\n')
 print(g)
if __name__=='__main__':run()
