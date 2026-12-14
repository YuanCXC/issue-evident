"""Recheck static binding using symbolic Signature.bind; no callable is built or invoked."""
from am import *
import inspect
def signature_probe(fn,ctor,n,kw):
 P=inspect.Parameter;a=fn.args
 pos=[x.arg for x in a.posonlyargs+a.args];ko=[x.arg for x in a.kwonlyargs]
 if len(set(pos+ko))!=len(pos+ko) or len(set(kw))!=len(kw):return
 if ctor and (not pos or pos[0]!='self'):return
 kinds=[P.POSITIONAL_ONLY]*len(a.posonlyargs)+[P.POSITIONAL_OR_KEYWORD]*len(a.args)+[P.KEYWORD_ONLY]*len(ko)
 ds=[None]*(len(pos)-len(a.defaults))+a.defaults+a.kw_defaults
 pars=[P(name,k,default=P.empty if literal_node is None else literal_node) for name,k,literal_node in zip(pos+ko,kinds,ds)]
 # Reject unknown or surplus values even for variadic signatures: no dynamic inference.
 try:b=inspect.Signature(pars).bind(*([object()]*(n+int(ctor))),**{k:object() for k in kw})
 except TypeError:return
 return {p.name:p.default.value for p in pars if p.name not in b.arguments and isinstance(p.default,ast.Constant) and (p.default.value is None or type(p.default.value) is bool)}
def run():
 for f in ['AM-concept.sha256','probe.sha256','eligibility.sha256']:check_file(f)
 verify_files()
 d=Reader();rmap={q['id']:q for q in map(json.loads,Path('results/eligibility.jl').read_text().splitlines())}
 assert rmap.keys()==SCOPE
 tally=Counter()
 for i in sorted(d.ref):
  p=d.packet(i);row=rmap[kh(i)]
  commands=calls(p['issue']);old=set(p['base'])
  assert len(commands)==row['syntax'] and sum(bool(c[1]) for c in commands)==row['imports']
  sub,paths=signatures(p,{s[1][-1] if s[1] else s[0] for s in commands})
  db=resolve(i,p,sorted({j for L in sub.values() for j in L})) if sub else {}
  counts=defaultdict(set)
  for raw,path,n,kw in commands:
   for j in sub[path[-1] if path else raw]:
    exact=bool(path and paths[path]==[j])
    def add(tag):
     for pre in ['wide']+(['strict'] if exact else []):
      counts[pre+'_'+tag].add(j)
      if p['keys'][j] not in old:counts[pre+'_outside_'+tag].add(j)
    add('same_name')
    if j not in db:continue
    add('source')
    fn,ctor,vis=db[j];a=signature_probe(fn,ctor,n,kw);b=omitted(fn,ctor,n,kw)
    assert a==b;tally['checked_shape_definition_pairs']+=1
    if a is None:continue
    add('bind')
    if not a:continue
    add('omission')
    if branch(fn,a):add('first_guard')
  assert {k:len(v) for k,v in counts.items()}==row['hit']
  assert not counts.get('strict_outside_same_name') and not counts.get('wide_outside_first_guard')
  tally['issues']+=1
 out=dict(tally)
 Path('results/verification.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print(out)
if __name__=='__main__':run()
