"""J1-S additional paired pilot. Python 3.12, stdlib only. No archive extraction to disk."""
import sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
sys.path.insert(1,str(HERE.parent))
import concurrent.futures as cf
import json
from collections import Counter
import platform
import resource
import subprocess
import tempfile
import time
import gc
from reference import select, oracle, digest, pack, COMMIT, MANIFEST, CAP
from extra import step,ARMS
PILOT='2a9f04409ef3df7907fece307525a7159eeeeb785119b2528c3531e5f3335f05'
REPS=3

def check():
    assert sys.version_info[:2]==(3,12) and __debug__
    for ln in (HERE/'method.sha256').read_text().splitlines():
        h,p=ln.split()
        assert digest((HERE/p).read_bytes())==h,p

def private(directory, repo, idx):
    return directory/f'{repo}-{idx}.ref'

def run_child(a, temp, group, arm):
    check()
    jobs=json.loads((temp/'pilot.json').read_bytes())
    assert digest(pack(jobs))==PILOT
    rows=jobs[group]
    if arm=='oracle':
        for idx,row in enumerate(rows):
            b=oracle(a,row)
            private(temp,group,idx).write_bytes(b)
            del b
        print('[]')
        return
    assert arm in ARMS
    records=[]
    cache=({}, {})
    gc.collect()
    for idx in (0,1,2,2):
        row=rows[idx]
        out,cache,measured=step(a,row,arm,cache)
        # ru_maxrss is the process high-water mark; byte verification uses <= 128 KiB extra read buffers.
        measured['rss_peak_KiB']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        with private(temp,group,idx).open('rb') as f:
            mv=memoryview(out)
            for offset in range(0,len(out),65536):
                assert mv[offset:offset+65536]==f.read(65536),'unequal to reference'
            assert not f.read(1)
            mv.release()
        del out
        records.append(measured)
    print(json.dumps(records,sort_keys=True,separators=(',',':')))

def run(r,a,d,out,workers):
    check()
    assert 1<=workers<=4
    out.mkdir(parents=True,exist_ok=True)
    t0=time.process_time_ns()
    jobs=select(r,a,d)
    assert digest(pack(jobs))==PILOT
    prep=time.process_time_ns()-t0
    spec=dict(commit=COMMIT,manifest=MANIFEST,pilot=PILOT,n_repos=len(jobs),n_snapshots=3*len(jobs),
              steps=['cold','warm1','warm2','repeat'],repeats=REPS,workers=workers,arms=ARMS,
              cap=CAP,python=platform.python_version(),machine=platform.machine(),
              os=platform.system(),selection_cpu_ns=prep)
    print('J1-S',spec,flush=True)
    with tempfile.TemporaryDirectory(dir=out) as td:
        temp=Path(td)
        (temp/'pilot.json').write_bytes(pack(jobs))
        def work(item):
            group,arm=item
            argv=[sys.executable,'-IB',str(HERE/'bench.py'),'child',str(a),str(temp),str(group),arm]
            res=subprocess.run(argv,check=True,capture_output=True,text=True)
            return json.loads(res.stdout)
        def batch(group):
            dates=[x['date'] for x in jobs[group]]
            z=dict(repo=group,elapsed_s=[0,dates[1]-dates[0],dates[2]-dates[1],0],order=[],calls={arm:[] for arm in ARMS})
            work((group,'oracle'))
            for rep in range(REPS):
                k=(group+2*rep)%len(ARMS)
                rotated=ARMS[k:]+ARMS[:k]
                z['order'].append(rotated)
                for arm in rotated:
                    records=work((group,arm))
                    z['calls'][arm].append(records)
                print('checked group',group,'round',rep+1,flush=True)
            assert len({tuple(q['sha'] for q in trial) for trials in z['calls'].values() for trial in trials})==1
            return z
        with cf.ThreadPoolExecutor(workers) as pool:
            records=sorted(pool.map(batch,[8,2,0,1,6,7,5,4,3]),key=lambda g:g["repo"])
    data=dict(spec=spec,groups=records)
    det=[dict(repo=g['repo'],elapsed_s=g['elapsed_s'],arms={
         arm:[dict(sha=row['sha'],counts=row['counts']) for row in trials[0]]
         for arm,trials in g['calls'].items()}) for g in records]
    for g in records:
        for arm,trials in g['calls'].items():
            assert all([r['counts'] for r in trial]==[r['counts'] for r in trials[0]] for trial in trials)
    (out/'structure.json').write_bytes(pack(det)+b'\n')
    (out/'timings.json').write_bytes(pack(data)+b'\n')
    print('verified and sealed',digest(pack(det)+b'\n'),flush=True)

if __name__=='__main__':
    if sys.argv[1]=='child':
        run_child(Path(sys.argv[2]),Path(sys.argv[3]),int(sys.argv[4]),sys.argv[5])
    else:
        run(*map(lambda s:Path(s).resolve(),sys.argv[1:5]),int(sys.argv[5]))

