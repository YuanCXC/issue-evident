"""SV1 integrity & anonymous accounting check. This does not rebuild rankings."""
from pathlib import Path
from collections import Counter
import hashlib,json,re
assert __debug__
base=Path(__file__).resolve().parent
for file in ['plan.sha256','code.sha256','seal.sha256','MANIFEST.sha256']:
    for line in (base/file).read_text(encoding='utf-8').splitlines():
        digest,name=line.split()
        assert re.fullmatch(r'[\w.-]+',name)
        assert hashlib.sha256((base/name).read_bytes()).hexdigest()==digest,name
data=json.loads((base/'observe.json').read_bytes())
assert data['scope']==hashlib.sha256((base/'scope_ah.json').read_bytes()).hexdigest()
assert data['version']=='e136f62d289b4b92af3a233667f77d8f6e83e987'
assert len(data['rows'])==len(set(json.loads((base/'scope_ah.json').read_bytes())))==177
total=Counter()
for r in data['rows']:
    assert sorted(r)==['counts','decision_hash']
    assert re.fullmatch('[0-9a-f]{64}',r['decision_hash'])
    z=r['counts']; total.update(z)
    assert all(type(v)==int and v>=0 for v in z.values())
    assert sum(v for k,v in z.items() if k.startswith('case_'))==1
    assert z['tasks']==z['D_validated']==z['visible_tasks']==1
    assert z['primary']==z['visible_indexed']+z['opaque']
    assert z['D_views']==z['visible_views']==5
    assert z['D_nonempty']==int(z['D_entries']>0)
    assert z['D_competing']==int(z['D_entries']>1)
    assert z['prior']+6==z['D_slots']
    assert z['D_original_moves']<=z['D_nonempty']
    assert z['D_tie_cases']<=z['D_competing'] and z['D_top_tie_cases']<=z['D_tie_cases']
    if z.get('case_complete'):
        assert z['whole_views']==5 and z['whole_tasks']==1
        assert z['whole_indexed']==z['primary'] and z['opaque']==0
        assert z['exact_historical_tasks']==(1-z['history_vs_rebuilt_order'])
        assert z['exact_historical_defs']==z['primary']*z['exact_historical_tasks']
        assert z['whole_eligible_tail']+z['prior']==z['whole_indexed']
    for family in ['whole','visible','D']:
        if family=='whole' and not z.get('case_complete'):continue
        for arm in (['keyed','path','round12'] if family!='D' else ['keyed','path']):
            for what in ('order','at1','at6','at6_new'):
                assert z[family+'_'+arm+'_'+what]==0
        if family!='D':
            assert z[family+'_tied_cut']==z[family+'_arrival_at6']
            assert z[family+'_tied_first']==z[family+'_arrival_at1']
            assert z[family+'_tied_any']==z[family+'_arrival_order']
    assert z['D_tie_cases']==z['D_arrival_order']
    assert z['D_top_tie_cases']==z['D_arrival_at1']
assert dict(total)==data['total']
for k in ('tasks','primary','case_complete','exact_historical_tasks','exact_historical_defs',
          'whole_keyed_order','whole_arrival_order','whole_arrival_at6',
          'visible_keyed_order','visible_arrival_at6','D_entries','D_nonempty','D_competing',
          'D_keyed_order','D_arrival_order','D_arrival_at1_identity','D_validated'):
    print(k,total[k])
print('SHA256 and anonymous accounting checks passed.')

