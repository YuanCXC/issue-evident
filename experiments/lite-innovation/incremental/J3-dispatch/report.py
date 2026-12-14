"""J3: replay all checks, paired gates and separate hot/cold diagnostics from redacted data."""
from pathlib import Path
from collections import Counter
from hashlib import sha256
import json
from statistics import median
import sys

ARMS=('rebuild','sha_lru','body','surface','drift','blocks','switch','any','gated_ast','lazy')
SEL='66de15a72b13dfc8f5a86a70194ba12f2ae13bb47a2132f2868f452d80fb2996'
MODES=('cold','warm','paid','repeat')
MAIN='lazy'
FIELDS=('cpu_ns','wall_ns','kernel_ns','write_wall_ns','fs_inblocks','fs_outblocks')
def saving(ours,other):
    return round(100*(1-ours/other),6)
def details(root):
    pre=json.loads((Path(__file__).resolve().parent/'opportunity.json').read_bytes())
    assert pre['allow_timing'] and pre['pilot']==SEL
    source=(root/'structure.json').read_bytes()
    control=json.loads(source)
    data=json.loads((root/'timings.json').read_bytes())
    sp=data['spec']
    groups=data['groups']
    assert sp['pilot']==SEL and sp['n_repos']==len(groups)==len(control)==6
    assert sp['n_snapshots']==sum(g['versions'] for g in groups)==35
    assert sp['n_transfers']==29 and sp['repeats']==3 and list(ARMS)==sp['arms']
    assert sp['generation_cap']==33554432 and sp['overlap_cap']==67108864
    bytes_checked=0
    checks=0
    spawns=0
    observed=[]
    gaps=[]
    for i,(g,frozen) in enumerate(zip(groups,control)):
        assert i==g['repo']==frozen['repo']
        n=g['versions']
        assert n==frozen['versions'] and 3<=n<=7
        assert len(g['order'])==3 and all(sorted(k)==sorted(ARMS) for k in g['order'])
        assert g['distinct_processes']==3*(n+1)*len(ARMS)
        assert len(g['elapsed_s'])==n+1 and min(g['elapsed_s'][1:-1])>0
        gaps+=g['elapsed_s'][1:-1]
        spawns+=g['distinct_processes']
        ref=frozen['arms']['rebuild']
        assert len(set(u['sha'] for u in ref))==n and ref[-1]['sha']==ref[-2]['sha']
        observed.extend(u['sha'] for u in ref[:-1])
        pre_group=pre['structure'][i]
        assert len(pre_group)==n
        for j in range(n):
            d=frozen['arms'][MAIN][j]
            assert pre_group[j]['sha']==d['sha']
            assert all(d['counts'].get(k,0)==v for k,v in pre_group[j].items() if k!='sha')
            for arm in ('lazy','any','gated_ast','switch'):
                assert not frozen['arms'][arm][0]['counts'].get('auxiliary_bytes',0)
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
                    assert min(measure['write_wall_ns'],measure['fs_inblocks'],measure['fs_outblocks'])>=0
                    for kind in ('file_fsync','dir_fsync','renames'):
                        assert c[kind]==int(not c['exact_repeat'])
                    if a in ('lazy','gated_ast','any'):
                        assert c['matched_files']==c['accept_files']+c['decline_files']
                        if a=='any':assert c['decline_files']==0
                    assert c['exact_repeat']==int(j==n and a!='rebuild')
                    if c['exact_repeat']:
                        assert c['cache_write_bytes']==c['ast_calls']==0 and measure['seal']==trial[j-1]['seal']
                        assert c['disk_overlap_bytes']==oldblocks
                    else:
                        assert c['cache_write_bytes']==c['state_bytes']
                        assert c['disk_overlap_bytes']==oldblocks+c['disk_generation_bytes']
                        for k in ('files','source_bytes','functions','duplicate_names','failures'):
                            assert c[k]==ref[j]['counts'][k]
                        if j==0 and a in ('switch','lazy','gated_ast','any'):
                            old=frozen['arms']['drift'][0]['counts']
                            for k in ('word_hits','word_misses','tf_built','ast_bytes','ast_calls','auxiliary_bytes'):
                                assert c[k]==old.get(k,0)
                    oldbytes,oldblocks=c['state_bytes'],c['disk_generation_bytes']
                    checks+=1
                    bytes_checked+=c['serialized_bytes']
    assert len(set(observed))==35 and spawns==checks==1230
    def steps(g,mode):
        n=g['versions']
        return {'cold':[0],'warm':range(1,n),'paid':range(n),'repeat':[n]}[mode]
    def aggregate(arm,mode,ids=range(6)):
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
        paid=tab['paid']
        pairs=[]
        fullpairs=[]
        steps_faster=0
        for i,g in enumerate(groups):
            ours,other=[aggregate(a,'warm',[i])['cpu_ns'] for a in (MAIN,c)]
            pairs.append([ours,other])
            fullpairs.append([aggregate(a,'paid',[i])['cpu_ns'] for a in (MAIN,c)])
            for j in steps(g,'warm'):
                x,y=[median(t[j]['cpu_ns'] for t in g['calls'][a]) for a in (MAIN,c)]
                steps_faster+=int(x<y)
        drops=[saving(warm[MAIN]['cpu_ns']-x,warm[c]['cpu_ns']-y) for x,y in pairs]
        fulldrops=[saving(paid[MAIN]['cpu_ns']-x,paid[c]['cpu_ns']-y) for x,y in fullpairs]
        xs.update(groups_faster=sum(x<y for x,y in pairs),steps_faster=steps_faster,
                  leave_one_out_minmax_pct=[min(drops),max(drops)],by_group_ns=pairs,
                  paid_groups_faster=sum(x<y for x,y in fullpairs),paid_by_group_ns=fullpairs,
                  paid_leave_one_out_minmax_pct=[min(fulldrops),max(fulldrops)])
        diffs[c]=xs
    fastest=best['paid']['cpu_ns']
    tests=dict(warm_cpu_strict=all(x['warm_cpu_saved_pct']>0 for x in diffs.values()),
               paid_margin=100*tab['paid'][MAIN]['cpu_ns']<=95*tab['paid'][fastest]['cpu_ns'],
               warm_wall=all(x['warm_wall_saved_pct']>0 for x in diffs.values()),
               paid_cpu=all(x['paid_cpu_saved_pct']>0 for x in diffs.values()),
               paid_wall=all(x['paid_wall_saved_pct']>0 for x in diffs.values()),
               leave_one_out=all(x['leave_one_out_minmax_pct'][0]>=0 and x['paid_leave_one_out_minmax_pct'][0]>=0 for x in diffs.values()))
    return dict(groups=len(groups),versions=35,transfers=29,exact_comparisons=checks,fresh_launches=spawns,
                corrupt_or_stale_seal_rejections=checks*2,compared_bytes=bytes_checked,
                digests_sha256=sha256(json.dumps(observed,separators=(',',':')).encode()).hexdigest(),
                structure_sha256=sha256(source).hexdigest(),gaps_min_median_max_s=[min(gaps),median(gaps),max(gaps)],
                strongest=best,gate=tests,proceed=all(tests.values()),relative=diffs,aggregate=tab)
if __name__=='__main__':
    print(json.dumps(details(Path(sys.argv[1])),sort_keys=True,indent=2))

