"""Verify all-task choices independent of evaluation data; retain hash lock."""
import sys,json,hashlib
from pathlib import Path
from bridge import read
def collect(folder,mask):
 rows={}
 for f in sorted(Path(folder).glob(mask)):
  items=read(f);assert not set(items)&set(rows)
  rows.update(items)
 return rows
def seal(source,check=None):
 X=collect('.','candidate-*.jl');S=read(Path(source)/'cases.jl');assert len(X)==len(S)==263 and X.keys()==S.keys()
 if check:
  docs=collect(check[0],'doc-*.jl');tests=collect(check[1],'pair-*.jl')
  assert docs.keys()==tests.keys()==X.keys()
 for i,x in X.items():
  p=S[i]['rank'];assert len(p)==len(set(p)) and len(p)<=50 and x['test_count']<=24 and x['doc_count']<=24
  for k in ('chain','lex'):
   v=x[k]
   assert all(len(set(v[t]))==len(v[t])<=x[t+'_count'] for t in ['doc','test'])
   assert (set(v['doc']) & set(v['test']))-set(p)==set(v['joint'])
   assert ((v['chosen']==v['joint'][0]) if v['joint'] else v['chosen']==None)
  if check:
   for arr,names in [(docs[i]['provider'],x['chain']['doc']),(docs[i]['literal'],x['lex']['doc']),(tests[i]['x'][2],x['chain']['test'])]:
    assert [q for q in p if q in names]==[q for q,w in zip(p,arr) if w[0]],i
 raw=''.join(json.dumps(X[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(X)).encode()
 Path('candidates.jl').write_bytes(raw)
 summary=dict(n=len(X),sha256=hashlib.sha256(raw).hexdigest(),capacity=1,selected={k:sum(bool(x[k]['chosen']) for x in X.values()) for k in ['chain','lex']})
 Path('sealed.json').write_text(json.dumps(summary,sort_keys=True,indent=2)+'\n')
 print(summary,'projected vector set checks',3*len(X) if check else 0)
if __name__=='__main__':seal(sys.argv[1],sys.argv[2:])
