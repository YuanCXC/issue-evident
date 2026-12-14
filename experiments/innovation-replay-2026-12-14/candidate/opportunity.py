"""Read-only post-hoc opportunity audit. Never involved in choosing predictions.
The identical predict.cand code runs a second time, only emitting metadata at return.
Every replayed prediction must equal the sealed record before the labels are used.
"""
import sys, json, hashlib,itertools
from collections import Counter
from pathlib import Path
from predict import cand,split,read_input
from core import compact
from score import get
def main():
 d,bg=read_input()
 out=Path('results')
 pred=get(out/'predictions.jsonl')
 pools={}
 for i,iid in enumerate(sorted(pred)):
  def probe(f,event,arg):
   if f.f_code is cand.__code__ and event=='return':
    z=f.f_locals
    a=arg['A'];b=arg['B']
    pools[iid]=dict(
      zero_reachable=sorted(z.get('dist',{})),
      zero_meeting=sorted(k for k,t in z.get('meets',{}).items() if t),
      zero_choice=[k for k,*_ in a.get('choices',[])],
      siblings=[k for k in z.get('options',{})] if 'full' in b else [],
      siblings_raw=list(z.get('braw',{})))
  sys.setprofile(probe)
  try:r=cand(d,bg,iid)
  finally:sys.setprofile(None)
  assert json.loads(compact(r))==pred[iid]
  if (i+1)%50==0:print('trace',i+1,flush=True)
 labels=get(out/'scored.jsonl')
 output=[]
 for iid,info in pools.items():
  misses=set(map(tuple,labels[iid]['gold']))-set(map(tuple,labels[iid]['baseline']))
  event={k:len(misses&set(map(tuple,v))) for k,v in info.items()}
  output.append({'iid':iid,'split':split(iid),'hit_ceiling':event})
 (out/'opportunity.jsonl').write_text(''.join(compact(z)+'\n' for z in output))
 summary={}
 for g in ('all','non_design','discovery','audit','design'):
  rows=[a for a in output if g=='all' or g==a['split'] or g=='non_design' and a['split']!='design']
  totals={k:{'targets':sum(z['hit_ceiling'][k] for z in rows),'issues':sum(z['hit_ceiling'][k]>0 for z in rows)}for k in output[0]['hit_ceiling']}
  summary[g]=totals
  print(g,totals,flush=True)
 (out/'opportunity.json').write_text(json.dumps(summary,indent=2)+'\n')
if __name__=='__main__':main()

