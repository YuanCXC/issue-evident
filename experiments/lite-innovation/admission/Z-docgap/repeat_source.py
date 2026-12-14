"""Deterministic source re-extraction for one eligible example per repository, selected before accessing any labels."""
from bench import *
def test(label):
 if label=='Z':
  from predict_Z import run_row,decide,ARMS
 else:raise ValueError(label)
 verify('freeze_'+label+'.sha256')
 d=Data();s=readmap(DATA);qr=readmap(Path('results/'+label+'.jsonl'))
 groups=defaultdict(list)
 for i,row in qr.items():
  if len(row['arms']['full']['swaps'])==2:groups[row['repo']].append(i)
 chosen=sorted(min(keys,key=lambda i:digest('static-verify:'+i)) for keys in groups.values())
 out=[]
 for i in chosen:
  arms,meta=run_row(d,i,s[i],decide,ARMS)
  out.append([i,arms,meta])
 checked=[str(len(chosen)),digest(compact(out))]
 assert checked==Path('results/'+label+'_repeat.log').read_text().split()
 print(*checked)
 r=readmap(Path('results/'+label+'.jsonl'))
 for i,arms,meta in out:
  assert arms==r[i]['arms'] and meta==r[i]['meta']
 print('all within-repository deterministic re-extractions agree')
if __name__=='__main__':test(sys.argv[1])
