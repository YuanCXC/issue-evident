"""Measure exact independent archive -> raw source rows plus complete ordered endpoint receipts."""
from pathlib import Path
import sys,resource,os,time,json,hashlib,platform,tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from codec import METHODS,Reader,build,frame
from reference import sha,rows,endpoint,project
from time import perf_counter_ns as wall,process_time_ns as cpu
import sqlite3,zstandard,zlib

HERE=Path(__file__).resolve().parent
SIG='23b820c7da7d08743ee0706a7720d0c789f84aa7f15d6a5c5368a1f5a5d6bfd5'
SIZE=16580035+13454108+177*4
REPS=3
def order(rep):
    names=list(METHODS)
    if rep==1:return names[::-1]
    if rep==2:return names[5::2]+names[1:5:2]+names[6::2]+names[:6:2]
    return names

def iostats():
    fields=('rchar','wchar','syscr','syscw','read_bytes','write_bytes')
    pairs=[s.split(':') for s in Path('/proc/self/io').read_text().splitlines()]
    return {k:int(v) for k,v in pairs if k in fields}
def execute(phase,m,loc,rep,anchor,inputs):
    resource.setrlimit(resource.RLIMIT_AS,(512<<20,512<<20))
    a=iostats();w=wall();c=cpu()
    if phase=='build':
        data=rows(*inputs);out=build(m,data,loc)
    elif phase=='verify':
        data=rows(*inputs);rd=Reader(loc,m,anchor)
        seal=hashlib.sha256()
        for key,raw in data.items():
            ep=endpoint(project(raw))
            assert rd.get(key)==frame(raw,ep)
            seal.update(key+sha(raw)+sha(ep))
        assert seal.hexdigest()==SIG
        k,k2=list(data)[:2];buf=rd.fetch(k);second=rd.fetch(k2)
        assert buf!=second
        tests=[]
        def reject(name,fn):
            try:fn()
            except (ValueError,KeyError):tests.append(name)
            else:raise AssertionError('corrupt read accepted')
        reject('wrong_seal',lambda:Reader(loc,m,'0'*64))
        reject('missing_key',lambda:rd.get(bytes(32)))
        reject('flipped',lambda:rd.accept(k,bytes([buf[0]^1])+buf[1:]))
        reject('short',lambda:rd.accept(k,buf[:-1]))
        reject('swapped',lambda:rd.accept(k,second))
        # Recompute the stored-block digest on the wrong (valid) record to isolate the output check.
        start,n,packed,logical=rd.idx[k]
        rd.idx[k]=(start,len(second),sha(k+second),logical)
        reject('changed_data_resealed_storage_only',lambda:rd.accept(k,second))
        rd.close()
        out=dict(verified=len(data),proof=seal.hexdigest(),rejects=tests)
    else:
        assert phase in ('cold','hot') and not inputs
        rd=Reader(loc,m,anchor)
        seed=b'J4.visit.'+bytes([rep])
        keys=sorted(rd.idx,key=lambda k:sha(seed+k))
        limit=1 if phase=='cold' else len(keys)
        seq=keys[:limit]
        checks=[];total=0
        for key in seq:
            w0=wall();c0=cpu()
            result=rd.get(key)
            dc=cpu()-c0;dw=wall()-w0
            checks.append((dc,dw))
            total+=len(result);del result
        rd.close()
        assert phase=='cold' or total==SIZE
        out=dict(count=limit,output_bytes=total,order_sha=sha(b''.join(seq)).hex(),samples=checks)
    out.update(in_cpu=cpu()-c,in_wall=wall()-w)
    b=iostats();out['io']={k:b[k]-v for k,v in a.items()}
    out['hwm_kib']=int(next(x for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('VmHWM:')).split()[1])
    print(json.dumps(out,separators=(',',':')))

def run_child(folder,phase,method,rep,anchor,inputs):
    args=[sys.executable,'-IB',str(Path(__file__).resolve()),'one',phase,method,str(folder),str(rep),anchor]+list(map(str,inputs))
    with tempfile.TemporaryFile('w+b') as stream:
        act=[(os.POSIX_SPAWN_DUP2,stream.fileno(),1)]
        t0=wall()
        pid=os.posix_spawn(args[0],args,dict(PATH=os.defpath,LANG='C.UTF-8'),file_actions=act)
        pid,status,u=os.wait4(pid,0)
        elapsed=wall()-t0
        if status!=0:raise RuntimeError((method,phase,status))
        stream.seek(0);out=json.loads(stream.read())
        out.update(wall_ns=elapsed,cpu_ns=round((u.ru_utime+u.ru_stime)*1e9),rss_kib=u.ru_maxrss,context_switches=[u.ru_nvcsw,u.ru_nivcsw])
        return out
def bench(cards,scope,dst):
    assert __debug__
    for line in (HERE/'method.sha256').read_text().splitlines():
        h,name=line.split('  ');assert sha((HERE/name).read_bytes()).hex()==h
    inp=[cards.resolve(),scope.resolve()];dst.mkdir(parents=True,exist_ok=False)
    rows=[];seals={}
    result=dict(methods=list(METHODS),reps=REPS,records=rows,environment=dict(machine=platform.machine(),
        python=platform.python_version(),zstandard=zstandard.__version__,zstd=list(zstandard.ZSTD_VERSION),
        sqlite=sqlite3.sqlite_version,zlib=zlib.ZLIB_RUNTIME_VERSION))
    for rep in range(REPS):
        schedule=order(rep);assert sorted(schedule)==sorted(METHODS)
        for m in schedule:
            with tempfile.TemporaryDirectory(dir=dst) as temp:
                folder=Path(temp)
                b=run_child(folder,'build',m,rep,'-',inp)
                seal=b['anchor'];assert seals.setdefault(m,seal)==seal
                c=run_child(folder,'cold',m,rep,seal,[])
                h=run_child(folder,'hot',m,rep,seal,[])
                row=dict(rep=rep,arm=m,build=b,cold=c,hot=h)
                if rep==0:row['verify']=run_child(folder,'verify',m,rep,seal,inp)
                rows.append(row)
                p=dst/'state.tmp';p.write_text(json.dumps(result,separators=(',',':'))+'\n')
                p.replace(dst/'timings.json')
                print('done',rep+1,m,len(rows),flush=True)
if __name__=='__main__':
    if sys.argv[1]=='one':
        phase,m,loc,rep,anchor=sys.argv[2:7]
        execute(phase,m,Path(loc),int(rep),anchor,list(map(Path,sys.argv[7:])))
    else:bench(*map(Path,sys.argv[1:]))
