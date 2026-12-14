"""Same-step identifier memoization, identical scope on SHA / fixed / drift."""
from functools import lru_cache
import methods as base
from time import process_time_ns as cpu, perf_counter_ns as wall
ARMS=('sha','fixed_m','drift','sha_m','fixed','drift_m')
plain=base.words

@lru_cache(maxsize=8192)
def decomposed(raw):
    lowered=raw.lower()
    return (lowered,*(part for part in base.CAMEL.sub(r'\1_\2',raw).lower().split('_') if len(part)>1 and part!=lowered))

def memo_words(s):
    for raw in base.TOKEN.findall(s):
        if 1<len(raw)<=90:
            yield from decomposed(raw)

def step(a,row,arm,old):
    startw,startc=wall(),cpu()
    method,_,memo=arm.partition('_')
    if memo:
        assert decomposed.cache_info().currsize==0
        base.words=memo_words
    else:
        base.words=plain
    out,state,v=base.step(a,row,method,old)
    if memo:
        ci=decomposed.cache_info()
        v['counts'].update(token_hits=ci.hits,token_misses=ci.misses,token_slots=ci.currsize)
        decomposed.cache_clear()
    total=cpu()-startc
    v['timers']['wrapper']=total-v['cpu_ns']
    v['cpu_ns']=total
    v['wall_ns']=wall()-startw
    return out,state,v

