"""J3 cold / cross-version / repeat, with explicit processes and durable index publication."""
import sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import concurrent.futures as cf
import json
import os
import platform
import tempfile
import time
from reference import select,oracle,digest,pack,COMMIT,MANIFEST
from engine import ARMS
from persist import worker,read_cache,GEN

PILOT='66de15a72b13dfc8f5a86a70194ba12f2ae13bb47a2132f2868f452d80fb2996'
REPS=3
ORDER=('sha_lru','gated_ast','body','switch','blocks','lazy','surface','any','drift','rebuild')

def check():
    assert sys.version_info[:2]==(3,12) and sys.platform=='linux' and __debug__
    for ln in (HERE/'method.sha256').read_text().splitlines():
        h,p=ln.split()
        assert digest((HERE/p).read_bytes())==h,p

def run_child(a,path):
    # The controller compares bytes only after measuring the child from launch through exit.
    # The only Python code launched is this benchmark, not the input repositories.
    argv=[sys.executable,'-IB',str(HERE/'run.py'),'child',str(a),str(path)]
    rd,wr=os.pipe()
    actions=[(os.POSIX_SPAWN_DUP2,wr,1),(os.POSIX_SPAWN_CLOSE,rd),(os.POSIX_SPAWN_CLOSE,wr)]
    start=time.perf_counter_ns()
    pid=os.posix_spawn(sys.executable,argv,{'LC_ALL':'C.UTF-8'}, file_actions=actions)
    os.close(wr)
    with os.fdopen(rd,'rb') as f:
        output=f.read()
    got,status,usage=os.wait4(pid,0)
    wall_ns=time.perf_counter_ns()-start
    assert got==pid and os.waitstatus_to_exitcode(status)==0,'child benchmark failed'
    result=json.loads(output)
    user_ns=round(usage.ru_utime*1e9)
    kernel_ns=round(usage.ru_stime*1e9)
    result.update(cpu_ns=user_ns+kernel_ns,kernel_ns=kernel_ns,wall_ns=wall_ns,
                  rss_peak_KiB=usage.ru_maxrss,fs_inblocks=usage.ru_inblock,fs_outblocks=usage.ru_oublock)
    return pid,result

def verified(path,rec,arm,row,expected):
    b=(path/'index.bin').read_bytes()
    assert len(b)==rec['counts']['state_bytes']<=GEN
    assert not (path/'index.pending').exists()
    source,core,checksum,offset=read_cache(b,rec['seal'],arm,row['repo'])
    assert source==[row['repo'],row['commit'],row['snapshot'],row['sha']]
    assert checksum==rec['sha'] and len(core)==rec['counts']['serialized_bytes']
    assert core==expected.read_bytes(),'nonidentical reference bytes'
    # Post-measurement fail-closed check on malformed and wrong-generation inputs.
    for alternative,h in ((b[:32]+bytes([b[32]^1])+b[33:],rec['seal']),
                          (b,'0'*64)):
        try:
            read_cache(alternative,h,arm,row['repo'])
        except (AssertionError,ValueError):
            continue
        raise AssertionError('cache accepted wrong content or seal')
    rec['checks']=3

def execute(r,a,d,out,workers):
    check()
    assert 1<=workers<=4
    out.mkdir(parents=True,exist_ok=True)
    start=time.process_time_ns()
    jobs=select(r,a,d)
    assert digest(pack(jobs))==PILOT
    assert len(jobs)==6 and sum(map(len,jobs))==35
    precheck=json.loads((HERE/'opportunity.json').read_bytes())
    assert precheck['allow_timing'] and precheck['pilot']==PILOT
    assert precheck['method']==digest((HERE/'method.sha256').read_bytes())
    spec=dict(commit=COMMIT,manifest=MANIFEST,pilot=PILOT,n_repos=len(jobs),
              n_snapshots=sum(map(len,jobs)),n_transfers=sum(len(x)-1 for x in jobs),
              repeats=REPS,workers=workers,arms=ARMS,generation_cap=GEN,overlap_cap=2*GEN,
              python=platform.python_version(),machine=platform.machine(),selection_ns=time.process_time_ns()-start)
    print('J3',spec,flush=True)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        temp=Path(temp)
        def ref(i,j):
            return temp/f'{i}.{j}.idx'
        def make_reference(i):
            for j,row in enumerate(jobs[i]):
                ref(i,j).write_bytes(oracle(a,row))
        def group(i):
            rows=jobs[i]
            result=dict(repo=i,versions=len(rows),
                        elapsed_s=[0]+[v['date']-u['date'] for u,v in zip(rows,rows[1:])]+[0],
                        order=[],calls={k:[] for k in ARMS})
            spawns=set()
            for rep in range(REPS):
                k=(i+3*rep)%len(ORDER)
                order=ORDER[k:]+ORDER[:k]
                if rep==1:
                    order=order[::-1]
                result['order'].append(order)
                for arm in order:
                    trial=[]
                    with tempfile.TemporaryDirectory(dir=temp) as folder:
                        target=Path(folder)
                        previous=''
                        for j in [*range(len(rows)),len(rows)-1]:
                            row=rows[j]
                            (target/'request.json').write_bytes(pack([row,arm,previous]))
                            pid,rec=run_child(a,target)
                            spawns.add(pid)
                            verified(target,rec,arm,row,ref(i,j))
                            previous=rec['seal']
                            trial.append(rec)
                    result['calls'][arm].append(trial)
                print('group',i,'round',rep+1,'all arms checked',flush=True)
            result['distinct_processes']=len(spawns)
            # Fresh posix_spawn for every step; on this short pilot PIDs must also be distinct.
            assert len(spawns)==REPS*len(ARMS)*(len(rows)+1)
            return result
        order=[5,1,0,3,4,2]
        with cf.ThreadPoolExecutor(workers) as pool:
            list(pool.map(make_reference,order))
            print('independent reference ready',flush=True)
            groups=sorted(pool.map(group,order),key=lambda v:v['repo'])
    details=[]
    for g in groups:
        def fixed(trial):
            return [dict(sha=q['sha'],seal=q['seal'],counts={k:v for k,v in q['counts'].items()
                          if k not in ('disk_overlap_bytes','disk_generation_bytes')}) for q in trial]
        arms={}
        for arm,trials in g['calls'].items():
            standard=fixed(trials[0])
            assert all(fixed(trial)==standard for trial in trials)
            arms[arm]=standard
        details.append(dict(repo=g['repo'],versions=g['versions'],arms=arms))
    payload=pack(details)+b'\n'
    (out/'timings.json').write_bytes(pack(dict(spec=spec,groups=groups))+b'\n')
    (out/'structure.json').write_bytes(payload)
    print('sealed',digest(payload),flush=True)

if __name__=='__main__':
    assert __debug__
    if sys.argv[1]=='child':
        worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        execute(*map(lambda x:Path(x).resolve(),sys.argv[1:5]),int(sys.argv[5]))

