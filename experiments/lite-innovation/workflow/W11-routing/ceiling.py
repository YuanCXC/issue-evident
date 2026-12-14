"""Post-hoc upper bounds. Never used to generate decisions, and not a learned model."""
import json
from collections import defaultdict
from route import HERE
def run():
    x=json.loads((HERE/'signal.json').read_bytes());y=json.loads((HERE/'score-data.json').read_bytes())
    out={}
    for tag,mask in [('all',False),('outside28',True)]:
        cells=defaultdict(lambda:[0,0,0,0]);base=0
        for f,r in zip(x,y):
            if mask and not r[0]:continue
            for a,(q,m,t) in enumerate(r[3:]):cells[tuple(f)][a]+=m.bit_count()
            base+=r[-1][1].bit_count()
        cap=sum(max(v) for v in cells.values())
        out[tag]=dict(six_bit_patterns=len(cells),fixed_D=base,best_posthoc_six_bit_policy=cap,headroom=cap-base)
        print(tag,out[tag])
    (HERE/'ceiling.json').write_text(json.dumps(out,indent=1)+'\n')
if __name__=='__main__':run()
