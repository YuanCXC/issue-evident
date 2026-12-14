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

PACKAGE_SHA256 = "4ab1286bb49754e6e89ec58551676fba294b078d9ac26a3a70e546e521ceb901"
PREFIX = ""

def project(package):
    def read(name):
        return package.read(PREFIX+name)
    def obj(name):
        return json.loads(read(name+".json"))
    def rows(name):
        return list(map(json.loads,read(name).splitlines()))
    out={}
    for g,v in obj("scores").items():
        a=out[g]={"n":v["n"],"gold":v["gold"]}
        a["W34"]={k:counts(t) for k,t in v["results"].items()}
        for label,f,base in (("W5","certificate","joint"),("W6","pressure","214D"),("W7","feedback","214D")):
            a[label]={k:subset(s,["requests","tokens"]) for k,s in obj(f)[g][base].items()}
        audit=obj("audit_results")[g+"_30"]
        a["W8"]={**counts(audit),"results":{k:counts(t) for k,t in audit["results"].items()}}
        z=obj("factor")[g]
        a["W9"]={"arms":z["arms"],"strong":obj("strong")[g]}
        for key in ("de","dxexcb"):
            x=z[key]
            terms=[row[-3:] for row in x["prompts"]]
            assert all(sign in (1,-1) and 0<=lo<=hi for sign,lo,hi in terms)
            a["W9"][key]={**subset(x,["candidate","interval","fixed","needed","counts"]),"terms":terms}
        p=z["permutations"]
        assert all(m["interval"][0]<=m["actual"]<=m["interval"][1] for m in p.values())
        a["W9"]["covered"]=len(p)
        a["W9"]["revealed"]=sum(m["needed"] for m in p.values())
    return out

def check(d):
    for name,v in d.items():
        q=v["W9"]
        assert q["covered"]==q["strong"]["pseudo_factorial"]["n"]==120
        assert q["revealed"]==q["strong"]["pseudo_factorial"]["total"]
        assert q["strong"]["E_and_interaction"]["DE_same_gold_pos"]==v["n"]
        for k in ("de","dxexcb"):
            x=q[k]; lo=hi=x["fixed"]
            assert len(x["terms"])==x["needed"]
            for s,a,b in x["terms"]:
                lo+=min(s*a,s*b);hi+=max(s*a,s*b)
            assert x["interval"]==[lo,hi]
    a=d["all"]; f=a["W9"]
    assert [f["arms"]["214"+k]["candidate"] for k in "BCDE"]==[233,233,236,236]
    assert [a["W34"][k]["hits"] for k in ("214D","w3.full","w3.minus_file","w4.full","w4.minus_gate")]==[208,202,204,208,210]
    assert a["W5"]["paired"]["requests"]==80 and a["W6"]["pressure"]["requests"]==71 and a["W7"]["overlap"]["requests"]==65
    assert f["de"]["interval"]==[-2,11] and f["dxexcb"]["interval"]==[-9,7]
    print("W3–W9 checked: historical control totals and exact bounds")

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
