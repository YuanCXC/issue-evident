"""缓存已读函数体，供骨架方案离线对比用。零模型调用。"""
import json, sys
from pathlib import Path
ROOT = Path(r"E:\Code_Personal\Subject\evident")
sys.path.insert(0, str(ROOT/"experiments/009-mechanism-library/code"))
sys.path.insert(0, str(ROOT/"scripts"))
sys.stdout.reconfigure(encoding="utf-8")
import pool as P0, p1_access as P1
import importlib.util
spec = importlib.util.spec_from_file_location("d", ROOT/"scripts/2026-11-10-m8-b12-driver.py")
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)

fr = [json.loads(l) for l in (ROOT/"runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300/tasks.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
fr = [r for r in fr if r.get("n_read")]
print("候选题", len(fr), flush=True)
out=[]
for i,r in enumerate(fr, 1):
    iid=r["iid"]
    try:
        bodies = d.fetch_bodies(iid, r.get("read_keys") or [])
    except Exception as e:
        print("skip", iid, e, flush=True); continue
    if not bodies: continue
    out.append({"iid": iid,
                "read_keys": [list(k) for k in (r.get("read_keys") or [])],
                "shortlist": [{"path":x["path"],"qname":x["qname"]} for x in (r.get("shortlist") or [])],
                "bodies": [{"path":k[0],"qname":k[1],"start":s,"end":e,"text":t} for k,t,s,e in bodies]})
    if i % 10 == 0: print("  %d/%d" % (i,len(fr)), flush=True)
p = ROOT/"runs/early-probes/009-mechanism-library/bodies-cache.json"
p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
print("saved", len(out), "tasks ->", p)