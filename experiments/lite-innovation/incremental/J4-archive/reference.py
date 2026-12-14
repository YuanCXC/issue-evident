"""Reassemble projected virtual plan receipts; never open source packets, labels or responses."""
import collections, hashlib, json, random, re, struct, sys
from pathlib import Path

SCOPE='60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7'
HASHES={
 'expanded/cohort.jsonl':'bafff4d2ef688256d96aa8eae9e1eb75bf1b6678da44e3aa20f9b93c855f01db',
 'results/cards.jsonl':'54a59ef9c71b79d4ad36a12f1030a6a3829e9d9779efe1898b80f604b6ea02f1',
 'results/Ccards.jsonl':'20a8801017c9eca0bee7bdeddbd4363bb1656be8382e55e463cf275c33ad3f21',
 'results/Dcards.jsonl':'638ab1123e46d83d672a0a51b2f8f417edeaf41da8f212e3218e7f973081da33',
 'results/Ecards.jsonl':'38c473b70372383ed34762a260ef5cc750c9413da6b69df0c31a2deb85109e94',
 'results/Fcards.jsonl':'26d11c2f3295b0d2eb47472e3225c6ff279c99b94c9525c1102eeea0613af9d7',
 'expanded/projections.jsonl':'a228bc83264928da4254145ec1c160eae053c3104d57c9e27953c4e38c62d1cb',
 'expanded/Hprojections.jsonl':'2dc270fd63a080f29299a27701814264c2628acfa3e812065d806d0d96b04505',
 'budget/Jchoices.jsonl':'d47f7a705e637488009ce891a8826db18f4fb536b700297160d27c8817dc6fa8',
 'budget/Kchoices.jsonl':'41e0e3cc64aad95946dc10fedcb692c3571f999d41bb20348d27120195aace9b',
 'budget/Lchoices.jsonl':'ebe8a1a04d5228e27389963897d42dbb9d96f6fd4b390f11c9f3c7bde34886d8',
 'budget/Mchoices.jsonl':'58a95536ce261b3d03da756751c07603879cb81cbe36a35078b90b38c53aea87',
}
CODES=('AB','C','D','E','F','G','H','J','K','L','M')
def sha(z):return hashlib.sha256(z).digest()
def checked(path,h):
    buf=path.read_bytes()
    assert sha(buf).hex()==h
    return buf

def rows(root,scope):
    assert __debug__
    allowed=set(json.loads(checked(scope,SCOPE)));assert len(allowed)==177
    by={bytes.fromhex(k):[] for k in allowed}
    for rel,h in HASHES.items():
        seen=set()
        for line in checked(root/rel,h).splitlines(keepends=True):
            tag=re.match(rb'^\{"iid":"([a-zA-Z0-9_.-]+)"',line[:120]);assert tag
            k=sha(b'AH|'+tag[1])
            if k.hex() not in allowed:continue
            assert k not in seen and line.endswith(b'\n')
            by[k].append(line);seen.add(k)
        assert seen==set(by)
    return {k:b''.join(by[k]) for k in sorted(by)}

def replace(old,minus,plus):
    a=set(old);b=set(minus);c=set(plus)
    assert len(a)==len(old) and b<=a and not c&a and len(c)==len(plus)
    return sorted((a-b)|c)

