"""J1-S: validate all remeasurements and independently score the two matched strata."""
from pathlib import Path
import sys,json
from statistics import median
from collections import Counter
from hashlib import sha256
ARMS=('sha','fixed_m','drift','sha_m','fixed','drift_m')
STEPS={'cold':[0],'warm':[1,2],'cold_plus_warm':[0,1,2],'repeat':[3]}
FIRST='ddccab6710e1fe98f9b93ab8637617cf481a947aa689445b9246aa4bbc4a3adc'

def assess(root):
    a=(Path(__file__).resolve().parent.parent/'structure.json').read_bytes()
    assert sha256(a).hexdigest()==FIRST
    previous=json.loads(a)
    b=(root/'structure.json').read_bytes()
    structure=json.loads(b)
    timed=json.loads((root/'timings.json').read_bytes())
    spec=timed['spec']
    G=timed['groups']
    assert list(ARMS)==spec['arms'] and spec['repeats']==3
    assert spec['n_repos']==len(G)==len(structure)==9 and spec['n_snapshots']==27
    count=0
    size=0
    for i,g in enumerate(G):
        assert g['repo']==i==structure[i]['repo']
        assert g['elapsed_s']==previous[i]['elapsed_s']==structure[i]['elapsed_s']
        assert all(sorted(order)==sorted(ARMS) for order in g['order'])
        for arm in ARMS:
            base=arm.split('_')[0]
            hist=previous[i]['arms'][base]
            trials=g['calls'][arm]
            assert len(trials)==3
            for trial in trials:
                assert len(trial)==4
                for j,x in enumerate(trial):
                    m=x['counts']
                    assert dict(counts=m,sha=x['sha'])==structure[i]['arms'][arm][j]
                    assert x['sha']==hist[j]['sha']
                    assert {k:v for k,v in m.items() if not k.startswith('token_')}==hist[j]['counts']
                    if arm.endswith('_m'):
                        assert m['token_slots']<=8192 and m['token_slots']<=m['token_misses']
                        if j==3:
                            assert m['token_hits']==m['token_misses']==m['token_slots']==0
                    assert x['cpu_ns']==sum(x['timers'].values()) and min(x['timers'].values())>=0
                    assert 0<=m['cached_payload_bytes']<=spec['cap']==67108864
                    count+=1
                    size+=m['serialized_bytes']
    def agg(arm,kind,ids=range(9)):
        reps=Counter()
        m=Counter()
        times=Counter()
        rss=0
        timers=Counter()
        for i in ids:
            T=G[i]['calls'][arm]
            for j in STEPS[kind]:
                m.update(T[0][j]['counts'])
                for k in ('cpu_ns','wall_ns'):
                    times[k]+=median(t[j][k] for t in T)
                for k in T[0][j]['timers']:
                    timers[k]+=median(t[j]['timers'][k] for t in T)
                for rep,t in enumerate(T):
                    reps[rep]+=t[j]['cpu_ns']
                    rss=max(rss,t[j]['rss_peak_KiB'])
        return dict(**times,by_round_cpu_ns=list(reps.values()),counts=m,rss_peak_KiB=rss,stage_ns=timers)
    results={kind:{arm:agg(arm,kind) for arm in ARMS} for kind in STEPS}
    def pct(m,n):
        return round(100*(1-m/n),5)
    def compare(suffix):
        ours='drift'+suffix
        controls=['sha'+suffix,'fixed'+suffix]
        paid=results['cold_plus_warm']
        warm=results['warm']
        other={}
        for ctrl in controls:
            cold_gain=pct(paid[ours]['cpu_ns'],paid[ctrl]['cpu_ns'])
            cpu_gain=pct(warm[ours]['cpu_ns'],warm[ctrl]['cpu_ns'])
            by_group=[(agg(ours,'warm',[i])['cpu_ns'],agg(ctrl,'warm',[i])['cpu_ns']) for i in range(9)]
            gains=[pct(warm[ours]['cpu_ns']-u,warm[ctrl]['cpu_ns']-v) for u,v in by_group]
            other[ctrl]=dict(warm_saved_pct=cpu_gain,paid_cold_saved_pct=cold_gain,groups_faster=sum(x<y for x,y in by_group),
                             delete_one_minmax=[min(gains),max(gains)],by_group_ns=by_group)
        strongest=min(controls,key=lambda a:warm[a]['cpu_ns'])
        rules=dict(margin=100*warm[ours]['cpu_ns']<=95*warm[strongest]['cpu_ns'],
                   paid_cold=all(z['paid_cold_saved_pct']>0 for z in other.values()),
                   leave_one_out=all(z['delete_one_minmax'][0]>=0 for z in other.values()))
        return dict(best_control=strongest,paired=other,rules=rules,passed=all(rules.values()))
    original=compare('')
    optimized=compare('_m')
    return dict(comparisons=count,bytes_compared=size,structure_sha256=sha256(b).hexdigest(),
                n_snapshots=27,n_repos=9,warm_transitions=18,repeat_as_control=9,
                proceed=original['passed'] and optimized['passed'],original=original,
                optimized=optimized,aggregate=results)
if __name__=='__main__':
    print(json.dumps(assess(Path(sys.argv[1])),sort_keys=True,indent=2))

