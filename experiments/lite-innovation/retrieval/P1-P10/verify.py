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

PACKAGE_SHA256 = "08dcdc2867c870462a78392e6ed2f6f111056fc2de91f7a2cf300f900da739f1"
PREFIX = "retrieval/"

def project(package):
    def read(name):
        return package.read(PREFIX+name)
    def obj(name):
        return json.loads(read(name+".json"))
    def rows(name):
        return list(map(json.loads,read(name).splitlines()))
    ranks=obj("all-stats")
    result={"ranking":{}, "views":{}, "control":{}, "window":{}, "strict":{}}
    for name in ("all299","discovery","audit","eligible278","audit-out-repo"):
        part=ranks[name]
        result["ranking"][name]={"n":part["n"],"metrics":part["metrics"],
            "pairs":{k:counts(t) for k,t in part["pairs"].items() if k.startswith("P")}}
    for label,field in (("views","views"),("cross","strict")):
        for k,v in obj(label).items():
            result[field][k]=v if k=="Holm10" else subset(v,["n","metrics"])
    for k,v in obj("challenge").items():
        result["control"][k]={m:t for m,t in v["metrics"].items()
                                 if m in ("fields","P5","P5minus","S0","fields+P5")}
    for k,v in obj("window").items():
        result["window"][k]=subset(v,["n","hits"])
        result["window"][k]["pairs"]={m:{n:len(z) for n,z in a.items()} for m,a in v["pairs"].items()}
    for split in ("audit","discovery"):
        group=[r["main"] for r in rows("all-ranks.jl") if not r["skip"] and r["split"]==split]
        record=result["ranking"][split]
        assert len(group)==record["n"]
        for arm,metric in record["metrics"].items():
            vec=[r[arm] for r in group]
            assert metric["h10"]==sum(0<x<=10 for x in vec)
            assert abs(metric["mrr"]-sum(1/x for x in vec if 0<x<=10)/len(group))<1e-10
    return result

def check(d):
    rank=d["ranking"]
    assert rank["audit"]["n"]==88 and rank["discovery"]["n"]==190
    assert d["views"]["main audit"]["n"]==86
    for split in ("discovery","audit"):
        a=rank[split]
        for arm,v in a["metrics"].items():
            assert 0<=v["h1"]<=v["h5"]<=v["h10"]<=a["n"]
            assert 0<=v["mrr"]<=1
        for i in range(1,9):
            key="P"+str(i)
            u=a["metrics"][key]
            v=a["metrics"][key+"minus"]
            pair=a["pairs"][key+" vs "+key+"minus"]
            assert u["h10"]-v["h10"]==pair["h10Win"]-pair["h10Loss"]
            assert abs(u["mrr"]-v["mrr"]-pair["d"])<1e-10
    a=rank["audit"]["metrics"]
    assert [a[k]["h10"] for k in ("P5","P5minus","S0")]==[76,74,75]
    assert round(a["P5"]["mrr"],5)==0.65549
    assert round(d["views"]["Holm10"]["P5"],4)==0.719
    b=d["strict"]
    for k,ref in (("main both",[239,235,234]),("loro both",[234]*3)):
        assert b[k]["n"]==263
        assert [b[k]["metrics"][m]["h15"] for m in ("P5","P5minus","fused045")]==ref
    print("P1–10 file ranking and fixed-import checks passed")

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
