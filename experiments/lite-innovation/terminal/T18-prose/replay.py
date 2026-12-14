from base import *
def predict(y):
 p=y['prev'];C=y['members'];new=len(y['pos'])+y['n']
 rules={'full':lambda z:(z[1],z[2],z[3],-z[4]),'minus':lambda z:(z[2],z[3],-z[4]),
    'lex':lambda z:(z[3],-z[4]),'start':lambda z:(-z[5],z[3],-z[4]),'short':lambda z:(-z[4],),
    'hash':lambda z:(z[0],)}
 eligible=[new+j for j,z in enumerate(C)if z[1]]
 a={k:p for k in rules};a['T14']=p
 if eligible:
  assert p is None
  for k,fn in rules.items():a[k]=new+max(range(len(C)),key=lambda j:fn(C[j]))
  assert a['full']in eligible
 v=act(dict(y,n=y['n']+len(C)),a)
 v['eligible']=eligible;v['pool']=list(range(new,new+len(C))) if eligible else []
 return v
def run():
 R=rows('inputs.jsonl');Z=[predict(y)for y in R]
 f=[x for x in Z if x['picks']['full']!=x['picks']['minus']]
 print('matches',sum(bool(x['eligible'])for x in Z),'direct forks',len(f),len({x['repo']for x in f}))
 seal('prediction.jsonl',''.join(dump(x)+'\n'for x in Z))
 seal('freeze.json',dump({k:sha(k)for k in ['PLAN.md','observe.py','base.py','cohort.json','metadata.json','project.py','replay.py','inputs.jsonl','prediction.jsonl']})+'\n')
 print('sealed selection:',sha('prediction.jsonl'))
if __name__=='__main__':run()
