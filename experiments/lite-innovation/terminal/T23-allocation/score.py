from choose import *
def score():
 for f,h in json.loads(Path('freeze.json').read_text()).items():assert sha(f)==h
 R=unpack('numeric.z64');X=unpack('offers.z64')
 assert sha('labels.jsonl')=='07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917'
 L=rows('labels.jsonl');assert len(R)==len(X)==len(L)==263 and all(r['iid']==x['iid']==l['iid']for r,x,l in zip(R,X,L))
 out={};paired=[]
 for mode in ('T21','D'):
  out[mode]={}
  for part,ids in scopes(R).items():
   P=run(R,X,mode,ids);by={}
   for arm,p in P.items():
    c=Counter();repos=defaultdict(Counter);forkrepos=set()
    for i in ids:
     r=R[i];v=p[i];t=P['full'][i];n=L[i]['n'];g=set(L[i]['gold']);hit=len(g&set(v))
     assert len(g)<=n
     a=sorted((set(t)-set(v))&g);b=sorted((set(v)-set(t))&g)
     rec=dict(issues=1,seats=len(v),hit=hit,targets=n,atleast=int(hit>0),complete=int(hit==n and n>0),multi=int(n>1 and hit==n),one=int(n==1 and hit==1),full_recovers=len(a),full_loses=len(b),full_win=int(len(a)>len(b)),full_loss=int(len(b)>len(a)),differ=int(set(t)!=set(v)))
     c.update(rec);repos[r['repo']].update(rec)
     if set(t)!=set(v):forkrepos.add(r['repo'])
     if a or b:paired.append(dict(mode=mode,part=part,against=arm,iid=r['iid'],gain=a,harm=b,size=[len(t),len(v)]))
    assert c['seats']==len(ids)*10
    assert all(u['seats']==u['issues']*10 for u in repos.values())
    c['differ_repos']=len(forkrepos)
    by[arm]=dict(c,by_repo=dict(repos)if part=='all'else {},sizes=dict(Counter(len(v)for v in p.values())))
   out[mode][part]=by
   print(mode,part,by['full']['targets'],by['full']['hit'],{k:(d['hit'],d['full_recovers'],d['full_loses'])for k,d in by.items()if k!='full'})
 assert out['T21']['all']['unchanged']['hit']==194 and out['D']['all']['unchanged']['hit']==184
 seal('results.json',dump(out)+'\n');pack('paired.z64',paired)
if __name__=='__main__':score()
