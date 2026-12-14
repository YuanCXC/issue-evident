"""Check count bounds on de-identified summaries; no terminal answers are generated."""
from pathlib import Path
import json
from itertools import product
data = json.loads(Path(__file__).with_name('summary.json').read_bytes())
caps, observed = zip(*data['instances'])
assert sum(data['partition'].values()) == 299
assert len(caps) == data['partition']['uncached_active'] == 9
assert sum(caps) == 13 and sum(observed) == 11
assert data['scanned']['files'] == sum(data['scanned']['by_type'].values()) == 59
assert data['scanned']['found'] == data['new_model_calls'] == 0
differences = []
for case in product(*(range(x+1) for x in caps)):
    d = sum(observed)-sum(case)
    differences.append(d)
    for pos in range(len(caps)+1):
        seen = sum(case[:pos])
        upper = sum(observed)-seen
        lower = upper-sum(caps[pos:])
        assert lower <= d <= upper
        if sum(caps[:pos])-seen >= 3:
            assert lower > 0
        if seen >= 11:
            assert upper <= 0
assert len(differences) == data['outcome_vectors']
assert [min(differences),max(differences)] == data['bounds_D_minus_E']
assert [data['D']-max(differences),data['D']-min(differences)] == data['bounds_E']
print('W9: verified',len(differences),'count vectors; D-E',data['bounds_D_minus_E'])
