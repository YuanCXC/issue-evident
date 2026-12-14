"""Check the anonymous summaries without the Lite archives. No third party dependencies."""
import hashlib,json
from pathlib import Path
from collections import Counter
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def verify(path):
 d=json.loads(Path(path).read_bytes())
 assert len(d["rows"])==263 and Counter(r["split"] for r in d["rows"])=={"discovery":177,"audit":86}
 for s in ("all","discovery","audit"):
  c=Counter()
  for r in d["rows"]:
   assert set(r)=={"counts","split"} and all(type(n)==int and n>=0 for n in r["counts"].values())
   if s=="all" or s==r["split"]:c.update(r["counts"])
  assert dict(c)==d["totals"][s]
 return d
for lock in ("plan.sha256","lock.sha256","seal.sha256"):
 for line in Path(lock).read_text().splitlines():
  digest,p=line.split()
  assert p in {"PLAN.md","k1.py","probe.json"} and sha(p)==digest
v=verify("probe.json")
assert v["revision"]=="e136f62d289b4b92af3a233667f77d8f6e83e987"
assert v["totals"]["all"]["further_test"]==0
u=verify("scores.json")
assert u["identity_projection"]==v["identity_projection"]
for r,s in zip(v["rows"],u["rows"]):
 assert r["split"]==s["split"]
 a=Counter(r["counts"]);b=Counter(s["counts"])
 assert a["issues"]==a["file_windows"]==a["verified_prompt"]==a["verified_reply"]==a["archives"]==b["issues"]==1
 assert a["verified_LOC"]==10 and a["checks"]==a["checks_exact"]+a["checks_unmatched"]
 assert a["wide"]==a["wide_full_unique"]+a["wide_skipped"]+a["wide_unresolved"]
 assert a["oldB_slots"]-a["oldB_dup_key"]==a["fallback"]
 assert a["D_25"]==a["fallback_19"]==b["D_with_multiple_spans"]
 assert a["p214_D_slots"]==a["fallback"]+6
 assert b["covered_collapsed"]==b["collapsed"] and b["final"]<=b["D"]<=b["wide"]<=b["targets"]
 assert b["plan"]<=b["wide"] and b["oldB"]<=b["wide"] and b["s2"]<=b["targets"]
print("263 rows verified; targets, 194, 200, 214-D, selected:",*(u["totals"]["all"][k] for k in ("targets","wide","plan","D","final")))

