"""Post-scoring only: count the possible interventions under fixed candidate sets."""
import json, collections
from pathlib import Path
R = Path(__file__).resolve().parent
def records(fn):
    return {r['iid']:r for r in map(json.loads,(R/fn).read_bytes().splitlines())}
P=records('predictions.jsonl')
Q=records('scores.jsonl')
assert len(P)==299 and Q.keys()==P.keys()
def inspect(ids):
    v=collections.Counter()
    gap=[]
    for iid in ids:
        p=P[iid];q=Q[iid];d=p['details'];arms=p['picks'];base=set(arms['original'])
        assert p['split']==q['split']
        gold={j for j,x in enumerate(p['keys']) if x in q['truth']}
        A,B,L=[set(d[k]) for k in ('A_leaders','B_leaders','named')]
        paths={p['keys'][j][0] for j in base}
        pool=(A&B | A&L | B&L)-base
        local={j for j in (A|B)&L-base if p['keys'][j][0] in paths}
        all_missing=gold-base
        eligible=d['drop_order']
        victim=set(eligible[:1])
        assert (arms['full']!=arms['original'])==bool(pool and eligible)
        v['n']+=1
        v['n_targets']+=q['n']
        v['base_hits']+=len(base&gold)
        v['full_hits']+=len(set(arms['full'])&gold)
        v['available_but_omitted']+=len(all_missing)
        v['any_one_slot_oracle']+=int(bool(all_missing))
        v['omitted_in_pool']+=len(all_missing&pool)
        v['omitted_in_local']+=len(all_missing&local)
        v['active']+=int(bool(pool and eligible))
        v['full_incoming_hits']+=len((set(arms['full'])-base)&gold)
        v['disconnect']+=int(arms['full']!=arms['no_context'])
        if arms['full']!=arms['no_context']:
            v['diff_with_any_golden_challenger']+=int(bool(pool & gold))
            v['diff_two_winners_contains_gold']+=int(bool((set(arms['full'])^set(arms['no_context'])) & gold))
        if pool and eligible:
            v['eligible_with_golden_challenger']+=int(bool(pool&gold))
            v['eligible_victim_is_gold']+=int(bool(victim&gold))
            v['best_oracle_delta_no_skip']+=int(bool(pool&gold))-int(bool(victim&gold))
            v['best_oracle_delta_with_skip']+=int(bool(pool&gold) and not victim&gold)
            if pool&gold and not (set(arms['full'])-base)&gold:gap.append([iid,"could_prefer_other_eligible_candidate"])
            if victim&gold:gap.append([iid,"could_abstain_to_protect_original"])
    return dict(v,diagnostic_cases=gap)
split={
'all':sorted(P),
'development':[i for i in P if P[i]['split']=='development'],
'other_repos':[i for i in P if P[i]['split']!='development'],
'transfer':[i for i in P if P[i]['split']=='transfer'],
'minus_prior_22835':[i for i in P if P[i]['split']=='transfer' and i!='matplotlib__matplotlib-22835'],
}
out={k:inspect(v) for k,v in split.items()}
print(json.dumps(out,indent=2))

