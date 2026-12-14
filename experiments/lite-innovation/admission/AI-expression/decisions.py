"""Sealed integer evidence plus exact rendering of all proposals, before scores."""
from common import *
ENDS=('full','whole','shape','forward','reverse')
BASIC=('near','interval','lex','same','order')
NAMES=(*ENDS,*BASIC,*('paired_'+n for n in BASIC))
def oriented(v,mode):
 body,index,shared,diff,left,right,all_words=v
 if mode=='full':return left if left>0 and right==0 else None
 if mode=='whole':return all_words if all_words>0 else None
 if mode=='forward':return left if left>0 else None
 if mode=='reverse':return right if right>0 and left==0 else None
 assert mode=='shape';return 0
def judgement(c,mode):
 j,near,inter,lex,same,pairs=c;support=[]
 for r in pairs:
  k=oriented(r,mode)
  if k is not None:support.append((k,r[2],-r[3],-r[1]))
 if not support:return None
 e,s,d,ref=max(support)
 return (e,len({v[3] for v in support}),s,d,ref,lex,-near,-j)
def basic(c,mode):
 j,near,inter,lex,same,pairs=c
 first={'near':-near,'interval':-inter,'lex':lex,'same':same,'order':-j}[mode]
 return (first,lex,-j)
def choose(cs):
 eligible={c[0] for c in cs};paired={c[0] for c in cs if c[-1]}
 scores={n:{c[0]:v for c in cs if (v:=judgement(c,n)) is not None} for n in ENDS}
 positive=set(scores['full'])
 if not positive or len(paired)<2:return None
 out={}
 for rule,s in scores.items():
  q=s if s else scores['shape']
  out[rule]=max(q,key=q.get)
 for rule in BASIC:
  for use_pair in (False,True):
   allowed=paired if use_pair else eligible
   out[('paired_' if use_pair else '')+rule]=max((c for c in cs if c[0] in allowed),key=lambda c:basic(c,rule))[0]
 return out,dict(positive=sorted(positive),paired=sorted(paired),ordinary=sorted(eligible))
def render_one(p,m,n,j):
 t=p['table'].copy();t[n]=j
 assert j<len(p['bound']) and p['keys'][j] not in p['base'] and not locked(p,n)
 assert len(set(p['keys'][b] for b in t))==len(t)
 h,cost=m.meter(p['iid'],p['issue'],p['lib'],t)
 units=scalar(render(p['lib'][j],n),m)
 return dict(j=j,sha=h,cost=cost,units=units)
def main():
 verify_files();check_file('extract.sha256');check_file('design_AI.sha256')
 h=filehash('results/support.jl');assert h==Path('support.sha256').read_text().strip()
 C={r['id']:r for r in map(json.loads,Path('results/support.jl').read_text().splitlines())}
 assert C.keys()==SCOPE
 d=Reader();rows=[];stats=Counter()
 for i in sorted(d.ref):
  p=d.packet(i);m=d.m;a=C[kh(i)];slot=a['slot'];assert (a['hash'],a['tokens'])==(p['sha'],p['estimate'])
  ref=ref_S(p,m);action=choose(a['candidates'])
  row=dict(id=kh(i),snapshot=digest(p['snapshot_id']),ref=ref,sha=p['sha'],cost=p['estimate'],n=len(p['table']),draw={})
  if action is not None:
   selected,pools=action;caps=a['caps']
   assert list(scalar(render(p['lib'][p['table'][slot]],slot),m))==caps
   outcomes={j:render_one(p,m,slot,j) for j in set(selected.values())}
   assert all(fits(v['units'],caps) for v in outcomes.values())
   if any(v['cost']>p['estimate'] for v in outcomes.values()):stats['failed_prompt']+=1
   else:
    row.update(slot=slot,draw={name:outcomes[selected[name]] for name in NAMES},pools=pools,caps=caps)
    stats['active']+=1
    for nm in pools:stats[nm]+=len(pools[nm])
    for name in NAMES:stats['different_'+name]+=int(selected[name]!=selected['full'])
  rows.append(row)
 dst=Path('results/decisions.jl');dst.write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows))
 Path('results/prediction.sha256').write_text(filehash(dst)+'  '+str(dst)+'\n')
 Path('results/forecast.json').write_text(json.dumps(dict(prediction=filehash(dst),design=filehash('design_AI.sha256'),support=h,metrics=dict(stats)),sort_keys=True,indent=1)+'\n')
 print(filehash(dst),dict(stats))
if __name__=='__main__':main()
