"""Separate wide-pool, presented-table and actually cached terminal ledgers. Run ONLY after sealing predictions."""
from relay_source import *
from evaluate import sign
T10=Path(os.environ.get('AE_T10','T10-intake'))
def overlap(rows,key,a,b):
 gain=lost=wins=losses=different=0
 for r in rows:
  q=r[key][a];u=r[key][b]
  gain+=len(q-u);lost+=len(u-q);wins+=int(len(q)>len(u));losses+=int(len(q)<len(u));different+=int(q!=u)
 return dict(added=gain,lost=lost,wins=wins,losses=losses,p=sign(wins,losses),net=gain-lost,different_targets=different)
def exact_gap(rows,a,b):
 c=Counter();floor=ceil=0
 for r in rows:
  if r['arms'][a]['hash']==r['arms'][b]['hash']:continue
  c['changed_pair']+=1
  for name,weight in ((a,1),(b,-1)):
   lo,hi=r['range'][name]
   if r['known'][name] is None:
    c['unanswered_prompts']+=1;c['missing_nonconstant']+=int(lo!=hi)
   else:c['actual_historical']+=1
   floor+=lo if weight>0 else -hi;ceil+=hi if weight>0 else -lo
 return dict(counts=dict(c),min_gap=floor,max_gap=ceil)
def load_scoring():
 path=Path('results/AE.jsonl');assert filehash(path)==Path('results/AE.sha256').read_text().split()[0]
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 assert filehash(T10/'reference.jsonl')=='2bc0e910813ca835160e89cf9aa8849f82ee7c0c2dd80d852ca8cda6d928ce23'
 assert filehash(T10/'history.jsonl')=='42bf2406ada445de7309361a2a0004c68feb0906b473e6ef6a49991f665eb992'
 R=readmap(path);G=readmap(lab);ref=readmap(T10/'reference.jsonl');hist=readmap(T10/'history.jsonl')
 assert R.keys()==SCOPE.keys()==ref.keys()==hist.keys()
 for i,r in R.items():
  p=json.loads(gzip.decompress((P194/(i+'.json.gz')).read_bytes()))
  gold={sid(i,k) for k in G[i]['targets']};b={sid(i,k) for k in p['bound']}
  assert r['snapshot']==p['snapshot_id']==ref[i]['snapshot_id']
  r['gold']=gold;r['wide']={'194':b&gold};r['shown']={};r['known']={};r['range']={};r['delta']={}
  for name,e in r['evidence'].items():
   incoming=e['incoming']
   if incoming is None:r['wide'][name]=r['wide']['194']
   else:
    assert r['donor'] in b and incoming not in b
    r['wide'][name]=((b-{r['donor']})|{incoming})&gold
  outputs={}
  for stage,h,ordered,positions in hist[i]['known']:
   assert len(set(positions))==len(positions)==10
   if h in outputs:assert outputs[h]==(ordered,positions)
   outputs[h]=(ordered,positions)
  for name,a in r['arms'].items():
   keys=ref[i]['base'].copy()
   if a['slot'] is not None:keys[a['slot']]=a['new']
   assert digest(compact(keys))==a['ordered'] and len(set(keys))==r['width']
   h=a['hash'];hits=set(keys)&gold;r['shown'][name]=hits
   r['known'][name]=None
   if name=='D':assert h==ref[i]['base_hash'] and a['tokens']==ref[i]['base_tokens']
   if h in outputs:
    ordered,positions=outputs[h];assert ordered==a['ordered']
    real={keys[j] for j in positions}&gold
    assert real<=hits
    r['known'][name]=real;r['range'][name]=(len(real),len(real))
   else:r['range'][name]=(max(0,10-len(keys)+len(hits)),min(10,len(hits)))
  assert r['known']['D']=={ref[i]['base'][j] for j in ref[i]['D']}&gold
 return list(R.values())
