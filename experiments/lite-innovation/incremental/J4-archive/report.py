"""Read only sanitized timing rows. No source artifacts or prompt bodies needed."""
import json,sys,math,statistics
from pathlib import Path
from statistics import median
def report(data):
    rr=data['records'];names=data['methods']
    assert len(set(names))==11 and len(rr)==33 and data['reps']==3
    for r in range(3):
        chunk=[x for x in rr if x['rep']==r];assert sorted(x['arm'] for x in chunk)==sorted(names)
        assert all(len({x[q]['order_sha'] for x in chunk})==1 for q in ('hot','cold'))
    vals={}
    for name in names:
        xx=[x for x in rr if x['arm']==name];assert [x['rep'] for x in xx]==[0,1,2]
        v=xx[0]['verify']
        assert v['verified']==177 and len(set(v['rejects']))==6 and v['proof']=='23b820c7da7d08743ee0706a7720d0c789f84aa7f15d6a5c5368a1f5a5d6bfd5'
        by={}
        for field in ('size','allocated','anchor','index'):
            unique={x['build'][field] for x in xx}
            assert len(unique)==1;by[field]=unique.pop()
        assert max(by['size'],by['allocated'])<=64<<20
        for phase in ('hot','cold','build'):
            for f in ('cpu_ns','wall_ns','rss_kib','hwm_kib'):
                by[phase+'_'+f]=median(x[phase][f] for x in xx)
        for x in xx:
            assert x['hot']['output_bytes']==30034851
            assert x['hot']['count']==len(x['hot']['samples'])==177
            assert x['cold']['count']==len(x['cold']['samples'])==1
        for j,label in enumerate(('cpu','wall')):
            seq=[[s[j] for s in x['hot']['samples']] for x in xx]
            by[label+'_reps_ns']=[sum(q) for q in seq]
            by[label+'_ns']=median(by[label+'_reps_ns'])
            by[label+'_p95_ns']=median(sorted(q)[math.ceil(0.95*len(q))-1] for q in seq)
        vals[name]=by
    a=vals['shared'];b=vals['coldict']
    gate=dict(less_bytes=a['size']<b['size'],allocated_cap=a['allocated']<=b['allocated'])
    for f in ('cpu','wall'):
        k=f+'_reps_ns'
        gate[f+'_better']=a[f+'_ns']<b[f+'_ns'] and sum(x<y for x,y in zip(a[k],b[k]))>=2
    for f in ('cold_wall_ns','wall_p95_ns','hot_hwm_kib'):
        gate[f+'_cap']=10*a[f]<=11*b[f]
    dominated=[name for name,row in vals.items() if name!='shared' and all(row[f]<=a[f] for f in ('size','cpu_ns','wall_ns'))]
    gate['no_ordinary_dominator']=not dominated
    return dict(arms=vals,gate=gate,dominators=dominated,passed=all(gate.values()),
        integrity=dict(recovered_random_lookups=33*178,byte_compares=11*177,rejection_probes=11*6),environment=data['environment'])
if __name__=='__main__':
    print(json.dumps(report(json.loads(Path(sys.argv[1]).read_bytes())),sort_keys=True,indent=2))
