"""SV2. No label or reply files; run with Python 3.12 and tokenizers 0.22.1."""
import sys,argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from probe import *
from tokenizers import Tokenizer
def cardobj(c,n):
    return dict(id='LOC_'+chr(65+n),path=c['key'][0],qname=c['key'][1],
                lines=c['source_lines'],source=body(c))
def meter(tok,iface):
    head='<|im_start|>system\n'+iface['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
    end='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
    def size(s):return len(tok.encode(s,add_special_tokens=False).ids)
    def check(i,issue,lib,table,n,idx):
        table=table[:];table[n]=idx
        assert len({tuple(lib[k]['key']) for k in table})==len(table)
        cards=[cardobj(lib[k],p) for p,k in enumerate(table)]
        b=cards[n];random.Random('198-source-final-'+i).shuffle(cards)
        msg=iface['instruction']+js(dict(issue=issue,candidates=cards))
        return h(msg.encode()),(len(b['lines']),size(b['source']),size(js(b)),size(head+msg+end))
    return check
def strength(facts):
    return (-sum(z[0] in {'message','diagnostic','frame'} for z in facts),
            -sum(z[0]=='literal' for z in facts),-len(facts))
def one2(i,p,q,f,ex,ins,archive,meta,check):
    c=Counter(tasks=1)
    ranks={j:n for n,j in enumerate(q['with_evidence'])}
    facts={int(j):set(map(tuple,v)) for j,v in f['checked_new'].items()}
    order=sorted(facts,key=lambda j:(strength(facts[j]),ranks[j]))
    assert order==f['orders']['D']
    if not order:return c,None
    c['active']=1; top=[j for j in order if strength(facts[j])==strength(facts[order[0]])]
    if len(top)<2:return c,None
    c['tie']=1;c['entries']=len(top)
    F=Counter(x for j in top for x in facts[j])
    unique={j:sum(F[x]==1 for x in facts[j]) for j in top}
    c['different_fact_sets']=int(len({frozenset(facts[j]) for j in top})>1)
    c['has_exclusive']=int(max(unique.values())>0)
    c['different_exclusive_counts']=int(len(set(unique.values()))>1)
    c['exclusive_entries']=sum(unique[j]>0 for j in top)
    c['maximum_change_before_budget']=int(max(unique.values())>unique[top[0]])
    D=f['arms']['D'];ref=D['table'];pop=D['move']
    assert pop and ref[pop['slot']]==pop['new']
    if pop['new']!=top[0]:c['winner_not_first']=1;return c,None
    n=pop['slot'];lib=p['library']+ex
    assert len({tuple(lib[j]['key']) for j in top})==len(top)
    if not all(safe(lib[j]['key'][0]) for j in top):c['abstain']=1;return c,None
    c['assessed']=1
    issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
    option={j:check(i,issue,lib,ref,n,j) for j in top}
    hb,cap=option[top[0]]; assert (hb,cap[-1])==(D['sha256'],D['estimate'])
    eligible=[j for j in top if all(a<=b for a,b in zip(option[j][1],cap))]
    c['fitting_rivals']=len(eligible)-1;c['fit_decisions']=len(eligible)>1
    c['exact_spend_rivals']=sum(option[j][1]==cap for j in eligible)-1
    c['fit_exclusive_variation']=len({unique[j] for j in eligible})>1
    docs=[(tuple(lib[j]['key']),ranks[j],body(lib[j])) for j in eligible]
    Q=set(terms(issue));bm=scores(docs,Q) if len(eligible)>1 else {docs[0][0]:0}
    choices=dict(full=max(eligible,key=lambda j:unique[j]),original=eligible[0],
      no_exclusive=max(eligible,key=lambda j:len(facts[j])),
      lexical=max(eligible,key=lambda j:len(Q&set(terms(lib[j]['key'][1]+'\n'+body(lib[j]))))),
      bm25=max(eligible,key=lambda j:bm[tuple(lib[j]['key'])]),
      canonical=min(eligible,key=lambda j:tuple(lib[j]['key'])))
    assert choices['original']==choices['no_exclusive']==pop['new']
    for arm,j in choices.items():
        c['different_'+arm]=int(j!=choices['full'])
    return c,sha([i,sorted(unique.items()),sorted(option.items()),choices])
def main2():
    ap=argparse.ArgumentParser()
    for k in ('tree','cohort','repo','tokenizer'):ap.add_argument(k,type=Path)
    a=ap.parse_args();a.limit=None;a.snap=Path('.')
    assert h(a.tokenizer.read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
    tok=Tokenizer.from_file(str(a.tokenizer))
    iface=json.loads((a.repo/INSTR).read_bytes())
    check=meter(tok,iface);rows=[];total=Counter()
    for args in prepare(a):
        c,z=one2(*args,check)
        total.update(c)
        if c['tie']:rows.append([c,z])
    print(json.dumps(dict(total=total,rows=rows),sort_keys=True,indent=2))
if __name__=='__main__':main2()

