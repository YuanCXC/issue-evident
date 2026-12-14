import hashlib,json,sys,tarfile
from pathlib import Path
from bridge import read,cache,extract
from pairs import make
def probe(front,src,packets):
 p=read(front/'pool.jl');base=read(front/'cross.jl');Y=read(front/'truth.jl');q=read(src/'cases.jl')
 ids=[i for i in base if Y[i]['file'] not in p[i]['files']];assert len(base)==263 and len(ids)==13
 agg=dict(n=len(base),coverage10=sum(Y[i]['file'] in p[i]['files'][:10] for i in base),coverage50=len(base)-len(ids),outside=len(ids))
 rows=[]
 for i in ids:
  archive=src/(i+'.tgz');packet=packets/(i+'.json.gz');r={k:q[i][k] for k in ('iid','commit','snapshot_id')}
  with tarfile.open(archive,'r:gz') as tar:
   paths=sorted({v.name.partition('/')[2] for v in tar if v.isfile() and v.name.endswith('.py')})
  r['rank']=paths
  cache.clear();d=extract(r,archive,packet);cache.clear();t=make(r,archive,packet);cache.clear()
  obs={name:[paths[k] for k,v in enumerate(values) if v[0]] for name,values in [('doc_provider',d['provider']),('doc_exposed',d['module']),('doc_masked',d['masked']),('test_single',t['x'][0]),('test_pair',t['x'][1]),('test_conditional',t['x'][2])]}
  rows.append(dict(iid=i,paths=obs))
  print(len(rows),flush=True)
 raw=''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows)
 Path('outside.jl').write_text(raw);agg['digest']=hashlib.sha256(raw.encode()).hexdigest()
 for k in rows[0]['paths']:agg[k]=sum(Y[r['iid']]['file'] in r['paths'][k] for r in rows)
 for label,s in [('conjunction',all),('union',any)]:
  agg[label]=sum(s(Y[r['iid']]['file'] in r['paths'][k] for k in ('doc_provider','test_conditional')) for r in rows)
 print(agg);Path('opportunity-summary.json').write_text(json.dumps(agg,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':probe(*map(Path,sys.argv[1:]))
