"""Exact prefix-abstention ablation from first-feasible frozen choices. No model, no ranking fitted."""
import hashlib
from audit_core import I,data,G,C,root,json,dump,keys,score,paired

def pick(q,arm,new):
 order=q["orders"][arm]; have=set(map(int,q[new]))
 assert sorted(list(have))==sorted(order[:len(have)])
 assert len(order)==len(set(order)) and have.issubset(set(order))
 a=q['arms'][arm]
 move=a['move']
 base=list(q['original'])
 assert len(base)==len(set(base))
 if move:
  j=move['slot']
  assert base[j]==move['old'] and move['new'] in order
  base[j]=move['new']
 assert a["table"]==base
 use=bool(move and move['new'] in have)
 return (a["table"] if use else q["original"]),use

def freeze():
 outputs=[]
 for i in I:
  q=data['exchange'][i]
  text,use=pick(q,'B','text_new')
  checked,accepted=pick(q,'C','checked_new')
  d=q['arms']['D']
  assert checked==d['table'] and accepted==bool(d['move'])
  assert q['orders']['D']==q['orders']['C'][:len(q['checked_new'])]
  assert len(text)==len(checked)==len(q['original'])
  assert len(set(text))==len(text)
  if use and text==checked:assert q['arms']['B']['sha256']==d['sha256']
  outputs.append(dict(iid=i,text_abstain=text,ast_abstain=checked,text_move=use,ast_move=accepted,
   table_difference=text!=checked,text_source='B' if use else '208'))
 return outputs

def main():
 outputs=freeze()
 f=root/'text_abstention.jsonl'
 f.write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in outputs))
 digest=hashlib.sha256(f.read_bytes()).hexdigest()
 # Gold intersections only, imported from stored 214 scores and checked against 159.
 arms={k:{} for k in ['208','B','C','text_abstain','D']}
 details=[]
 for r in outputs:
  i=r['iid'];x=data['candidates'][i]
  arms['208'][i]=keys(x['reference'])
  for k in ('B','C','D'):arms[k][i]=keys(x['covered'][k])
  arms['text_abstain'][i]=arms[r['text_source']][i]
  for k in arms: assert set(arms[k][i])<=G[i]
  assert set(arms['D'][i])==set(C[i])&G[i]
  if set(arms['D'][i])!=set(arms['text_abstain'][i]):details.append(i)
 s={k:score(v) for k,v in arms.items()}
 cmp=paired(arms['D'],arms['text_abstain'])
 # The previous object used observed target subsets rather than full candidate sets; fix member field explicitly.
 cmp.update(changed_members=sum(set(x['ast_abstain'])!=set(x['text_abstain']) for x in outputs),
 changed_members_scored=sum(set(x['ast_abstain'])!=set(x['text_abstain']) and bool(G[x['iid']]) for x in outputs))
 b=[x for x in outputs if x['text_move']]
 d=[x for x in outputs if x['ast_move']]
 stats={'outputs_sha256':digest,'roundtrip_C_to_D_equal':len(outputs),'candidate_metrics':s,
 'text_abstain_moves':len(b),'ast_abstain_moves':len(d),
 'neither':sum(not r['ast_move'] and not r['text_move'] for r in outputs),
 'text_only':sum(not r['ast_move'] and r['text_move'] for r in outputs),
 'ast_only':sum(r['ast_move'] and not r['text_move'] for r in outputs),
 'both':sum(r['ast_move'] and r['text_move'] for r in outputs),
 'different_tables':sum(r['table_difference'] for r in outputs),'D_vs_text_abstain':cmp,'different_target_iids':details}
 dump('control_results.json',stats)
 print(json.dumps(stats,indent=2))
if __name__=='__main__':main()
