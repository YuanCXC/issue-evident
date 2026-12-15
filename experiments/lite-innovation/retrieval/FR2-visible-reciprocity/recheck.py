"""Anonymous FR2 order-equivalence replay; Python 3.12 standard library, offline."""
from collections import Counter
import hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
H='ad9b0c14a2fb3336823a4560fce0f7fb426b4ee60884684821c7f8a9fca9a449'
METHODS='FRBQTLSGP'
MAIN='FRBLSGP'
EVENTS=('new','different','both_changed','only_full','only_arm','both_same')
def check(obj):
    if not obj:raise ValueError('invalid aggregate or inconsistent class data')
def parse(f):
    return json.loads((ROOT/f).read_bytes())
def first_hit(order,required):
    return next((cls for cls,flags in order if (flags&required)==required),0)
def choose(pattern):
    regular,extra,rank,lex,paired=pattern
    ids=set(rank)
    check(sorted(rank)==sorted(lex)==list(range(1,len(rank)+1)))
    check(len(set(paired))==len(paired) and set(paired)=={k for k,f in regular if f&2})
    for order in (regular,extra):
        check(len(order)==len(set(map(tuple,order))))
        check(all(k in ids and f in range(8) for k,f in order))
    d={'F':first_hit(regular,6),'R':first_hit(regular,2),'B':first_hit(regular,4),
       'Q':first_hit(extra,6),'T':first_hit(regular,7)}
    for key,seq in (('L',lex),('G',rank),('P',paired)):
        d[key]=seq[0] if d['F'] else 0
    d['S']=first_hit(regular,0) if d['F'] else 0
    check(set(d.values())-{0}==ids)
    return d
def tally(patterns):
    by_arm={a:Counter()for a in METHODS}
    diagnostic=Counter()
    used=set()
    for n,p in patterns:
        check(type(n)is int and n>0)
        key=json.dumps(p);check(key not in used);used.add(key)
        s=choose(p);f=s['F']
        for a,v in s.items():
            bits=(bool(v),f!=v,bool(f and v and f!=v),bool(f and not v),bool(v and not f),bool(f and f==v))
            check(int(bits[1])==sum(map(int,bits[2:5])))
            for k,b in zip(EVENTS,bits):by_arm[a][k]+=n*int(b)
        switches=[bool(f and s[a] and s[a]!=f)for a in 'RB']
        diagnostic['both_direct']+=n*int(all(switches))
        diagnostic['either_direct']+=n*int(any(switches))
    return by_arm,dict(diagnostic)
def budgets(m):
    for k,n in m.items():
        check(len(k)==5 and set(k)<={'0','1'}and type(n)is int and n>0)
        check(not k.endswith('01'))
    return {
        'cumulative':[sum(n for k,n in m.items()if '0'not in k[:i])for i in range(5)],
        'exact_before_limits':sum(n for k,n in m.items()if k[-1]=='1'),
        'exact_after_limits':m.get('11111',0)
    }
def main():
    check(hashlib.sha256((ROOT/'PLAN.md').read_bytes()).hexdigest()==H)
    check((ROOT/'prelock.sha256').read_text().strip()==H+'  PLAN.md')
    x=parse('totals.json');patterns=parse('classes.json')
    original,*masks,kept=x['study']
    check(original==177 and masks==[6,28,83,4] and original-sum(masks)==kept==sum(n for n,p in patterns))
    a,b=tally(patterns);counts={};miss=[];costs={}
    check(set(x['arms'])==set(METHODS))
    for tag in METHODS:
        old,new,dist=x['arms'][tag]
        check(len(old)==len(new)==4 and all(0<=v<=u for v,u in zip(new,old)))
        check(set(dist)==set(EVENTS)|{'exact_same_tokens'})
        check(all(v==sorted(v)and all(type(i)is int and i>0 for i in v)and len(v)<=x['groups']for v in dist.values()))
        check(all(sum(dist[k])==a[tag][k]for k in EVENTS))
        check(sum(dist['exact_same_tokens'])<=a[tag]['new'])
        counts[tag]={k:[sum(v),len(v)]for k,v in dist.items()}
        costs[tag]={'old':old,'new':new}
        criterion='new' if tag=='F'else'both_changed'
        nt,nr=counts[tag][criterion]
        if tag in MAIN and (nt<6 or nr<2):miss.append(tag)
    raw,blocked,empty=x['inventory']
    check(raw-blocked-empty==sum(x['fit'].values()))
    check(all(x['fit'].get(k,0)>=n for k,n in x['complete'].items()))
    for tag in 'LSGP':
        check(costs[tag]['old']==costs['F']['old'] and counts[tag]['new']==counts['F']['new'])
    report={'scope':x['study'],'aggregate_input_estimates':x['total_input'],
            'budget':budgets(x['fit']),'complete_witness_budget':budgets(x['complete']),
            'arms':counts,'costs':costs,'direct_overlap':b,'failed_primary':miss,'gate':not miss}
    print(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True))
if __name__=='__main__':main()