def project(raw):
    bind,*docs=map(json.loads,raw.splitlines())
    i=bind['iid'];base=docs[0]['base'];n=len(base)
    assert len(docs)==11 and n in (25,26) and bind['split']=='discovery'
    keys=[r[:2] for r in base];old=[r[2] for r in base]
    assert len(set(map(tuple,keys)))==n and all(x==sorted(set(x)) for x in old)
    order=list(range(n));random.Random('198-source-final-'+i).shuffle(order)
    roles=[]; prior={}; intern={}
    def add(name,ref,val,table):
        h,t=val
        assert len(h)==64 and 0<t<=bind['ref'][1] and len(table)==n
        assert all(ns==sorted(set(ns)) for ns in table)
        # Store the displayed order AND the original slot for every record.
        key=(batch,name);assert key not in prior;prior[key]=(val,table)
        ident=('/'.join(key)).encode('ascii')
        head=bytes((len(ident),))+ident+bytes((ref,))+struct.pack('<I',t)+bytes.fromhex(h)
        cells=[]
        for j in order:
            ns=table[j];q=(j,tuple(ns))
            if q not in intern:intern[q]=bytes((j,len(ns)))+struct.pack('<%dI'%len(ns),*ns)
            cells.append(intern[q])
        roles.append((head,tuple(cells)))
    for batch,r in zip(CODES,docs,strict=True):
        assert i==r['iid'] and r['split']=='discovery'
        if batch in CODES[:5]:
            assert [v[:3] for v in r['base']]==[v[:3] for v in base]
            assert r['initial']==bind['ref']
            add('initial',True,r['initial'],old)
            for name,val in r['final'].items():
                tab=old.copy()
                for js,e in r['edits'].items():
                    j=int(js);drop=e['drop'] if batch=='AB' else e['drop'][name]
                    tab[j]=replace(old[j],drop,e['add'][name])
                add(name,False,val,tab)
        elif batch in ('G','H'):
            cards=r['cards']
            assert [c['key'] for c in cards]==keys and [c['old'] for c in cards]==old
            assert prior['C','multi']==(bind['prep'],[c['start'] for c in cards])
            for name,val in r['cost'].items():
                if name in ('base','C','G'):
                    tag={'base':('AB','initial'),'C':('C','multi'),'G':('G','pair')}[name]
                    hv,tab=prior[tag];assert val==hv;add(name,True,val,tab)
                else:
                    tab=[replace(c['start'],c['drop'],c['add'][name]) if 'add' in c else c['start'] for c in cards]
                    add(name,False,val,tab)
        else:
            assert [c[0] for c in r['cards']]==keys
            hv,tab=prior['H','pair'];assert hv==r['H'] and tab==[c[1] for c in r['cards']]
            assert r['base']==bind['ref']
            add('H',True,hv,tab);add('base',True,r['base'],old)
            for name,v in r['arms'].items():
                t=[set(ns) for ns in tab]
                for j,z in r.get('removed',[]):t[j].remove(z)
                for j,z in v['added']:assert z not in t[j];t[j].add(z)
                assert sum(map(len,t))==v['budget'][0]
                add(name,False,[v['sha'],v['budget'][3]],[sorted(a) for a in t])
    assert len(roles)==81 and sum(h[h[0]+1] for h,c in roles)==18
    return roles

def endpoint(roles):
    return bytes((len(roles),len(roles[0][1])))+b''.join(h+b''.join(c) for h,c in roles)

def inspect(data):
    stats=collections.Counter();repos=set();worst=0;calls=0;matched=0
    sig=hashlib.sha256();allrepos=set()
    for key,raw in data.items():
        anchor=json.loads(raw.split(b'\n',1)[0])
        assert sha(('AH|'+anchor['iid']).encode())==key
        repo=anchor['repo'];allrepos.add(repo)
        roles=project(raw);bytes_out=endpoint(roles)
        sig.update(key+sha(raw)+sha(bytes_out))
        table=[cells for head,cells in roles]
        stats.update(dict(issues=1,source_bytes=len(raw),receipt_bytes=len(bytes_out),records=len(table),
            positions=len(table[0]),display_entries=sum(map(len,table)),unique_card_tables=len(set(table)),
            unique_prompt_sha=len(set(h[-32:] for h,c in roles)),
            visible_lines=sum(c[1] for row in table for c in row),
            unique_slot_orders=len(set(tuple(c[0] for c in row) for row in table))))
        refs=collections.defaultdict(set);tables=collections.defaultdict(set)
        for h,c in roles:
            refs[h[-32:]].add((h[-36:-32],c));tables[c].add(h[-36:])
        stats['hash_to_multiple_endpoints']+=sum(len(q)>1 for q in refs.values())
        stats['table_to_multiple_hashes']+=sum(len(q)>1 for q in tables.values())
        classes=collections.Counter()
        for col in zip(*table,strict=True):
            ids={};pat=bytes(ids.setdefault(v,len(ids)) for v in col)
            if len(ids)>1:classes[pat]+=1
        stats['varying_positions']+=sum(classes.values())
        stats['unique_nonconstant_partitions']+=len(classes)
        repeats=sum(classes.values())-len(classes)
        if repeats:repos.add(repo);matched+=1
        stats['shareable_nonconstant_positions']+=repeats
        worst=max(worst,len(raw)+len(bytes_out))
    stats.update(dict(shared_cases=matched,shared_repositories=len(repos),repositories=len(allrepos)))
    return dict(passed=(matched>=8 and len(repos)>=2),totals=dict(stats),maximum_return_bytes=worst,ordered_digest=sig.hexdigest())
if __name__=='__main__':
    print(json.dumps(inspect(rows(*map(Path,sys.argv[1:]))),sort_keys=True,indent=2))
