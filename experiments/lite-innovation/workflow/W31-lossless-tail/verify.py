"""Rebuild only whitelisted 194 branches; read data, never execute benchmark code."""
from collections import Counter, defaultdict
import gzip, hashlib, itertools, json, re, sys
from pathlib import Path
import tokenizers
H=Path(__file__).resolve().parent
META='d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'
INTERFACE='47cdfd14869b3e2177a791890020dc1a1efe83a31ebb8a8c0196cc7a1de4ec9e'
MODEL='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
def sha(x):return hashlib.sha256(x).hexdigest()
def checked(file,digest):
    x=file.read_bytes()
    if sha(x)!=digest:raise ValueError('input checksum mismatch')
    return x
def rr(groups):
    return (x for t in itertools.zip_longest(*groups) for x in t if x is not None)
def separate(p,base):
    lib=p['library']; n=len(p['bound']); k=len(p['fallback'])
    # Fallback comes first. All subsequent initial library entries are the same
    # ordered wide tail for every plan. Later entries are alternate excerpts.
    assert p['fallback']==list(range(k))
    ids={tuple(x['key']):i for i,x in enumerate(lib[:n])}
    assert len(ids)==n and set(ids)==set(map(tuple,p['bound']))
    refs=[ids[tuple(x['key'])] for x in lib]
    costs=[x['tokens'] for x in lib];assert all(type(x)==int and x>0 for x in costs)
    opts={x['id']:x['arms'] for x in p['options']}
    assert [tuple(x['options']) for x in p['plans']]==[q for a in range(1,4) for q in itertools.permutations(opts,a)]
    qs=[]; records={}; ci=Counter(); names=defaultdict(set); rawhash=set()
    for plan in p['plans']:
        assert set(plan['arms'])=={'one_hop','behavior'}
        for mode in ('one_hop','behavior'):
            ci['virtual']+=1
            picks=[opts[j][mode] for j in plan['options']]
            stream=itertools.chain(rr([x['heads'] for x in picks]),rr([x['rest'] for x in picks]+[p['fallback']]))
            rem=p['terminal_cap']-base
            used=set(); selected=[]
            for j in stream:
                if costs[j]<=rem and refs[j] not in used:
                    used.add(refs[j]); selected.append(j); rem-=costs[j]
            avoid=tuple(sorted(j-k for j in used if j>=k))
            budget=rem; part=[]
            for j in range(k,n):
                if costs[j]<=rem and j not in used:
                    part.append(j-k);selected.append(j); rem-=costs[j]
            qs.append([budget,avoid,part])
            rec=plan['arms'][mode]
            if rec is None:
                assert len(selected)<10
                ci['null']+=1;continue
            # No tail truncation is silently accepted: the full ordered pack must match.
            assert len(selected)>=10 and selected==rec['cards']
            order=tuple(selected); outputs=(rec['input'],rec['sha256'])
            assert records.setdefault(order,outputs)==outputs
            assert p['terminal_cap']-rem==rec['input']<=p['terminal_cap']
            ci['accepted']+=1
            names[tuple(refs[j] for j in order)].add(rec['sha256'])
            rawhash.add(rec['sha256'])
    ci['unique_order']=len(records)
    ci['unique_hash']=len(rawhash)
    ci['unique_function_key_order']=len(names)
    ci['ambiguous_function_key_orders']=sum(len(v)>1 for v in names.values())
    ci['unrepresented_digests_by_key_only']=sum(len(v)-1 for v in names.values())
    return records, [costs[k:n],qs], ci
def run(P,M,T,I,D):
    if not __debug__ or tokenizers.__version__!='0.22.1':raise ValueError('Python assertions and tokenizers==0.22.1 required')
    meta=json.loads(checked(M,META));assert len(meta)==263
    system=json.loads(checked(I,INTERFACE))['request_config']['system']
    first='<|im_start|>system\n'+system+'<|im_end|>\n<|im_start|>user\n'
    last='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
    tok=tokenizers.Tokenizer.from_str(checked(T,MODEL).decode())
    enc=lambda x:tok.encode(x,add_special_tokens=False).ids
    def batch(xx):return [a.ids for a in tok.encode_batch_fast(xx,add_special_tokens=False)]
    E=enc(last);stats=Counter();work=[]
    for nn,iid in enumerate(sorted(meta,key=lambda x:sha(('W31.'+x).encode())),1):
        assert re.fullmatch(r'[A-Za-z0-9._-]+',iid)
        dig,_,_,snapshot,_=meta[iid]
        p=json.loads(gzip.decompress(checked(P/(iid+'.json.gz'),dig)))
        assert p['iid']==iid and p['snapshot_id']==snapshot
        pre=p['terminal_prefix']; lib=p['library']
        base=enc(first+pre+last); left=enc(first+pre)
        assert left+E==base
        records, tasks, counts=separate(p,len(base));work.append(tasks)
        stats.update(counts);stats['cases']+=1
        stats['active_cases']+=int(bool(records))
        stats['masks_slots']+=1+max(tasks[0],default=0)
        stats['prefix_bytes']+=len((first+pre+last).encode())
        texts=[x['text'] for x in lib]
        cache=batch(texts)
        stats['library_cards']+=len(texts)
        stats['library_bytes']+=sum(len(t.encode()) for t in texts)
        assert all(x['tokens']==len(v) for x,v in zip(lib,cache,strict=True))
        orders=sorted(records)
        for off in range(0,len(orders),32):
            keys=orders[off:off+32]
            raw=[pre+''.join(texts[j] for j in order) for order in keys]
            wrapped=[first+s+last for s in raw]
            actual=batch(wrapped)
            for order,string,full,ids in zip(keys,raw,wrapped,actual,strict=True):
                length,digest=records[order]
                assert sha(string.encode())==digest and len(ids)==length
                stats['verified_digests_and_lengths']+=1
                rebuilt=left+list(itertools.chain.from_iterable(cache[j] for j in order))+E
                assert rebuilt==ids
                stats['identical_segmented_token_vectors']+=1
                stats['encoded_tokens_full']+=length
                stats['encoded_bytes_full']+=len(full.encode())
                stats['rendered_cards_full']+=len(order)
        if nn%30==0:print('verified:',nn,stats['unique_order'],flush=True)
    assert stats['cases']==263 and stats['virtual']==67130 and stats['unique_order']==54346
    assert stats['verified_digests_and_lengths']==stats['identical_segmented_token_vectors']==54346
    output=json.dumps(work,separators=(',',':')).encode()
    D.mkdir(exist_ok=True,parents=True)
    (D/'workload.json').write_bytes(output)
    z={'numbers':dict(stats),'workload_sha256':sha(output),'model_requests':0}
    (D/'verification.json').write_text(json.dumps(z,sort_keys=True,indent=2)+'\n',encoding='utf8')
    print(json.dumps(z,sort_keys=True))
if __name__=='__main__':run(*map(Path,sys.argv[1:]))

