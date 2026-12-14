"""Post-hoc whole-table switch matched to AC.other_default. No deployment or inference."""
from verify import load,HERE,Path,argparse,sha,json,re,EXPOSED
def diagnostic(ref,raw=None):
 R,G,A,Z,total=load(ref)
 x=A['AC.other_default'];a=A['AA.full'];p=A['AC.prior_top']
 # The two submitted action signatures differ in exactly the 59 activated cases.
 gate={i for i in R if x[i]!=a[i]}
 assert len(gate)==59
 if raw:
  f=Path(raw)
  assert sha(f.read_bytes())==json.loads((HERE/'freeze.json').read_text())['inputs']['AC']
  checked=set()
  for b in open(f,'rb'):
   m=re.search(br'"iid"\s*:\s*"([a-zA-Z0-9._-]+)"',b)
   if not m or m[1].decode() not in R:continue
   i=m[1].decode();r=json.loads(b);meta=r['meta']
   assert bool(meta['eligible']and meta['disagree'])==(i in gate)
   assert Z[i,p[i]]['prompt']==r['arms']['prior_top']['hash']
   assert Z[i,a[i]]['prompt']==r['arms']['AA']['hash']
   assert Z[i,x[i]]['prompt']==r['arms']['other_default']['hash']
   assert i not in checked;checked.add(i)
  assert checked==R.keys()
 y={i:p[i]if i in gate else a[i]for i in R}
 def tab(ids):
  c=dict(n=len(ids),targets=sum(len(G[i]['targets'])for i in ids),gate=len(gate.intersection(ids)),forks=0,exact=0,fixed=0,need=0,lo=0,hi=0,left=0,right=0,gain=0,loss=0)
  for i in ids:
   f=Z[i,x[i]];b=Z[i,y[i]]
   c['left']+=len(f['seen']);c['right']+=len(b['seen']);c['gain']+=len(f['seen']-b['seen']);c['loss']+=len(b['seen']-f['seen'])
   if x[i]==y[i]:continue
   c['forks']+=1;c['lo']+=f['min']-b['max'];c['hi']+=f['max']-b['min']
   for z in [f,b]:c['exact'if z['hit']is not None else ('fixed'if z['min']==z['max']else 'need')]+=1
  return c
 return dict(all=tab(list(R)),internal=tab([i for i in R if R[i]['split']=='audit']),transfer=tab([i for i in R if R[i]['secondary']=='transfer']),stricter=tab([i for i in R if i.split('__')[-1]not in EXPOSED]))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('intake',type=Path,nargs='?',default=HERE.parent/'T10-intake');p.add_argument('--raw',type=Path)
 a=p.parse_args();o=diagnostic(a.intake,a.raw);b=(json.dumps(o,sort_keys=True,indent=2)+'\n').encode();f=HERE/'contrast.json'
 if not f.exists():f.write_bytes(b)
 assert f.read_bytes()==b
 print(o)
