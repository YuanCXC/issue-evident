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

PACKAGE_SHA256 = "9f917f18d0e8ba4eb48b842b9376fe4e9f88d722fd7c0c28ba8a96483a6ce0e2"
PREFIX = ""

def project(package):
    def read(name):
        return package.read(PREFIX+name)
    def obj(name):
        return json.loads(read(name+".json"))
    def rows(name):
        return list(map(json.loads,read(name).splitlines()))
    slices=obj("results/sensitivity")
    stats={}
    for name,g in slices.items():
        stats[name]=subset(g,["n","targets","original"])
        stats[name]["families"]={k:{**counts(v),"arms":v["arms"]} for k,v in g["families"].items()}
    eligible=rows("results/decisions.jsonl")
    assert len(eligible)==stats["eligible"]["n"]
    for k,f in stats["eligible"]["families"].items():
        for a,expected in f["arms"].items():
            value=0
            for e in eligible:
                value+=e["base"]
                if k in e["methods"]:
                    _,gain,loss,cost=e["methods"][k]["arms"][a]
                    assert cost<=0
                    value+=gain-loss
            assert value==expected
    return stats

def check(d):
    assert [d[k]["n"] for k in ("all","eligible","eligible_non_design","eligible_except28")]==[299,291,278,263]
    for k,g in d.items():
        for name,f in g["families"].items():
            assert 0<=f["trigger"]<=g["n"]
            assert 0<=min(f["arms"].values())<=max(f["arms"].values())<=g["targets"]
            assert max(v for a,v in f["arms"].items() if a!="full")==f["best_control"]
            assert f["arms"]["full"]-f["best_control"]==f["gain_vs_best_control"]
    assert d["all"]["original"]==236 and d["all"]["targets"]==321
    for k,ref in (("all",[238,239,240]),("eligible",[232,233,234]),("audit",[63,64,64])):
        arms=d[k]["families"]["H"]["arms"]
        assert [arms[j] for j in ("full","no_weight","file_near")]==ref,(k,arms)
    assert all(f["gain_vs_best_control"]<=0 for f in d["all"]["families"].values())
    print("Checked A-I and matched controls")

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
