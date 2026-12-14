"""Static handoff. Reads no benchmark labels, scored outcomes or terminal choices to make a decision."""
from relay_source import *
UP=Path(os.environ.get('AE_UPSTREAM','decisions.jl'))
def reason_for_slot(x,s,card,donor,existing):
 k=tuple(card['key'])
 if s['seat'] is None:return 'no_slot',None
 if donor in set(x.base) or donor in {tuple(a['key']) for a in existing.values()}:return 'donor_conflict',None
 if k in x.keys:return 'known_identity',None
 c=render(card,s['seat']);cost=x.d.m.count
 if not 0<len(c['lines'])<=x.lmax:return 'visible_lines',None
 if cost(c['source'])>x.smax:return 'source_tokens',None
 if cost(compact(c))>x.lim:return 'card_tokens',None
 return 'fit',c
def prefer(x,card,c,old,mode):
 # Compare against the historical survivor, preserving it on exact ties.
 k=tuple(card['key']);w=x.info((words(c['source'])|words(c['qname']))&x.weights.keys())
 if mode=='lex':return w>old['signals'][-1]
 if k[0] not in x.paths:return False
 low,high=min(c['lines']),max(c['lines']);gaps=[]
 for b in x.base[:10]:
  if b[0]!=k[0] or b not in x.rank:continue
  lineset=x.lib[x.rank[b]]['source_lines']
  if not lineset:continue
  lo,hi=min(lineset),max(lineset)
  gaps.append(abs(low-lo) if mode=='near' else max(0,lo-high,low-hi))
 dist=min(gaps,default=10**7)
 return (-dist,w)>(-old['signals'][0 if mode=='near' else 3],old['signals'][-1])
def record(d,i,p,s,j,extra=None):
 t=p['table'].copy();lib=p['lib'];seat=s['seat'];old_idx=None
 if extra is not None:
  j=len(lib);lib=lib+[extra]
 if j is not None:
  old_idx=t[seat];t[seat]=j
 ids=[sid(i,lib[q]['key']) for q in t]
 assert len(set(ids))==len(t)==s['width']
 if old_idx is None:
  return dict(slot=None,new=None,ordered=digest(compact(ids)),hash=p['sha'],tokens=p['estimate'])
 card=render(lib[j],seat);h,b=d.m.meter(i,p['issue'],lib,t)
 return dict(slot=seat,new=ids[seat],ordered=digest(compact(ids)),hash=h,tokens=b,
    lines=len(card['lines']),source=d.m.count(card['source']),card=d.m.count(compact(card)))
def process(d,i,s,r):
 x=Context(d,i);p=x.p
 assert s['hash']==p['sha'] and s['cost']==p['estimate']
 arm=s.get('methods',{}).get('S',{}).get('arms',{})
 original={n:arm['full' if n=='near' else n] for n in ('near','interval','lex')} if arm else {}
 state=dict(s);state['seat']=s['seat'] if arm else None
 if arm:assert x.active and reseat(x) and x.seat==state['seat']
 cards,donor=gate(i,p,r,d)
 fixed={'D':record(d,i,p,state,None)}
 for mode in ('near','interval','lex'):
  if not arm:fixed[mode]=fixed['D'];continue
  q=original[mode];fixed[mode]=record(d,i,p,state,q['index'])
  assert fixed[mode]['hash']==q['hash'] and fixed[mode]['tokens']==q['tokens']<=s['cost']
 arms=fixed.copy();info={};common={};controls={}
 for family,names in CAT.items():
  for nm in names:
   tag=family+'_'+nm;raw=cards.get((family,nm))
   arms[tag]=fixed['near']
   if not raw:
    info[tag]={'stage':'upstream_inactive','incoming':None};continue
   stage,c=reason_for_slot(x,state,raw,donor,original)
   if stage=='fit':
    attempted=record(d,i,p,state,None,raw)
    if attempted['tokens']>p['estimate']:stage='prompt_tokens'
    else:arms[tag]=attempted
   info[tag]={'stage':stage,'incoming':sid(i,raw['key']),'visible':len(raw['source_lines']),'source_card':raw['tokens'],'text_sha256':raw['text_digest']}
  active=all(info[family+'_'+name]['stage']=='fit' for name in names)
  common[family]=active
  for nm in names:
   tag=family+'_'+nm
   arms[tag+'_common']=arms[tag] if active else fixed['near']
  for mode in ('near','interval','lex'):
   tag=family+'_full';key=family+'_by_'+mode
   wins=False
   if info[tag]['stage']=='fit':
    card=cards[(family,'full')]
    wins=prefer(x,card,render(card,state['seat']),original[mode],mode)
   controls[key]=wins;arms[key]=arms[tag] if wins else fixed[mode]
 return dict(iid=i,repo=i.split('__')[0],snapshot=p['snapshot_id'],split=SCOPE[i],donor=None if donor is None else sid(i,donor),seat=state['seat'],width=len(p['base']),arms=arms,evidence=info,common=common,controls=controls)
def run():
 verify('freeze_AE.sha256');assert filehash(DATA)==PREV
 assert filehash(UP)==Path('upstream_AE.sha256').read_text().strip()
 S=readmap(DATA);R=readmap(UP);d=Data();rows=[]
 assert len(SCOPE)==263 and R.keys()==SCOPE.keys()=={i for i,t in S.items() if not t['excluded'] and not is_prior(i)}
 tick=time.time()
 for i in sorted(SCOPE):
  q=process(d,i,S[i],R[i]);rows.append(q)
  if len(rows)%50==0:print(len(rows),round(time.time()-tick,1),flush=True)
 path=Path('results/AE.jsonl');path.write_text(''.join(compact(t)+'\n' for t in rows))
 h=filehash(path);Path('results/AE.sha256').write_text(h+'  '+str(path)+'\n')
 print(h)
 for n in CAT:
  print(n,dict(Counter(z['evidence'][n+'_full']['stage'] for z in rows)),sum(z['common'][n] for z in rows))
if __name__=='__main__':run()
