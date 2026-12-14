"""Offline numeric replay including paired predictions; no external packages required."""
from predict import P,ARMS,project,json,encode,sys,hashlib
from collections import Counter
def read(f):return list(map(json.loads,P(f).read_bytes().splitlines()))
def verify(name):
 for line in P(name).read_text().splitlines():
  h,f=line.split('  ');assert hashlib.sha256(P(f).read_bytes()).hexdigest()==h,f
def calc(rows):
 n=len(rows)
 data=[(f['id'],q,o,r)for f,p,t in rows for q,o,r in zip(f['q'],p['out'],t['q'],strict=True)]
 assert len(data)==3*n
 m=dict(tasks=n,questions=3*n,repos=len({f['repo'] for f,p,t in rows}),
        base=[sum(t[k]for f,p,t in rows) for k in ('n','base','top')],
        cost=[sum(f['cost'][k]for f,p,t in rows) for k in range(5)])
 m['syntax']=dict(Counter(q['s']for i,q,o,r in data))
 m['types']=dict(Counter(q['r']for i,q,o,r in data))
 m['has_reject']=sum(q['d']!='empty' for i,q,o,r in data)
 m['in_grammar_reject']=sum(q['d']=='present' and q['s']=='ok' for i,q,o,r in data)
 m['opportunity']=[sum(bool(q['h'][k])for i,q,o,r in data)for k in range(6)]
 m['whole_more_than_one']=[sum(q['h'][k]>1 for i,q,o,r in data)for k in (0,1)]
 m['visible_types']=dict(Counter(q['r'] for i,q,o,r in data if q['p']))
 m['reference']=[sum(bool(fn(r['r'])) for i,q,o,r in data)for fn in
                 (lambda a:a[0],lambda a:a[1],lambda a:a[1]==1,lambda a:a[3])]
 m['missed_reference_reasons']=dict(Counter(q['s'] if q['s']!='ok' else 'typed_'+q['r'] for i,q,o,r in data if r['r'][3] and (not o[0][0] or r['r'][2][::2]!=o[0][0][::2])))
 # Separately marked, post-freeze diagnosis. No reselection or treatment change.
 lost={(i,q['k']):(q['s'],q['r'],q['h'][0]) for i,q,o,r in data if q['k']>=0 and r['m']}
 assert len(lost)==sum(int(q['k']>=0 and r['m']) for i,q,o,r in data)
 m['posthoc_lost']={'in_table':m['base'][1]-m['base'][2],'named':len(lost),
   'states':dict(Counter((s if s!='ok' else 'parsed_'+k) for s,k,t in lost.values())),
   'positive_whole':sum(bool(t)for s,k,t in lost.values())}
 m['arms']={};first={}
 for k,a in enumerate(ARMS):
  stats=Counter();targets=set();changed=set();miss=set();head={}
  for i,q,o,r in data:
   pos,neg=o[k];v=r['b'][k]
   for w in [pos,neg]:
    if w:
     assert len(w)==8 and q['k']>=0
     assert set(range(min(w[0],w[4]),max(w[2],w[6])+1))<=set(q['v'])
   stats['negative']+=bool(neg);stats['negative_rechecked']+=bool(v&2)
   stats['dual']+=bool(pos and neg);stats['dual_rechecked']+=bool(v&4)
   stats['contains']+=bool(v&4 and pos[4:6]<=neg[4:6] and pos[6:]>=neg[6:])
   stats['diff_pair']=stats['diff_pair']+int(o[k]!=o[0])
   stats['diff_pos']+=int(pos!=o[0][0])
   if not pos:continue
   stats['positive']+=1;stats['positive_rechecked']+=bool(v&1)
   if r['r'][3]:
    stats['ref_lines']+=pos[::2]==r['r'][2][::2];stats['ref_columns']+=pos==r['r'][2]
   head.setdefault(i,(q['k'],r['t']))
   if r['t']:
    ident=(i,q['k']);targets.add(ident)
    if r['m']:miss.add(ident)
    if any(pos[0]<=x<=pos[2] or pos[4]<=x<=pos[6] for x in r['e']):changed.add(ident)
  stats.update(dict(first_reported=len(head),first_target=sum(t for j,t in head.values()),
                    targets=len(targets),touched_edit=len(changed),missed_top=len(miss)))
  first[a]=head; m['arms'][a]=dict(stats)
 for a in ARMS:
  h=first['E1'];g=first[a];common=set(h)&set(g)
  m['arms'][a]['common_first']=[len(common),sum(h[i][1]for i in common),sum(g[i][1]for i in common),sum(h[i][0]!=g[i][0]for i in common)]
 return m
def main():
 for f in ['design.sha256','method.sha256','sealed.sha256','reviewed.sha256']:verify(f)
 raw=read('features.jsonl');p=[project(x)for x in raw]
 assert encode(p)==P('predictions.jsonl').read_bytes()
 z=list(zip(raw,p,read('review.jsonl'),strict=True));assert len(set(f['id']for f,_,_ in z))==len(z)==263
 assert all(f['id']==g['id']==r['id'] for f,g,r in z)
 out={key:calc([t for t in z if not split or t[0]['split']==split])for key,split in [('all',''),('discovery','d'),('audit','a')]}
 assert [out[k]['tasks'] for k in out]==[263,177,86]
 b=(json.dumps(out,sort_keys=True,indent=1)+'\n').encode()
 if sys.argv[1:]==['--write']:P('report.json').write_bytes(b)
 else:
  assert b==P('report.json').read_bytes();verify('MANIFEST.sha256')
 for k,s in out.items():
  u=s['arms']['E1']
  print(k,s['tasks'],'positive',u['positive'],'joint',u['dual_rechecked'],'pair differences',s['arms']['independent']['diff_pair'],'reference',u['ref_columns'],s['reference'][3],'target',u['first_target'],u['first_reported'])
 print('report',hashlib.sha256(b).hexdigest())
if __name__=='__main__':main()
