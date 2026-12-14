"""Development labels only; no prediction repository may provide any label to its ranker."""
from bench import *
PROFILES=json.loads(Path('features_AA.json').read_text())
assert len(PROFILES)==187 and all(i not in SKIP and not is_prior(i) for i in PROFILES)
SIZE=10
def discover():
 p=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl'
 assert filehash(p)==json.loads(Path('digests.json').read_text())[str(p)]
 train={i for i in PROFILES if split(i)=='discovery'}
 assert len(train)==129
 marks={}
 for line in p.open(encoding='utf8'):
  i=re.match(r'^\s*\{\s*"iid"\s*:\s*"([^"]+)"',line)[1]
  if i not in train:continue
  record=json.loads(line);assert record['iid']==i
  gold=set(map(tuple,record['targets']));f=P194/(i+'.json.gz')
  lib=json.loads(gzip.decompress(f.read_bytes()))['library']
  labels={j for j,mask in PROFILES[i] if tuple(lib[j]['key']) in gold}
  marks[i]=labels
 assert set(marks)==train
 return marks
def fit(marks,repo):
 use=sorted(i for i,g in marks.items() if g and i.split('__')[0]!=repo)
 assert all(split(i)=='discovery' and i.split('__')[0]!=repo for i in use)
 N=len(use);assert N
 coef=[];population=[]
 for col in range(SIZE):
  a=b=0.0
  for i in use:
   rows=PROFILES[i];yes=marks[i]
   flag={j for j,m in rows if m&(1<<col)}
   a+=len(flag&yes)/len(yes);b+=len(flag)/len(rows)
  p=(a+.5)/(N+1);q=(b+.5)/(N+1);uniform=.5
  coef.append([math.log((1-p)/(1-q)),math.log(p/q)])
  population.append([math.log((1-p)/(1-uniform)),math.log(p/uniform)])
 return dict(issues=N,positives=sum(len(marks[i]) for i in use),coef=coef,uniform=population,
             train_digest=digest(compact(use)))
def train():
 marks=discover()
 rows={repo:fit(marks,repo) for repo in sorted({i.split('__')[0] for i in PROFILES})}
 Path('results/AA_fit.json').write_text(json.dumps(rows,sort_keys=True,indent=1)+'\n')
 return rows
