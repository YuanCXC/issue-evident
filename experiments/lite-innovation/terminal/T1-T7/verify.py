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

PACKAGE_SHA256 = "e3b7b100cda927b2c856fdd92b47644775e0375d12fc965505063ab63e5dace0"
PREFIX = ""

def project(package):
    def read(name):
        return package.read(PREFIX+name)
    def obj(name):
        return json.loads(read(name+".json"))
    def rows(name):
        return list(map(json.loads,read(name).splitlines()))
    result={"carry":counts(obj("baseline_aggregate"))}
    labels={r["iid"]:set(r["target"]) for r in rows("labels.jsonl")}
    assert len(labels)==291
    for n in ("t1","t2","t3","t3l","t3x","t4","t5","t6","t7"):
        rep=obj(n+".report")
        out=result[n]={}
        for name in ("all","transfer"):
            v=rep[name]
            x=out[name]={"ledger":counts(v["ledger"]),"scores":{}}
            for arm,a in v["scores"].items():
                if arm not in ("base","original","broad_top10","old_victim","all_offer","treat","minus","dev","decontam","actual_offer"):continue
                x["scores"][arm]={**counts(a),"comparison":counts(v["treat_vs"].get(arm,{}))}
        picks=rows(n+".jsonl")
        assert len(picks)==291 and {r["iid"] for r in picks}==set(labels)
        for arm,t in out["all"]["scores"].items():
            sets=[set(r["picks"][arm]) for r in picks]
            assert all(len(s)==10 for s in sets)
            assert sum(len(labels[r["iid"]]&s) for s,r in zip(sets,picks))==t["hit"]
    return result

def check(d):
    assert d["carry"]["hits"]==6 and d["carry"]["targets"]==7
    for n,data in d.items():
        if n=="carry":continue
        for subset,t in data.items():
            a=t["scores"];base=a["base" if n=="t6" else "original"]["hit"]
            for k,v in a.items():
                assert v["hit"]==base+v["gain"]-v["loss"]
            assert t["ledger"]["gold"]=={"all":314,"transfer":153}[subset]
    for k,expected in [("all",[202,211,212,212,213]),("transfer",[93,95,95,96,96])]:
        a=d["t7"][k]["scores"]
        assert [a[m]["hit"] for m in ("original","broad_top10","old_victim","all_offer","treat")]==expected
        assert a["treat"]["hit"]==a["minus"]["hit"]==d["t5"][k]["scores"]["treat"]["hit"]
    print("T1–T7 checked, including the 2 x 2 terminal control and carry")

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
