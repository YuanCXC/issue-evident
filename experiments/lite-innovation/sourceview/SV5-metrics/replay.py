"""SV5 aggregate. Only the masked 177-issue projection is required."""
import json,hashlib,itertools
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parent
ARMS=('125B','199','200','205','208','214D')
def digest(b):return hashlib.sha256(b).hexdigest()
def validate(x):
    gold=set(x['gold']);rows=x['arms']
    assert len(gold)==len(x['gold']) and set(rows)==set(ARMS)
    assert len(x['top10'])==len(set(x['top10']))==10
    assert all(x['parents'][j]==x['file'] for j in gold)
    dup={v for v,k in Counter(rows['125B']['candidates']).items() if k>1}
    assert bool(dup)==bool(x['collision'])
    assert len(rows['125B']['candidates'])==20
    same={}
    for arm in ARMS:
        row=rows[arm];s=row['candidates'];k=row['ten']
        assert len(k)==len(set(k))==10 and set(k)<=set(s)
        if arm!='125B':assert len(s)==len(set(s))
        assert same.setdefault(row['prompt'],(s,k))==(s,k)
    f=x['file'] in x['top10']
    armvals={}
    for arm in ARMS:
        row=rows[arm]
        hit=gold & set(row['ten'])
        allfound=bool(gold) and hit==gold
        armvals[arm]=dict(hit=hit,A=int(allfound),B=int(f and allfound))
        assert not allfound or x['file'] in [x['parents'][j] for j in row['ten']]
    assert x['new'] in (0,1)
    return dict(repo=x['repo'],n=len(gold),dup=int(bool(dup)),dup_target=len(dup&gold),
        file=int(f),new=x['new'],fill=x['fill125'],
        unique_prompts=len(same),values=armvals)
def transition(a,b):
    if a*b<0:return 'reversal'
    if a and not b:return 'to_tie'
    if b and not a:return 'from_tie'
    if a==b:return 'same_margin'
    return 'same_direction'
def pair(dataset,left,right):
    sums=defaultdict(Counter)
    for x in dataset:
        l,r=(x['values'][m] for m in (left,right))
        z=Counter(plus=len(l['hit']-r['hit']),minus=len(r['hit']-l['hit']))
        z['targets']=z['plus']-z['minus']
        for m in ('A','B'):
            v=l[m]-r[m]; z[m]=v
            z[m+'_win']=int(v==1);z[m+'_loss']=int(v==-1);z[m+'_equal']=int(v==0)
        assert z['B']==x['file']*z['A']
        sums[x['repo']].update(z)
    t=Counter()
    for c in sums.values():t.update(c)
    for m in ('A','B'):
        assert t[m]==t[m+'_win']-t[m+'_loss']
        assert sum(t[m+'_'+s] for s in ('win','loss','equal'))==len(dataset)
    out=dict(t)
    for u,v in [('targets','A'),('A','B')]:
        out[u+'_to_'+v]=transition(t[u],t[v])
        out[u+'_to_'+v+'_drop_repo_reversals']=sum((t[u]-z[u])*(t[v]-z[v])<0 for z in sums.values())
    for m in ('targets','A','B'):
        values=[t[m]-z[m] for z in sums.values()]
        out[m+'_drop_repo_range']=[min(values),max(values)] if values else None
    return out
def stage(rows):
    accepted=[x for x in rows if x['n']>0]
    empty=[x for x in rows if x['n']==0]
    single=[x for x in accepted if x['n']==1];multi=[x for x in accepted if x['n']>1]
    total=dict(all=len(rows),repos=len({x['repo'] for x in rows}),nonempty=len(accepted),
              collision=sum(x['dup'] for x in rows),collision_labeled=sum(x['dup'] for x in accepted),
              collision_target=sum(x['dup_target'] for x in rows),empty=len(empty),
              single=len(single),multi=len(multi),targets=sum(x['n'] for x in accepted),
              file_pass=sum(x['file'] for x in accepted),file_only=sum(x['file'] for x in empty),
              empty_new=sum(x['new'] for x in empty),empty_new_file=sum(x['new']*x['file'] for x in empty),
              empty_unspecified=sum(1-x['new'] for x in empty),empty_unspecified_file=sum((1-x['new'])*x['file'] for x in empty),
              fill125_tasks=sum(x['fill']>0 for x in rows),fill125_slots=sum(max(0,x['fill']) for x in rows),
              actual_unique_prompts=sum(x['unique_prompts'] for x in rows))
    values={}
    for m in ARMS:
        def count(cases):
            return dict(targets=sum(len(x['values'][m]['hit']) for x in cases),
                    A=sum(x['values'][m]['A'] for x in cases),B=sum(x['values'][m]['B'] for x in cases))
        v=values[m]=count(accepted)
        v.update(single=count(single),multi=count(multi),lost_to_gate=v['A']-v['B'])
        assert v['single']['A']==v['single']['targets']
        assert v['B']<=v['A']<=v['targets']<=total['targets']
    pairs={}
    for l,r in itertools.combinations(ARMS,2):
        z=pair(accepted,l,r)
        assert all(z[k]==values[l][k]-values[r][k] for k in ('targets','A','B'))
        pairs[l+'/'+r]=z
    trans={k:dict(Counter(q[k+'_to_'+v] for q in pairs.values())) for k,v in [('A','B'),('targets','A')]}
    return dict(totals=total,arms=values,pairs=pairs,transitions=trans)
def main():
    assert __debug__
    for checks in ['plan.sha256','project.sha256','masked.sha256','score.sha256']:
        for line in (ROOT/checks).read_text(encoding='utf8').splitlines():
            h,p=line.split()
            assert Path(p).name==p and digest((ROOT/p).read_bytes())==h
    data=json.loads((ROOT/'masked.json').read_bytes())['rows']
    assert len(data)==177
    rows=[validate(x) for x in data]
    full=stage(rows);clean=stage([x for x in rows if not x['dup']])
    transitions={p:{k:transition(z[k],clean['pairs'][p][k]) for k in ('targets','A','B')} for p,z in full['pairs'].items()}
    print(json.dumps(dict(primary=full,omit_collision=clean,collision_transition=transitions),sort_keys=True,indent=1))
if __name__=='__main__':main()

