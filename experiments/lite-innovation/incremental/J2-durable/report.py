"""J2: replay all checks, paired gates and separate hot/cold diagnostics from redacted data."""
from pathlib import Path
from collections import Counter
from hashlib import sha256
import json
from statistics import median
import sys

ARMS=('rebuild','sha','sha_lru','body','surface','drift','whole_ast','blocks')
SEL='0351642702d6476c46c7d068f1474391e282293c9f9f00bba1e650bffa8c1d1f'
MODES=('cold','warm','paid','repeat')
MAIN='blocks'
FIELDS=('cpu_ns','wall_ns','kernel_ns')
def saving(ours,other):
    return round(100*(1-ours/other),6)
def details(root):
    source=(root/'structure.json').read_bytes()
    control=json.loads(source)
    data=json.loads((root/'timings.json').read_bytes())
    sp=data['spec']
    groups=data['groups']
    assert sp['pilot']==SEL and sp['n_repos']==len(groups)==len(control)==9
    assert sp['n_snapshots']==sum(g['versions'] for g in groups)==24
    assert sp['n_transfers']==15 and sp['repeats']==3 and list(ARMS)==sp['arms']
    assert sp['generation_cap']==33554432 and sp['overlap_cap']==67108864
    bytes_checked=0
    checks=0
    spawns=0
    observed=[]
    gaps=[]
    for i,(g,frozen) in enumerate(zip(groups,control)):
        assert i==g['repo']==frozen['repo']
        n=g['versions']
        assert n==frozen['versions'] and n in (2,3)
        assert len(g['order'])==3 and all(sorted(k)==sorted(ARMS) for k in g['order'])
        assert g['distinct_processes']==3*(n+1)*len(ARMS)
        assert len(g['elapsed_s'])==n+1 and min(g['elapsed_s'][1:-1])>0
        gaps+=g['elapsed_s'][1:-1]
        spawns+=g['distinct_processes']
        ref=frozen['arms']['rebuild']
        assert len(set(u['sha'] for u in ref))==n and ref[-1]['sha']==ref[-2]['sha']
        observed.extend(u['sha'] for u in ref[:-1])
        for a in ARMS:
            trials=g['calls'][a]
            assert len(trials)==3
            for trial in trials:
                assert len(trial)==n+1
                oldbytes=oldblocks=0
                for j,measure in enumerate(trial):
                    known=frozen['arms'][a][j]
                    assert ref[j]['sha']==measure['sha']==known['sha'] and measure['seal']==known['seal']
                    c=Counter(measure['counts'])
                    assert {k:v for k,v in c.items() if k not in ('disk_overlap_bytes','disk_generation_bytes')}==known['counts']
                    assert measure['checks']==3
                    assert 0<measure['cpu_ns'] and 0<measure['wall_ns'] and measure['rss_peak_KiB']>0
                    assert min(measure['timers'].values())>=0
                    assert c['serialized_bytes']==ref[j]['counts']['serialized_bytes']
                    assert c['archive_bytes']==ref[j]['counts']['archive_bytes']
                    assert 0<c['state_bytes']<=sp['generation_cap']
                    assert 0<c['disk_generation_bytes']<=sp['generation_cap']
                    assert c['disk_overlap_bytes']<=sp['overlap_cap']
                    assert c['cache_read_bytes']==(0 if a=='rebuild' else oldbytes)
                    assert c['state_checks']==int(j>0 and a!='rebuild')
                    assert c['word_slots']<=8192
                    if a=='sha':
                        assert c['word_hits']==c['word_misses']==0
                    assert c['exact_repeat']==int(j==n and a!='rebuild')
                    if c['exact_repeat']:
                        assert c['cache_write_bytes']==c['ast_calls']==0 and measure['seal']==trial[j-1]['seal']
                        assert c['disk_overlap_bytes']==oldblocks
                    else:
                        assert c['cache_write_bytes']==c['state_bytes']
                        assert c['disk_overlap_bytes']==oldblocks+c['disk_generation_bytes']
                        for k in ('files','source_bytes','functions','duplicate_names','failures'):
                            assert c[k]==ref[j]['counts'][k]
                        if a!='rebuild':
                            for k in ('history_file_hits','history_file_bytes','within_snapshot_file_hits'):
                                other=frozen['arms']['sha_lru'][j]['counts']
                                if c['evicted_old_files']==other.get('evicted_old_files',0)==0:
                                    assert c[k]==other.get(k,0)
                    oldbytes,oldblocks=c['state_bytes'],c['disk_generation_bytes']
                    checks+=1
                    bytes_checked+=c['serialized_bytes']
    assert len(set(observed))==24 and spawns==checks==792
    def steps(g,mode):
        n=g['versions']
        return {'cold':[0],'warm':range(1,n),'paid':range(n),'repeat':[n]}[mode]
    def aggregate(arm,mode,ids=range(9)):
        counts=Counter()
        total=Counter()
        timeparts=Counter()
        by_round=Counter()
        peaks=Counter()
        for i in ids:
            g=groups[i]
            trials=g['calls'][arm]
            for j in steps(g,mode):
                records=[x[j] for x in trials]
                for k in FIELDS:
                    total[k]+=median(x[k] for x in records)
                for k in records[0]['timers']:
                    timeparts[k]+=median(x['timers'][k] for x in records)
                rest=median(x['cpu_ns']-sum(x['timers'].values()) for x in records)
                timeparts['startup_exit_and_rounding']+=rest
                counts.update({k:v for k,v in records[0]['counts'].items()
                               if k not in ('state_bytes','disk_overlap_bytes','disk_generation_bytes','word_slots')})
                for seq,x in enumerate(records):
                    by_round[seq]+=x['cpu_ns']
                    peaks['rss_peak_KiB']=max(peaks['rss_peak_KiB'],x['rss_peak_KiB'])
                    for k in ('state_bytes','disk_overlap_bytes','disk_generation_bytes','word_slots'):
                        peaks[k]=max(peaks[k],x['counts'].get(k,0))
        return dict(**total,cpu_by_round_ns=list(by_round.values()),components_ns=timeparts,counts=counts,peaks=peaks)
    tab={mode:{a:aggregate(a,mode) for a in ARMS} for mode in MODES}
    controls=ARMS[:-1]
    best={s:{k:min(controls,key=lambda a:tab[s][a][k]) for k in FIELDS[:2]} for s in MODES}
    diffs={}
    for c in controls:
        xs={}
        for mode in ('warm','paid'):
            for k in FIELDS[:2]:
                stat=tab[mode]
                xs[mode+'_'+k[:-3]+'_saved_pct']=saving(stat[MAIN][k],stat[c][k])
        warm=tab['warm']
        pairs=[]
        steps_faster=0
        for i,g in enumerate(groups):
            ours,other=[aggregate(a,'warm',[i])['cpu_ns'] for a in (MAIN,c)]
            pairs.append([ours,other])
            for j in steps(g,'warm'):
                x,y=[median(t[j]['cpu_ns'] for t in g['calls'][a]) for a in (MAIN,c)]
                steps_faster+=int(x<y)
        drops=[saving(warm[MAIN]['cpu_ns']-x,warm[c]['cpu_ns']-y) for x,y in pairs]
        xs.update(groups_faster=sum(x<y for x,y in pairs),steps_faster=steps_faster,
                  leave_one_out_minmax_pct=[min(drops),max(drops)],by_group_ns=pairs)
        diffs[c]=xs
    fastest=best['warm']['cpu_ns']
    tests=dict(warm_cpu_strict=all(x['warm_cpu_saved_pct']>0 for x in diffs.values()),
               warm_margin=100*tab['warm'][MAIN]['cpu_ns']<=95*tab['warm'][fastest]['cpu_ns'],
               warm_wall=all(x['warm_wall_saved_pct']>0 for x in diffs.values()),
               paid_cpu=all(x['paid_cpu_saved_pct']>0 for x in diffs.values()),
               paid_wall=all(x['paid_wall_saved_pct']>0 for x in diffs.values()),
               leave_one_out=all(x['leave_one_out_minmax_pct'][0]>=0 for x in diffs.values()))
    return dict(groups=len(groups),versions=24,transfers=15,exact_comparisons=checks,fresh_launches=spawns,
                corrupt_or_stale_seal_rejections=checks*2,compared_bytes=bytes_checked,
                digests_sha256=sha256(json.dumps(observed,separators=(',',':')).encode()).hexdigest(),
                structure_sha256=sha256(source).hexdigest(),gaps_min_median_max_s=[min(gaps),median(gaps),max(gaps)],
                strongest=best,gate=tests,proceed=all(tests.values()),relative=diffs,aggregate=tab)
if __name__=='__main__':
    print(json.dumps(details(Path(sys.argv[1])),sort_keys=True,indent=2))