def group(rows):
 n=len(rows);out=dict(n=n,targets=sum(len(z['gold']) for z in rows),active_s=sum(z['seat'] is not None for z in rows))
 if not n:return out
 s=rows[0];out['wide_hits']={a:sum(len(t['wide'][a]) for t in rows) for a in s['wide']}
 out['candidate_hits']={a:sum(len(t['shown'][a]) for t in rows) for a in s['shown']}
 out['D_terminal_verified']=sum(len(t['known']['D']) for t in rows)
 out['attrition']={}
 for name in s['evidence']:
  stages=Counter(r['evidence'][name]['stage'] for r in rows)
  possible=Counter(r['evidence'][name]['stage'] for r in rows if r['evidence'][name]['incoming'] in r['gold'])
  out['attrition'][name]=dict(stages=dict(stages),incoming_target_by_stage=dict(possible))
 out['lanes']={}
 for l,names in CAT.items():
  a=l+'_full';common=sum(t['common'][l] for t in rows)
  wide=['194']+[l+'_'+m for m in names if m!='full']
  presented=['D','near','interval','lex',*wide[1:],*[l+'_by_'+m for m in ('near','interval','lex')]]
  changed=[r for r in rows if r['arms'][a]['hash']!=r['arms']['D']['hash']]
  admitted=[r for r in rows if r['evidence'][a]['stage']=='fit']
  terminal=dict(changed_vs_D=len(changed),historical_changed=sum(r['known'][a] is not None for r in changed),
    admitted_historical=sum(r['known'][a] is not None for r in admitted),
    known_issue_count=sum(r['known'][a] is not None for r in rows),
    historical_hits_on_known=sum(len(r['known'][a]) for r in rows if r['known'][a] is not None),
    whole_score_lower=sum(r['range'][a][0] for r in rows),whole_score_upper=sum(r['range'][a][1] for r in rows),
    paired_gaps={b:exact_gap(rows,a,b) for b in ['D','near',l+'_minus']})
  out['lanes'][l]=dict(common_active=common,
   wide_full_vs={b:overlap(rows,'wide',a,b) for b in wide},
   table_full_vs={b:overlap(rows,'shown',a,b) for b in presented},
   common_full_vs={b:overlap(rows,'shown',a+'_common',b+'_common') for b in wide[1:]},
   direct_differing_wide=sum(r['evidence'][a]['incoming']!=r['evidence'][l+'_minus']['incoming'] for r in rows),
   direct_differing_tables=sum(r['arms'][a]['hash']!=r['arms'][l+'_minus']['hash'] for r in rows),
   reranker_promotes={m:sum(r['controls'][l+'_by_'+m] for r in rows) for m in ('near','interval','lex')},
   terminal=terminal)
 return out
def main():
 verify('freeze_AE.sha256');rows=load_scoring()
 out={'forecast':filehash(Path('results/AE.jsonl')),'groups':{},'delete_repo':{}}
 for name in ('all','discovery','audit'):
  out['groups'][name]=group([r for r in rows if name=='all' or r['split']==name])
 for repo in sorted({r['repo'] for r in rows}):
  cohort=[r for r in rows if r['repo']!=repo];out['delete_repo'][repo]={}
  for lane in CAT:
   out['delete_repo'][repo][lane]={}
   for fld,b in [('wide','194'),('wide',lane+'_minus'),('shown','near'),('shown',lane+'_minus')]:
    out['delete_repo'][repo][lane][fld+'_vs_'+b]=overlap(cohort,fld,lane+'_full',b)['net']
 g=out['groups']['all']
 assert (g['n'],g['targets'],g['wide_hits']['194'],g['candidate_hits']['D'],g['candidate_hits']['near'],g['D_terminal_verified'])==(263,276,253,195,199,184)
 Path('results/AE_metrics.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print('wide',g['wide_hits']);print('presented',g['candidate_hits'])
 for l in CAT:print(l,g['attrition'][l+'_full'],g['lanes'][l]['terminal'])
if __name__=='__main__':main()
