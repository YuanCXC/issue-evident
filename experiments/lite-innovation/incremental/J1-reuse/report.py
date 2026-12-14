"""Recompute the listed trial summaries from redacted observations; no input archive needed."""
import sys,json
from pathlib import Path
from collections import Counter
from statistics import median
from hashlib import sha256
ARMS=('rebuild','path','sha','fixed','drift')
CATS=dict(cold=[0],warm=[1,2],cold_plus_warm=[0,1,2],repeat=[3])
def assess(directory):
    traces=(directory/'structure.json').read_bytes()
    data=json.loads((directory/'timings.json').read_bytes())
    structure=json.loads(traces)
    groups=data['groups']
    spec=data['spec']
    assert list(ARMS)==spec['arms'] and spec['n_repos']==len(groups)==len(structure)==9
    assert spec['repeats']==3 and spec['n_snapshots']==27 and spec['cap']==67108864
    all_checks=0
    checked_bytes=0
    for i,(group,details) in enumerate(zip(groups,structure)):
        assert group['repo']==details['repo']==i and group['elapsed_s']==details['elapsed_s']
        assert min(group['elapsed_s'][1:3])>0
        reference=[x['sha'] for x in details['arms']['rebuild']]
        assert reference[-1]==reference[-2] and len(set(reference[:3]))==3
        assert all(sorted(order)==sorted(ARMS) for order in group['order'])
        for arm in ARMS:
            trials=group['calls'][arm]
            assert len(trials)==spec['repeats']
            for trial in trials:
                assert [x['sha'] for x in trial]==reference
                for step,v in enumerate(trial):
                    all_checks+=1
                    m=Counter(v['counts'])
                    checked_bytes+=m['serialized_bytes']
                    assert v['counts']==details['arms'][arm][step]['counts']
                    assert v['cpu_ns']==sum(v['timers'].values())
                    assert 0<=m['cached_payload_bytes']<=spec['cap']
                    assert m['discard_oversize']==0
                    assert m['tf_reused']==m['same_display']+m['shifted_display']
                    if arm!='drift': assert not m['shifted_display']
                    if step==0 or arm=='rebuild': assert m['file_hits']==m['tf_reused']==0
                    if step==3 and arm!='rebuild': assert m['file_hits']==m['files']
                    common=Counter(details['arms']['rebuild'][step]['counts'])
                    for k in ('files','source_bytes','archive_bytes','functions','serialized_bytes','failures','duplicate_names'):
                        assert m[k]==common[k]
                    if arm!='rebuild':
                        assert m['cached_path_slots']==m['files']
                        assert m['cached_payload_bytes']==details['arms']['sha'][step]['counts']['cached_payload_bytes']
                    if arm in ('drift','fixed'):
                        normal=Counter(details['arms']['sha'][step]['counts'])
                        for k in ('file_hits','file_hit_bytes','ast_files','ast_bytes','changed_path'):
                            assert m[k]==normal[k]
                        assert m['tf_built']+m['tf_reused']==normal['tf_built']
    def agg(arm, steps, ids=range(9)):
        stats=Counter()
        ns=Counter()
        rss=[]
        stage=Counter()
        rounds=Counter()
        for i in ids:
            trials=groups[i]['calls'][arm]
            for j in steps:
                states=[t[j] for t in trials]
                stats.update(states[0]['counts'])
                rss+= [s['rss_peak_KiB'] for s in states]
                for k in ('cpu_ns','wall_ns'):
                    ns[k]+=median(s[k] for s in states)
                for k in states[0]['timers']:
                    stage[k]+=median(s['timers'][k] for s in states)
                for rep,s in enumerate(states):
                    rounds[rep]+=s['cpu_ns']
        return dict(**ns,rss_peak_KiB=max(rss),cpu_by_round_ns=list(rounds.values()),
                    stage_medians_ns=stage,counts=stats)
    report={k:{a:agg(a,js) for a in ARMS} for k,js in CATS.items()}
    pair={}
    totals=report['warm']
    fastest=min(ARMS[:-1],key=lambda x:totals[x]['cpu_ns'])
    def saving(x,y):
        return round(100*(1-x/y),5)
    for arm in ARMS[:-1]:
        ours,his=totals['drift']['cpu_ns'],totals[arm]['cpu_ns']
        for_step=[(agg('drift',[j],[i])['cpu_ns'],agg(arm,[j],[i])['cpu_ns']) for i in range(9) for j in [1,2]]
        for_group=[(agg('drift',[1,2],[i])['cpu_ns'],agg(arm,[1,2],[i])['cpu_ns']) for i in range(9)]
        drop=[saving(ours-u,his-v) for u,v in for_group]
        pair[arm]=dict(cpu_saved_pct=saving(ours,his),cpu_saved_ns=his-ours,
                       paid_cold_saved_pct=saving(report['cold_plus_warm']['drift']['cpu_ns'],report['cold_plus_warm'][arm]['cpu_ns']),
                       wall_saved_pct=saving(totals['drift']['wall_ns'],totals[arm]['wall_ns']),
                       drop_group_minmax_pct=[min(drop),max(drop)],
                       by_group_ns=[[u,v] for u,v in for_group],
                       groups_faster=sum(u<v for u,v in for_group),steps_faster=sum(u<v for u,v in for_step))
    passes=dict(faster=all(v['cpu_saved_ns']>0 for v in pair.values()),
                margin=100*totals['drift']['cpu_ns']<=95*totals[fastest]['cpu_ns'],
                leave_one_out=all(v['drop_group_minmax_pct'][0]>=0 for v in pair.values()),
                paid_cold=all(v['paid_cold_saved_pct']>0 for v in pair.values()))
    span=[v for x in groups for v in x['elapsed_s'][1:3]]
    return dict(n_repos=9,n_snapshots=27,warm_transitions=18,repeat_as_control=9,
                elapsed_s_min_median_max=[min(span),median(span),max(span)],
                comparisons=all_checks,bytes_compared=checked_bytes,
                structure_sha256=sha256(traces).hexdigest(),best_control=fastest,
                tests=passes,proceed=all(passes.values()),drift_vs=pair,aggregate=report)
if __name__=='__main__':
    print(json.dumps(assess(Path(sys.argv[1])),indent=2,sort_keys=True))

