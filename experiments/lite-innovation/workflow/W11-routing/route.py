"""Choose one intact archived route for each anonymous issue, with no access to targets."""
from pathlib import Path
import json
HERE=Path(__file__).resolve().parent
def route(signals):
    gate,pair,one,no_file,no_link,consensus=signals
    def choose(p=pair,g=gate,h=one):
        if g:return 3
        if p:return 0
        return 2 if h else 1
    return dict(full=choose(),minus_file=choose(no_file),minus_same_plan=choose(no_link),
                minus_middle=choose(h=False),minus_gate=choose(g=False),
                simple=choose(consensus,h=True),fixed_200=0,fixed_205=1,fixed_208=2,fixed_214D=3)
def sequence():
    x=json.loads((HERE/'signal.json').read_bytes())
    assert len(x)==299 and all(len(z)==6 and set(z)<={0,1} for z in x)
    return [route(z) for z in x]
if __name__=='__main__':
    rows=sequence()
    print('Chosen counts in order 200, 205, 208, 214-D')
    for a in rows[0]:print(a,[sum(r[a]==b for r in rows) for b in range(4)])
