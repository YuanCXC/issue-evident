from semantic import load
from pathlib import Path
from collections import Counter
import json,sys,math,hashlib
def sha(raw):return hashlib.sha256(raw).hexdigest()
def sign(a,b):
 n=a+b;return min(1.,2*sum(math.comb(n,k) for k in range(min(a,b)+1))/2**n)
def alias(i):return sha(('Lite-M:'+i).encode())[:12]
def derive(R):
 cases=load(R/'cross.jl');P=load(R/'pool.jl');A=load(R/'imports.jl')
 return {i:{'rank':P[i]['files'],'split':P[i]['split'],'extra':A[i]['extra']} for i in cases}
def seal(R):
 for line in Path('lock.sha256').read_text().splitlines():
  d,f=line.split();assert d==sha(Path(f).read_bytes())
 meta=derive(R);rows={}
 for p in sorted(Path('.').glob('stage-*.jl')):
  for x in map(json.loads,p.read_text().splitlines()):
   i=x['iid'];assert i not in rows;rows[i]=x
 assert rows.keys()==meta.keys() and len(rows)==263
 for i,x in rows.items():
  old=meta[i]['rank'][:10]+meta[i]['extra'];assert len(old)==len(set(old))==15
  for m in ('M3','M4'):
   n=x[m]['n'];assert n in {0,1}
   assert len(x[m]['arms'])==5
   for choice in x[m]['arms'].values():
    assert len(set(choice))==len(choice)==n and not set(choice)&set(old)
 raw=''.join(json.dumps(rows[i],sort_keys=True,separators=(',',':'))+'\n' for i in sorted(rows)).encode()
 Path('decisions.jl').write_bytes(raw)
 stats={'pred_sha256':sha(raw),'rows':len(rows),'source_file_occurrences':sum(x['npy'] for x in rows.values())}
 for m,k in [('M3','scope'),('M4','receivers')]:
  a=[i for i,v in rows.items() if v[m]['n']]
  diff=[i for i in a if rows[i][m]['arms']['full']!=rows[i][m]['arms']['minus']]
  groups=Counter(meta[i]['split'] for i in diff)
  stats[m]=dict(actionable_input=sum(r[k]>0 for r in rows.values()),active=len(a),different=len(diff),groups=dict(groups),informative=len(a)>=8 and len(diff)>=4 and len(groups)==2)
 Path('sealed.json').write_text(json.dumps(stats,sort_keys=True)+'\n')
 print(stats)
def score(R,m):
 lock=json.loads(Path('sealed.json').read_text())
 raw=Path('decisions.jl').read_bytes();assert sha(raw)==lock['pred_sha256']
 rows=load('decisions.jl');Y=load(R/'truth.jl');meta=derive(R)
 assert rows.keys()==meta.keys() and len(rows)==263
 methods=['original','full','minus','alt','bm25','rank'];out={};private=[]
 ids=sorted(rows)
 for i in ids:
  v=rows[i][m];k=v['n'];old=meta[i]['rank'][:10]+meta[i]['extra'];f=Y[i]['file']
  windows={'original':old,**{a:old[:15-k]+b for a,b in v['arms'].items()}}
  assert all(len(w)==len(set(w))==15 for w in windows.values())
  row=dict(iid=i,repo=i.split('__')[0],split=meta[i]['split'],seats=k,outside=f not in meta[i]['rank'],hit={a:f in w for a,w in windows.items()},different={a:set(w)!=set(windows['full']) for a,w in windows.items()},novel={a:len(set(w)-set(old)-set(meta[i]['rank'])) for a,w in windows.items()})
  out[i]=row;private.append(row)
 Path(m+'-case.jl').write_text(''.join(json.dumps(r,sort_keys=True)+'\n' for r in private))
 def block(ids):
  H={a:{i for i in ids if out[i]['hit'][a]} for a in methods};outside={i for i in ids if out[i]['outside']};pairs={}
  for c in [a for a in methods if a!='full']:
   g=sorted(H['full']-H[c]);l=sorted(H[c]-H['full'])
   pairs[c]=dict(gain=len(g),loss=len(l),p=sign(len(g),len(l)),different_sets=sum(out[i]['different'][c] for i in ids),wins=[alias(i) for i in g],losses=[alias(i) for i in l])
  return dict(n=len(ids),outside_count=len(outside),triggered=sum(out[i]['seats']>0 for i in ids),seats=sum(out[i]['seats'] for i in ids),seats_beyond50={k:sum(out[i]['novel'][k] for i in ids) for k in methods},outside_hits={k:len(v&outside) for k,v in H.items()},hit15={k:len(v) for k,v in H.items()},full_vs=pairs)
 results={'lock':lock,'all':block(ids)}
 for group in ('discovery','audit'):results[group]=block([i for i in ids if out[i]['split']==group])
 byrepo={}
 for r in sorted({v['repo'] for v in out.values()}):
  a=[i for i in ids if out[i]['repo']!=r];byrepo[r]=dict(n=len(a),hits=block(a)['hit15'])
 results['delete_repo']=byrepo
 results['screen']=lock[m]['informative'] and all(results[g]['hit15']['full']>max(n for k,n in results[g]['hit15'].items() if k!='full') for g in ('discovery','audit'))
 results['screen']=results['screen'] and all(v['hits']['full']>=max(v['hits'].values()) for v in byrepo.values())
 Path(m+'-summary.json').write_text(json.dumps(results,sort_keys=True,indent=2)+'\n')
 for group in ('discovery','audit','all'):
  a=results[group];print(group,a['triggered'],a['seats'],a['hit15'],a['outside_hits'])
 for c in ('original','minus','alt','bm25','rank'):
  print(c,'gain',[v['iid'] for v in private if v['hit']['full'] and not v['hit'][c]],'loss',[v['iid'] for v in private if not v['hit']['full'] and v['hit'][c]])
 print('screen',results['screen'])
if __name__=='__main__':
 if sys.argv[1]=='seal':seal(Path(sys.argv[2]))
 else:
  assert sys.argv[1] in ('M3','M4')
  score(Path(sys.argv[2]),sys.argv[1])
