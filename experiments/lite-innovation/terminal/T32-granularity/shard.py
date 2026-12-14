"""Produce only discovery training tuples: benefit and ordinary function-loss flags."""
from observe import *
def labels(C,learn,truth,out):
 R=cohort(C);dev={i for i,v in R.items()if v['split']=='discovery'};assert len(dev)==177
 G=checked_rows(truth,'5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c',dev)
 F=checked_rows(learn,'b321857deaa926c79562ace96ecbec5db7fca873b4cb84ba26114db18aed290d',dev)
 X={r['id']:r for r in get('observed.b64')};L=collections.defaultdict(dict)
 for i in sorted(dev,key=aid):
  r=X[aid(i)];assert r['dev']
  targets=set(G[i]['targets']);f=filehash(i,F[i]['file'])
  L[r['repo']][aid(i)]=[int(not targets and f in r['files']['fallback']),int(bool(targets.intersection(r['d'])))]
 out.mkdir(exist_ok=True)
 assert len(L)==12
 for repo,d in L.items():store(str(out/(repo+'.json')),d)
if __name__=='__main__':
 import sys
 labels(*map(Path,sys.argv[1:5]))
