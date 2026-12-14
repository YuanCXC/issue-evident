"""Check this public digest, or re-project a local copy of the exact original zip.
No internet, paid calls, model simulation, code execution from zip or network inputs.
"""
from pathlib import Path
import hashlib, json, math, sys, zipfile

here = Path(__file__).resolve().parent
if not __debug__:
    raise SystemExit("Run without -O")

def subset(obj, keys):
    return {k: obj[k] for k in keys}

def counts(obj):
    return {k:v for k,v in obj.items() if v is None or isinstance(v,(int,float))}

PACKAGE_SHA256 = "6e94028851076ef1bc3cac5baa0e402c8c0314555132048beefc46f632c92f1e"
PREFIX = ""

def project(package):
    def read(name):
        return package.read(PREFIX+name)
    def obj(name):
        return json.loads(read(name+".json"))
    def rows(name):
        return list(map(json.loads,read(name).splitlines()))
    result={}
    for tag in ("","C","D","E","F"):
        out=result[tag or "AB"]={}
        report=obj("results/"+tag+"summary")
        for group in ("all","audit","unnamed","audit_unnamed","discovery"):
            v=report[group]
            summary=out[group]={**counts(v),"arms":{}}
            for arm,x in v["arms"].items():
                scores=summary["arms"][arm]=counts(x)
                scores["vs"]={k:counts(z) for k,z in x["vs"].items() if k in ("base","single","multi","lex","lex_refund","word")}
        targets=rows("results/"+tag+"per_target.jsonl")
        assert len(targets)==out["all"]["cand"]
        for arm,v in out["all"]["arms"].items():
            values=[len(t["rows"][arm]) for t in targets]
            assert v["func"]==sum(x>0 for x in values)
            assert v["lines"]==sum(values)
            assert v["miss_func"]==sum(x>0 and not t["hit"] for x,t in zip(values,targets))
        out["budget"]={arm:v["stats"] for arm,v in obj("results/"+tag+"budget").items()}
    return result

def check(d):
    for k,p in d.items():
        for name in ("all","audit","unnamed","audit_unnamed","discovery"):
            g=p[name]
            for a,v in g["arms"].items():
                assert 0<=v["miss_func"]<=g["miss_eligible"]
                assert 0<=v["func"]<=g["eligible_targets"] and v["lines"]<=g["lines"]
                for b,w in v["vs"].items():
                    assert w["new_lines"]-w["lost_lines"]==v["lines"]-g["arms"][b]["lines"]
        assert p["all"]["eligible_targets"]==189 and p["all"]["lines"]==546
        assert p["all"]["arms"]["base"]["func"]==96
        for budget in p["budget"].values(): assert budget["tokens"]<=budget["baseline_tokens"]
    assert d["C"]["all"]["arms"]["multi"]["func"]==d["D"]["all"]["arms"]["lex_refund"]["func"]==122
    assert d["F"]["all"]["arms"]["mix"]["func"]==d["F"]["all"]["arms"]["word"]["func"]==113
    assert d["F"]["audit"]["arms"]["mix"]["func"]==32 and d["F"]["audit"]["arms"]["single"]["func"]==33
    print("A–F coverage, edit-line totals and paired differences checked")

def validate(d):
    if isinstance(d,dict):
        for key,val in d.items():
            assert len(key)<75 and "__" not in key and "/" not in key
            validate(val)
    elif isinstance(d,list):
        for item in d: validate(item)
    else:
        assert d is None or isinstance(d,(int,float)) and math.isfinite(d)

if __name__ == "__main__":
    expected = json.loads((here/"summary.json").read_bytes())
    validate(expected)
    check(expected)
    if len(sys.argv)>1:
        if len(sys.argv)!=2:
            raise SystemExit("python -B verify.py [original-package.zip]")
        path=Path(sys.argv[1])
        assert hashlib.sha256(path.read_bytes()).hexdigest()==PACKAGE_SHA256
        with zipfile.ZipFile(path) as package:
            observed=project(package)
        assert expected==observed
        print("Verified original source package and aggregate projection")
    else:
        print("Checked numerical ledger only; supply original ZIP to verify its projection")
