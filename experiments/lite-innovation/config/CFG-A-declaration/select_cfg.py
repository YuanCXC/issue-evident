"""CFG-A. No lexical text, file names or labels enter the projected arm selector."""
from compare import *
def prepare(R,phase,X):
 C=load(R/'retrieval'/'cross.jl')
 out=[]
 for case in data(R,phase):
  i=case['iid'];r=X[i];assert len(case['rank'])==r['n']
  s={k:r[k] for k in ('active','arms','n','bm','pkg','alias','cli','reg')}
  s.update(rank=C[i]['main']['fields+P5'],repo=safealias(i.split('__')[0]))
  out.append(s)
 assert len(out)==len(X)
 return out
def pick(r):
 # Full, matched carrier-only control, registration only, ordinary normalized identifiers,
 # canonical public reads, strong source BM25 and first original 045 proposal.
 old=r['rank']
 assert len(old)==10 and len(set(old))==10
 names=['full','no_decl','declaration','name','no_alias','bm25','first']
 out={'base':old,'original':list(range(10))}
 for k,t in zip(names,[*r['arms'],r['bm'],0]):
  out[k]=([t]+[j for j in old if j!=t])[:10] if r['active'] else old
 return out
def lock(phase,rows):
 vals=list(map(pick,rows));profile={k:sum(bool(r[k]) for r in rows) for k in ('active','pkg','cli','reg','alias')}
 profile['divergent']=sum(p['full']!=p['no_decl'] for p in vals)
 eligible=profile['active']>=8 and profile['divergent']>=4
 assert eligible or phase=='audit'
 return dict(n=len(rows),eligible=eligible,opportunity=profile,features=rowhash(rows),decisions=rowhash(vals))
def go(mode,phase,R):
 prefix='cfg.'+phase+'.';x=prefix+'input.json';y=prefix+'labels.json';z=prefix+'seal.json';summary=prefix+'summary.json'
 if mode=='seal':
  rows=prepare(R,phase,json.loads(Path('../private/'+phase+'-cfg.local').read_text()))
  save_or_check(x,rows,False);save_or_check(z,lock(phase,rows),False);print(Path(z).read_text());return
 assert mode in ('score','verify')
 rows=json.loads(Path(x).read_text());save_or_check(z,lock(phase,rows),True)
 if mode=='score':
  labels=label_projection(R,phase,[r['iid'] for r in data(R,phase)])
  save_or_check(y,labels,False)
 else:labels=json.loads(Path(y).read_text())
 d=stats(rows,list(map(pick,rows)),labels)
 save_or_check(summary,d,mode=='verify');print(json.dumps(d,indent=1))
if __name__=='__main__':
 go(sys.argv[1],sys.argv[2],Path(sys.argv[3]) if len(sys.argv)>3 else None)
