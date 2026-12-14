"""Static provenance + rank-only projection. Never run original retrieval code."""
from pathlib import Path
import json,hashlib,re,sys
ROOT=Path(__file__).resolve().parent
COMMIT='e136f62d289b4b92af3a233667f77d8f6e83e987'
PINS={
 'git-tree.json':'a59d08bb30b345b3808f442931e61b6d749d8aa866d3e45d7d6a22b3e8b6ccd3',
 'retrieval/lineage.json':'d04c41e63f8a1b4b9b62122952d384c8dd9e14ec01d3ff33095dc8a5bac77903',
 'retrieval/pool.jl':'6e14b8b8e32f8c5b7ec9c7d771d8cfb996ebb50b53e5c6f8c6f15a8fdf95c347',
 'retrieval/build.py':'1944310fffec24d65759ae14986d9b2befd661b1dd339ae36d9233c3df98032e',
 'retrieval/features.py':'508c2eeaa367345661d0ccefbcf2883be072ca4b1f6acc1c73c2c0320208f1f5',
 'spool/experiments/004-full-coverage-necessity/code/coverage004.py':'ab0bc4c487a6b22cea7dd4bfffdc12bc78548ae7eda4af04b87e42d535c4adce',
 'spool/experiments/044-curaloc-route-equivalence/README.md':'856ae659d70344bbf0a1abc1234389219129c9f15c501560ddd721c81660a59b',
 'spool/experiments/045-curaloc-model-prompt/analyse.py':'5d0fb6a4cbc5b14c43f304cdaf3e83c1f6e8be72a055049bfe90e986513c64be',
 'spool/scripts/2026-11-19-s1-file-window-coverage.py':'34dc0063e0fa6dc25da20021f64cacf7dd7d34f463bc5c82fcb49b84661edf13'}
NAMES=['fifth','A0_four','A1_no_content','A2_no_path','A3_no_symbol','A4_no_prf',
       'B1_two_cp','B2_two_cs','B3_two_ps','B4_single_content','B5_single_symbol']
def h(b):return hashlib.sha256(b).hexdigest()
def main(base):
    def get(name):
        b=(base/name).read_bytes()
        assert h(b)==PINS[name],name
        return b
    whitelist=(ROOT/'scope_ah.json').read_bytes()
    assert h(whitelist)=='60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7'
    scope=set(json.loads(whitelist));assert len(scope)==177
    tree=json.loads(get('git-tree.json'))
    assert tree['sha']==COMMIT and not tree['truncated']
    index={x['path']:x['sha'] for x in tree['tree'] if x['type']=='blob'}
    cache=sum(p.rsplit('/',1)[-1]=='file-statistics.sqlite3' for p in index)
    assert cache==0
    definitions={}
    for name in PINS:
        if not name.startswith('spool/'):continue
        b=get(name);p=name[6:]
        assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==index[p]
        definitions[p]=index[p]
    trace=json.loads(get('retrieval/lineage.json'));assert trace['commit']==COMMIT
    recorded=[p for p in trace['inputs'] if p.startswith(('runs/s1-file-selection/044-','runs/s1-file-selection/045-'))]
    assert len(recorded)==4 and all(trace['inputs'][p]==index[p] for p in recorded)
    # Prove the input columns are the fifth route followed by sorted 044 arms.
    assert b"if k!='F0_function'" in get('retrieval/build.py')
    assert b'pos(routes[k],p) for k in sorted(routes)' in get('retrieval/features.py')
    assert b'[[pos(m,p),*ranks]' in get('retrieval/features.py')
    note=get('spool/experiments/044-curaloc-route-equivalence/README.md')
    assert all(k.encode() in note for k in NAMES[1:])
    rows={}
    for line in get('retrieval/pool.jl').splitlines():
        ident=re.search(br'"iid":"([A-Za-z0-9_-]+)"',line)
        assert ident
        i=ident[1]
        if h(b'AH|'+i) not in scope:continue
        assert b'"skip":false' in line
        # Extract only the 11 integer ranks. Skip path strings and all other feature arrays.
        body=line.split(b'"obs":[',1)[1].split(b'],"skip":',1)[0]
        cols=re.findall(br'\[\[([0-9]+(?:,[0-9]+){10})\],\[',body)
        assert 10<=len(cols)<=50 and len(cols)==body.count(b'[[')
        rank=[list(map(int,c.split(b','))) for c in cols]
        for vals in zip(*rank):
            observed=[v for v in vals if v]
            assert len(observed)==len(set(observed))
        tag=h(b'SV6|'+i)
        assert tag not in rows
        rows[tag]=rank
    assert len(rows)==177
    print(json.dumps(dict(commit=COMMIT,cache_entries=cache,code_blob_ids=definitions,
               origin_rank_artifacts=len(recorded),names=NAMES,rows=[rows[t] for t in sorted(rows)]),
               separators=(',',':'),sort_keys=True))
if __name__=='__main__':
    assert __debug__ and len(sys.argv)==2
    main(Path(sys.argv[1]))

