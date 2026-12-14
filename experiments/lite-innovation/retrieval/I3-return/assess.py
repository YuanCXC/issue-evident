"""Only after prediction files are locked, score identity coverage, not reranked or generated answers."""
from upstream import *
def masked(i):return sha(('Lite-I:'+i).encode())[:12]
def read_truth(G):
 b=G.read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()=='0436267d090be06c16441c8138d9d722a07079d2'
 return {x['iid']:x for x in map(json.loads,b.splitlines())}
def assess(m,R,A,P,G):
 freeze();H=json.load(open('sealed.json'));assert H['digest']==sha(Path('decisions.jl').read_bytes())
 L=load(R/'pool.jl');M=load(A/'cases.jl');Y=read_truth(G);X=load('decisions.jl')
 assert X.keys()==M.keys()==load(R/'cross.jl').keys() and len(X)==263
 Z={};used=set();unique=[]
 for i,r in sorted(X.items()):
  assert Y[i]['snapshot_id']==M[i]['snapshot_id']==r['snapshot_id']
  u=(M[i]['repo'],M[i]['commit'])
  if u not in used:used.add(u);unique.append(i)
  pkt=json.load(gzip.open(P/(i+'.json.gz')));B=set(map(tuple,pkt['bound']));g=set(map(tuple,Y[i]['targets']))
  a=r[m]['arms'];slot=r['donor'];active=a['full'] is not None
  sets={'original':B&g};diff={'original':active}
  for label,c in a.items():
   if c is not None:
    old=tuple(slot['key']);new=tuple(c['key']);assert old in B and new not in B
    B2=(B-{old})|{new};assert len(B2)==len(B)
   else:B2=B
   sets[label]=B2&g;diff[label]=c!=a['full']
  missing=set(map(keyhash,g-B));orig=sets['original']
  data=(Path('inventory')/(i+'.bin')).read_bytes();assert len(data)==17*r['outside'] and sha(data)==r['inventory']
  short={bytes.fromhex(x[:32]) for x in missing}
  found=[data[j+16] for j in range(0,len(data),17) if data[j:j+16] in short]
  assert len(found)<=len(short)
  Z[i]=dict(out=len(missing),wide=len(found),line=sum(n%2 for n in found),either=sum(n>=2 for n in found),co=sum(n>=4 for n in found),iid=i,split=L[i]['split'],active=active,targets=len(g),raw=len(missing&set(r[m]['raw'])),fitting=len(missing&set(r[m]['fit'])),hit={b:len(v) for b,v in sets.items()},pair={b:[len(sets['full']-v),len(v-sets['full'])] for b,v in sets.items()},change={b:[len(v-orig),len(orig-v)] for b,v in sets.items()},diff=diff)
 def block(ids):
  h={b:sum(Z[i]['hit'][b] for i in ids) for b in next(iter(Z.values()))['hit']}
  p={};edits={}
  for b in h:
   for tag,ans in [('pair',p),('change',edits)]:
    d={i:Z[i][tag][b] for i in ids};gain=sum(v[0] for v in d.values());loss=sum(v[1] for v in d.values());w={i for i,(a,c) in d.items() if a>c};l={i for i,(a,c) in d.items() if a<c}
    n=len(w)+len(l);prob=min(1.,2*sum(math.comb(n,j) for j in range(min(len(w),len(l))+1))/2**n)
    ans[b]=dict(gain=gain,loss=loss,wins=sorted(map(masked,w)),losses=sorted(map(masked,l)),equal_trade=sum(v==[1,1] for v in d.values()),p=prob)
   p[b]['different']=sum(Z[i]['diff'][b] for i in ids)
  return dict(n=len(ids),hits=h,pairs=p,versus_original=edits,**{k:sum(Z[i][k] for i in ids) for k in ('active','targets','out','wide','line','either','co','raw','fitting')})
 out=dict(lock=H,all=block(list(Z)),distinct_roots=block(unique));assert out['all']['hits']['original']==253 and out['all']['targets']==276
 for s in ('discovery','audit'):out[s]=block([i for i,r in Z.items() if r['split']==s])
 out['drop']=[block([i for i in X if M[i]['repo']!=repo])['hits'] for repo in sorted({r['repo'] for r in M.values()})]
 out['screen']=H[m]['informative'] and all(all(out[s]['hits']['full']>v for b,v in out[s]['hits'].items() if b!='full') for s in ('discovery','audit')) and all(h['full']==max(h.values()) for h in out['drop'])
 Path(m+'-summary.json').write_text(json.dumps(out,sort_keys=True,indent=2)+'\n')
 Path(m+'-case.jl').write_text(''.join(json.dumps(z,sort_keys=True)+'\n' for z in Z.values()))
 for s in ('all','discovery','audit','distinct_roots'):
  t=out[s];print(s,t['n'],t['targets'],t['active'],t['hits'],'inventory',*[t[k] for k in ('out','wide','line','either','co','raw','fitting')])
 for b,v in out['all']['pairs'].items():
  d=[h['full']-h[b] for h in out['drop']];print('vs',b,v['different'],v['gain'],v['loss'],min(d),max(d),v['p'])
 print('screen',out['screen'])
if __name__=='__main__':
 assert sys.argv[1] in ('I3',)
 assess(sys.argv[1],*map(Path,sys.argv[2:]))
