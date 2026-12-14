"""Post-score existence check only. Sealed 3-seat shortlist, activation and budgets never change."""
from score import LABELS
from verify import *
def independent_deck(p,m,row,jgold):
 slots=row['seats'];table=p['table'];lib=p['lib']
 old=[render(lib[v],n) for n,v in enumerate(table)];oldcosts=[scalar(old[n],m) for n in slots]
 weights=dictionary(p,archived(p));before=evidence(old,weights)
 @functools.lru_cache(None)
 def own(pos,j,n):
  if len(lib[j]['source_lines'])<n:return None
  c=render(clip(lib[j],n),slots[pos])
  return c if fits(scalar(c,m),oldcosts[pos]) else None
 memo={}
 for u,v in itertools.combinations([j for j in row['offers'] if j!=jgold],2):
  for dim in itertools.permutations([u,v,jgold]):
   for a in range(2,min(8,oldcosts[0][0])+1):
    x=own(0,dim[0],a)
    if x is None:continue
    for b in range(2,min(8,oldcosts[1][0])+1):
     c=3*row['q']-a-b
     if not 2<=c<=min(8,oldcosts[2][0]):continue
     y=own(1,dim[1],b);z=own(2,dim[2],c)
     if y is None or z is None:continue
     deck=old.copy()
     for k,d in zip(slots,[x,y,z]):deck[k]=d
     after=evidence(deck,weights)
     if any(after[t]<before[t] for t in before):continue
     H,T=meter(m,p,deck)
     if T>row['tokens']:continue
     assert len(set((d['path'],d['qname']) for d in deck))==len(old)
     assert all(deck[k]==old[k] for k in range(len(old)) if k not in slots)
     assert sum(len(d['lines']) for d in [x,y,z])==3*row['q']
     return True
 return False
def main():
 verify_files();check_file('method.sha256');check_file('verify.sha256');check_file('score.sha256');check_file('results/prediction.sha256')
 assert filehash(LABELS)==DIGEST[str(LABELS)]
 score=json.loads(Path('results/summary.json').read_text())
 assert score['prediction']==filehash('results/decisions.jl')
 D=Reader();G=select(LABELS);S={x['id']:x for x in map(json.loads,Path('results/decisions.jl').read_text().splitlines())}
 c=Counter()
 for i in sorted(D.ref):
  t=S[kh(i)];p=D.packet(i);g=set(map(tuple,G[i]['targets']));orig=set(p['base']);c['D']+=len(orig&g)
  if not t['draw']:continue
  c['activated']+=1
  retired={p['base'][n] for n in t['seats']};c['mandatory_losses']+=len(g&retired)
  targets=[j for j in t['offers'] if p['keys'][j] in g-orig];c['omitted_in_offers']+=len(targets)
  assert len(targets)<=1
  for j in targets:
   assert independent_deck(p,D.m,t,j)
   c['no_sharing_reconstructable_under_same_rules']+=1
 c['matched_cap']=c['D']-c['mandatory_losses']+c['omitted_in_offers']
 h=score['aggregate']['development']['hits']
 assert c['matched_cap']==h['near']==h['interval']
 c['difference_to_original']=c['matched_cap']-c['D']
 result={'post_hoc_not_predictions':True,'scope':'same 177, activation, protected seats, shortlist and line budgets as AH','totals':dict(c)}
 Path('results/hindsight.json').write_text(json.dumps(result,sort_keys=True,indent=1)+'\n')
 print(dict(c))
if __name__=='__main__':main()
