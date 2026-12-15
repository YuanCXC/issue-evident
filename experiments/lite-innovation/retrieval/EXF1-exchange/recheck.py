"""Recheck EXF1 aggregates. Optional unary input checks the post-hoc partition."""
import collections,json,sys
from pathlib import Path
from hashlib import sha256
here=Path(__file__).resolve().parent
assert __debug__
r=json.loads((here/'aggregate.json').read_text())
a=json.loads((here/'agreement.json').read_text())
assert r['discovery']==177 and r['guarded']==6 and r['eligible']==[171,12]
assert r['labels']==False and r['model_calls']==0
m=r['comparison']['matched'];o=r['comparison']['open']
for table in (m,o):
    for k,v in table.items():
        ns={p:c[0] for p,c in v.items()}
        assert all(0<=c[1]<=min(12,c[0]) for c in v.values())
        assert ns['both_different']+ns['both_same']+ns['F_only']+ns['other_only']+ns['neither']==171
        assert ns['both_different']+ns['both_same']+ns['F_only']==r['facts']['accepted'][0]
        assert ns['both_different']+ns['both_same']+ns['other_only']==ns['change']
        assert ns['both_different']+ns['F_only']+ns['other_only']==ns['different']
assert o['U']['other_only']==r['facts']['rejected']
assert o['U']['change']==r['facts']['ungated_change']
def enough(x,n=6,g=2):return x[0]>=n and x[1]>=g
rules={'F':enough(m['F']['change'],8),'U':enough(o['U']['different'])}
rules.update({k:enough(m[k]['both_different'])for k in 'DCE'})
rules.update({k:enough(m[k]['both_different'],1,1) for k in 'LRP'})
steps={k:enough(m[k]['both_different'])for k in 'HJ'}
assert rules==r['primary'] and all(rules.values())==r['primary_gate']==False
assert steps==r['single_step'] and all(steps.values())==r['single_step_gate']==False
assert set(a)=={'00','01','10','11'} and sum(a.values())==m['F']['change'][0]
assert a['00']+a['01']==m['C']['both_different'][0] and a['00']+a['10']==m['H']['both_different'][0]
assert all(m[k]['change']==m['F']['change'] for k in 'CH')
if len(sys.argv)>1:
    assert len(sys.argv)==2
    sys.path.insert(0,str(here))
    from exf1 import PIN,aggregate
    x=Path(sys.argv[1]).read_bytes()
    assert sha256(x).hexdigest()==PIN
    rr,rows=aggregate(x);assert rr==r
    cnt=collections.Counter()
    for row in rows:
        y=row['matched']
        if y['F']!=9:cnt[''.join(str(int(y['F']==y[k])) for k in 'CH')]+=1
    assert all(cnt[k]==a[k] for k in a)
print('Verified: primary and one-step gates did not pass. No labels.')
