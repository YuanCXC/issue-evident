"""Score the *pre-existing* identity sets only, refusing any change from the K1 seal.
This recomputes the projected sets without a second AST pass. k1.py score is the full verifier.
"""
import hashlib,json,sys,runpy
from collections import defaultdict
from pathlib import Path
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main(seq):
 assert __debug__
 seal={p:h for h,p in (line.split() for line in Path("seal.sha256").read_text().splitlines())}
 assert set(seal)=={"PLAN.md","k1.py","probe.json"} and all(digest(p)==s for p,s in seal.items())
 probe=json.loads(Path("probe.json").read_bytes())
 assert probe["totals"]["all"]["further_test"]==0
 # Use only our own hash-locked reader, not the repository under study.
 k=runpy.run_path(str(Path(__file__).with_name("k1.py")))
 cases,per,extract,_,_=k["get_inputs"](seq)
 old=extract("125_candidates.jsonl",["cand"])
 exe=extract("200_execution.jsonl",["tables","extra"])
 show=extract("214.rows",["arms"])
 reply=extract("terminal.rows",["selected"])
 verified=[];lookup={}
 for i,m in sorted(cases.items()):
  g,p,_=per(i)
  named=defaultdict(set)
  for x in old[i]["cand"]["B"]:named[x["path"],x["qname"]].add((x["start"],x["end"]))
  cards=p["library"]+exe[i]["extra"]
  def select(xs):return {tuple(cards[j]["key"]) for j in xs}
  v=dict(s2=set(map(tuple,g["function_keys_top400"])),oldB=set(named),wide=set(map(tuple,p["bound"])),
         plan=select(exe[i]["tables"]["new_evidence"]),D=select(show[i]["arms"]["D"]["table"]),
         final=set(map(tuple,reply[i]["selected"])),collapsed={a for a,b in named.items() if len(b)>1})
  assert v["collapsed"]<=v["D"]<=v["wide"] and v["oldB"]==select(p["fallback"])
  assert v["final"]<=v["D"] and len(v["final"])==10
  verified.append([i,m["snapshot_id"],{a:sorted(b) for a,b in v.items()}]);lookup[i]=v
 assert k["h"](verified)==probe["identity_projection"]
 # Only here is the label file accessed.
 targets=extract("gold.rows",["snapshot_id","targets"]);scored=[]
 for i,m in sorted(cases.items()):
  assert targets[i]["snapshot_id"]==m["snapshot_id"]
  gold=set(map(tuple,targets[i]["targets"]));v=lookup[i]
  q=dict(issues=1,targets=len(gold),multi=int(len(gold)>1),no_targets=int(not gold))
  q.update({a:len(gold&b) for a,b in v.items()})
  q.update(D_with_multiple_spans=int(bool(v["collapsed"])),covered_collapsed=len(gold&v["collapsed"]&v["D"]))
  scored.append(dict(split=m["split"],counts=q))
 print(json.dumps(dict(identity_projection=probe["identity_projection"],totals=k["collect"](scored,"counts"),rows=scored),sort_keys=True,indent=1))
if __name__=="__main__":main(sys.argv[1:])

