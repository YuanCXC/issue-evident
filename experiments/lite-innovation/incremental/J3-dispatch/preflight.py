"""Count structural opportunities, not elapsed time. This stage cannot choose a subset or tune a cutoff."""
from pathlib import Path
import sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import concurrent.futures as cf
from contextlib import redirect_stdout
import io
import json
import subprocess
import tempfile
from run import check,PILOT
from reference import select,digest,pack,oracle
from persist import worker,read_cache

def count(a,folder,rows):
    prev=''
    out=[]
    for row in rows:
        (folder/'request.json').write_bytes(pack([row,'lazy',prev]))
        buf=io.StringIO()
        with redirect_stdout(buf):
            worker(a,folder)
        record=json.loads(buf.getvalue())
        prev=record['seal']
        source,core,checksum,_=read_cache((folder/'index.bin').read_bytes(),prev,'lazy',row['repo'])
        assert source==[row['repo'],row['commit'],row['snapshot'],row['sha']]
        assert core==oracle(a,row) and checksum==record['sha']
        m=record['counts']
        entry={k:m.get(k,0) for k in ('accept_files','decline_files','matched_files','auxiliary_bytes','confirmed_blocks','boundary_fallback')}
        assert entry['accept_files']+entry['decline_files']==entry['matched_files']
        out.append(dict(sha=checksum,**entry))
    assert out[0]['auxiliary_bytes']==0 and out[1]['matched_files']==0
    return out

def check_opportunities(r,a,d,scratch):
    check()
    groups=select(r,a,d)
    assert digest(pack(groups))==PILOT
    def one(g):
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            res=subprocess.run([sys.executable,'-IB',str(HERE/'preflight.py'),'child',str(a),folder],
                               input=pack(g),stdout=subprocess.PIPE,check=True)
            return json.loads(res.stdout)
    with cf.ThreadPoolExecutor(3) as pool:
        data=list(pool.map(one,groups))
    calls={}
    allowed=True
    for k in ('accept_files','decline_files'):
        repos=sum(any(x[k] for x in group) for group in data)
        steps=sum(x[k]>0 for group in data for x in group)
        files=sum(x[k] for group in data for x in group)
        allowed &= repos>=2 and steps>=4
        calls[k]=dict(repos=repos,steps=steps,files=files)
    return dict(method=digest((HERE/'method.sha256').read_bytes()),pilot=PILOT,
                allow_timing=allowed,opportunities=calls,structure=data)

if __name__=='__main__':
    assert __debug__
    if sys.argv[1]=='child':
        print(json.dumps(count(Path(sys.argv[2]),Path(sys.argv[3]),json.load(sys.stdin)),sort_keys=True))
    else:
        print(json.dumps(check_opportunities(*[Path(p).resolve() for p in sys.argv[1:5]]),indent=2,sort_keys=True))

