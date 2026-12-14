"""K1: offline identifier conservation. Standard library only, no program under test imported.
The only outputs are anonymous counts and digests to stdout. Invoke without -O.
"""
from __future__ import annotations
import ast, collections, functools, gzip, hashlib, io, json, random, re, sys, tarfile, tokenize, unicodedata, warnings
from pathlib import Path
from collections import Counter,defaultdict
warnings.simplefilter("ignore",SyntaxWarning)
REV="e136f62d289b4b92af3a233667f77d8f6e83e987"
COHORT="3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499"
TREE="c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a"
S2="runs/s2-recovery/"
S3="runs/s3-function-locator/"
P054=S2+"054-cross-file-search/20261119-clean-offline299/inputs/"
P112=S2+"112-dir-import-downstream/20261123-full299/rows.jsonl"
P194=S3+"194-s3-behavior-evidence-planning/20261206-bound-verified/packets/"
P199="199-s3-source-grounded-plan/20261207-skeleton-plan/terminal-ids/"
P200="200-s3-evidence-queries/20261207-executable-checks/"
P214="214-s3-issue-fact-priority/20261208-frozen-exchange/"
REL={
 "125_candidates.jsonl":"125-multiquery-rerank/20261126-candidates/candidates.jsonl",
 "200_execution.jsonl":P200+"execution.jsonl","200_plan.jsonl":P200+"plan.jsonl",
 "214.rows":P214+"rows.jsonl","terminal.rows":P214+"terminal/scored.jsonl",
 "interface.json":"168-s3-string-ids/20261203T143256-pilot/interface.json",
 "gold.rows":"159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl",
 "205_terminal_requests.jsonl":"205-s3-scope-backoff-replay/20261207-paired-scope/terminal/requests.jsonl",
 "208_terminal_requests.jsonl":"208-s3-admission-agreement/20261207-paired-evidence/terminal/requests.jsonl",
 "214_terminal_requests.jsonl":P214+"terminal/requests.jsonl"}
for stage,rel in (("199",P199),("200",P200+"terminal-new_evidence/")):
 for s in ("main","pilot"):REL[stage+"_"+s+"_requests.jsonl"]=rel+s+"/requests.jsonl"
def js(x):return json.dumps(x,ensure_ascii=False,separators=(",",":"))
def h(x):return hashlib.sha256(x if isinstance(x,bytes) else js(x).encode()).hexdigest()
def verified(path,expected):
 b=path.read_bytes()
 assert hashlib.sha1(b"blob %d\0"%len(b)+b).hexdigest()==expected
 return b
def get_inputs(args):
 cohort,tree,root054,p112,packets,cache,interface,archives=map(Path,args)
 assert h(cohort.read_bytes())==COHORT
 cases=json.loads(cohort.read_bytes())
 assert len(cases)==263 and Counter(x["split"] for x in cases.values())=={"discovery":177,"audit":86}
 t=json.loads(tree.read_bytes())
 assert t["sha"]==REV and not t["truncated"]
 pins={x["path"]:x["sha"] for x in t["tree"] if x["type"]=="blob"}
 assert h(sorted(pins.items()))==TREE
 def raw(name):
  if name=="112":return verified(p112,pins[P112])
  p=S3+REL[name]
  q=interface if name=="interface.json" else cache/name
  return verified(q if q.is_file() else cache/p,pins[p])
 def rows(name):
  for line in raw(name).splitlines():
   row=json.loads(line)
   if row["iid"] in cases:yield row
 def extract(name,fields):
  # Historical combined files include outcome fields. Project non-label columns only.
  r={}
  for x in rows(name):
   assert x["iid"] not in r
   r[x["iid"]]={k:x[k] for k in fields}
  assert r.keys()==cases.keys()
  return r
 def per(i):
  assert i in cases and re.fullmatch(r"[\w-]+",i,re.ASCII)
  glob=i+".json"; pack=glob+".gz"
  g=json.loads(verified(root054/glob,pins[P054+glob]))
  p=json.loads(gzip.decompress(verified(packets/pack,pins[P194+pack])))
  assert p["iid"]==i and p["snapshot_id"]==cases[i]["snapshot_id"]
  return g,p,archives/(i+".tgz")
 return cases,per,extract,rows,json.loads(raw("interface.json"))["instruction"]

# py files only. Security-related paths: no source scan, stable legacy key retained.
SKIP=re.compile(r"(?i)(?:^|/)(?:security|auth|csrf|secret[s]?|crypt[o]?|credentials|advisories)(?:/|[.\-_]|$)")
FN=(ast.FunctionDef,ast.AsyncFunctionDef)
def normalize(q):return unicodedata.normalize("NFKC",q)
def one(seq):return seq[0] if len(seq)==1 else None
def leaf(q):return q.rsplit(".",1)[-1]
def suffix(full,short):return full==short or full.endswith("."+short)
@functools.lru_cache(maxsize=768)
def spans(b):
 # Retain names, boundaries and original lines only. No dynamic name resolution.
 try:
  text=b.decode(tokenize.detect_encoding(io.BytesIO(b).readline)[0])
  lines=text.replace("\r\n","\n").replace("\r","\n").split("\n")
  tree=ast.parse(text)
 except (SyntaxError,ValueError,UnicodeError,LookupError,RecursionError):return None
 names=defaultdict(list);tails=defaultdict(list);allfn=[]
 def walk(z,scope):
  if isinstance(z,(*FN,ast.ClassDef)):
   scope=scope+(z.name,)
   if isinstance(z,FN):
    f=(".".join(scope),z.lineno,z.end_lineno)
    names[f[0]].append(f);tails[z.name].append(f);allfn.append(f)
  for c in ast.iter_child_nodes(z):walk(c,scope)
 walk(tree,())
 return lines,names,tails,allfn
def files(a,meta,paths,ct):
 assert a.stat().st_size<=80000000 and h(a.read_bytes())==meta["archive"]
 ct["archives"]+=1
 paths={p for p in paths if p.endswith(".py") and not SKIP.search(p)}
 ct["files_expected"]+=len(paths)
 size=0;out={}
 with tarfile.open(a,"r:gz") as z:
  for o in z:
   root,_,p=o.name.partition("/")
   assert root==meta["repo"].split("/")[-1]+"-"+meta["commit"] and ".." not in p.split("/") and not p.startswith("/")
   if p not in paths or not o.isfile() or o.size>4000000:continue
   assert p not in out and not o.issym() and not o.islnk()
   size+=o.size;assert size<=180000000
   out[p]=spans(z.extractfile(o).read())
   if len(out)==len(paths):break
 ct["files_parsed"]+=sum(x is not None for x in out.values())
 return out
def ordinary(d,lo,hi):
 matches=[f for f in d[3] if f[1]<=lo<=hi<=f[2]]
 if not matches:return None
 width=min(f[2]-f[1] for f in matches)
 return one([f for f in matches if f[2]-f[1]==width])
def bind(d,q,lo,hi):
 return one([f for f in d[2].get(leaf(q),()) if f[1]<=lo<=hi<=f[2] and suffix(f[0],q)])
def strategies(d,q,lo,hi):
 name=one(d[1].get(q,()))
 interval=ordinary(d,lo,hi)
 li=one([f for f in d[2].get(leaf(q),()) if f[1]<=lo<=hi<=f[2]])
 return dict(name=name,interval=interval,leaf_interval=li,full=bind(d,q,lo,hi))
def parsed(c):
 return [(int(m[1]),m[2]) for t in c["text"].split("\n") if (m:=re.fullmatch(r"(\d+): (.*)",t))]
def material(c,j):
 rows=parsed(c)
 return dict(id="LOC_"+chr(65+j),path=c["key"][0],qname=c["key"][1],lines=[n for n,_ in rows],source="\n".join(t for _,t in rows))
def add_bind(ct,prefix,result,truth=None):
 for label,c in result.items():
  ct[prefix+"_"+label+"_unique"]+=c is not None
  if truth is not None and c is not None:
   ct[prefix+"_"+label+"_disagree"]+=c!=truth
def case(i,m,pair,s2,old,ex,pl,show,sel,events,instruction):
 g,p,archive=pair
 issue=json.loads(p["terminal_prefix"].split("\n",1)[1])["issue"]
 assert g["issue"]==issue and g["seeds"]==s2["s1_10"]
 assert s2["s1_10"]+s2["extra"]==old["files"] and len(set(old["files"]))==15
 ff=list(map(tuple,g["function_keys_top400"])); F=set(ff)
 B=list(map(tuple,p["bound"])); pool=set(B); n=len(B)
 assert B==sorted(pool)
 orig=p["library"];add=ex["extra"];lib=orig+add
 keys=[tuple(x["key"]) for x in lib]
 assert set(keys)==set(keys[:n])==pool
 ids={k:"F"+str(j) for j,k in enumerate(B,1)}
 assert all(x["id"]==ids[k] for x,k in zip(lib,keys))
 ct=Counter(issues=1,file_windows=1,s2=len(ff),s2_unique=len(F),s2_pool_overlap=len(F&pool),s2_repeated=len(ff)-len(F),wide=n,cards=len(orig),extra=len(add))
 ct["nfkc_changed"]=sum(q!=normalize(q) for _,q in pool)
 ct["nfkc_conflicts"]=n-len({(a,normalize(b)) for a,b in pool})
 ct["nonascii"]=sum(not (a+b).isascii() for a,b in pool)
 docs=files(archive,m,{k[0] for k in pool|F},ct)
 # S2 ranks have no original line anchors. Do not resolve collisions by order.
 for k in F:
  path,q=k;d=docs.get(path)
  if not d:ct["s2_skip"]+=1;continue
  ns=d[1].get(normalize(q),[])
  ct["s2_unique_lexical"]+=len(ns)==1;ct["s2_multiple_lexical"]+=len(ns)>1
  ct["s2_absent_lexical"]+=not ns
 def wanted(rows,d):
  return all(1<=j<=len(d[0]) and d[0][j-1]==t for j,t in rows)
 # Reconstruct the exact source interval for every segment and the per-F union.
 merged=defaultdict(set);single=[];bad=set()
 for j,(k,c) in enumerate(zip(keys,lib)):
  path,q=k;d=docs.get(path);nums=c["source_lines"];rows=parsed(c)
  assert nums==sorted(set(nums))==[r[0] for r in rows] and nums
  assert c["text"].startswith(c["id"]+" "+path+"::"+q+"\n")
  if j<len(orig):
   assert all(any(a<=x<=b for a,b in c["ranges"]) for x in nums)
  merged[k].update(nums)
  if not d:single.append(None);ct["segments_skipped"]+=1;continue
  if not wanted(rows,d):
   bad.add(k);single.append(None);ct["segment_text_conflict"]+=1;continue
  r=bind(d,normalize(q),nums[0],nums[-1]);single.append(r)
  ct["segments_unique"]+=r is not None
  if j>=len(orig):ct["extra_unique"]+=r is not None
 norm={};physical=defaultdict(set);fullq=defaultdict(set);perkey={}
 for k in B:
  path,q=k;d=docs.get(path)
  if not d:ct["wide_skipped"]+=1;continue
  names=normalize(q);ls=merged[k]
  r=strategies(d,names,min(ls),max(ls))
  if k in bad:r["full"]=None
  u=r["full"];perkey[k]=r
  add_bind(ct,"wide",r,u)
  if not u:ct["wide_unresolved"]+=1;continue
  f=(path,u[1],u[2]);norm[k]=f;physical[f].add(k)
  fullq[path,u[0]].add(k)
  ct["wide_suffix"]+=u[0]!=names
  ct["wide_exact_shadowed"]+=len(d[1].get(names,()))>1
 ct["wide_repeat_physical"]=len(norm)-len(physical)
 ct["wide_repeat_lexical_distinct_spans"]=sum(len({norm[k]for k in z})-1 for z in fullq.values())
 for k,v in zip(keys,single):
  if k in norm:
   ct["segments_unique_only_in_union"]+=v is None
   ct["segments_conflicting_definitions"]+=v is not None and (k[0],v[1],v[2])!=norm[k]
 def lookup(indices):return [keys[j] for j in indices]
 def checktable(prefix,tab):
  selected=lookup(tab)
  assert len(selected)==len(set(selected))==len(tab) in (25,26)
  used=[norm[k] for k in selected if k in norm]
  ct[prefix+"_slots"]+=len(tab)
  ct[prefix+"_repeat_physical"]+=len(used)-len(set(used))
  ct[prefix+"_unverified"]+=len(tab)-len(used)
  ct[prefix+"_conflicting"]+=sum(k in bad for k in selected)
  return selected
 # Candidate B is the historical source, A is a parallel control and never merged into B.
 AB=defaultdict(set);dups=set()
 for arm,xs in old["cand"].items():
  z="old"+arm;qkeys=[];oldSp=defaultdict(list)
  for x in xs:
   k=(x["path"],x["qname"]);qkeys.append(k)
   assert k in pool
   s=(k[0],x["start"],x["end"]);oldSp[k].append(s);AB[k].add(s)
   d=docs.get(k[0]);ct[z+"_slots"]+=1
   if not d:ct[z+"_skip"]+=1;continue
   span_exact=x["src"]=="\n".join(d[0][x["start"]-1:x["use_end"]])
   ct[z+"_src_mismatch"]+=not span_exact
   q=normalize(k[1])
   # Independent geometric anchor: exact [start,end] and same displayed excerpt.
   target=one([u for u in d[3] if u[1:]==s[1:]]) if span_exact else None
   ct[z+"_verified"]+=target is not None
   r=strategies(d,q,x["start"],x["use_end"])
   add_bind(ct,z,r,target)
   ct[z+"_wide_different_span"]+=k in norm and norm[k]!=s
  ct[z+"_dup_key"]+=len(xs)-len(oldSp)
  ct[z+"_pure_repetition"]+=len(xs)-len({s for spanset in oldSp.values() for s in spanset})
  ct[z+"_diff_spans"]+=sum(len(set(v))>1 for v in oldSp.values())
  if arm=="B":
   fb=lookup(p["fallback"])
   assert fb==list(dict.fromkeys(qkeys))
   ct["fallback"]+=len(fb)
   ct["fallback_19"]+=len(fb)==19
   for k,v in oldSp.items():
    if k in norm:ct["fallback_first_span_mismatch"]+=norm[k]!=v[0]
    if len(set(v))>1:
     dups.add(k);ct["fallback_first_of_repeats"]+=norm.get(k)==v[0]
     d=docs.get(k[0])
     if d:
      uu=[one([f for f in d[3] if f[1:]==s[1:]]) for s in v]
      if all(uu):
       ct["repeat_same_full_lexical"]+=len({f[0] for f in uu})==1
       ct["repeat_different_full_lexical"]+=len({f[0] for f in uu})>1
 ct["AB_ambiguous_keys"]+=sum(len(v)>1 for v in AB.values())
 assert len(ex["tables"])==5 and set(show["arms"])==set("ABCD")
 t200={a:checktable("p200_"+a,v) for a,v in ex["tables"].items()}
 t214={a:checktable("p214_"+a,v["table"]) for a,v in show["arms"].items()}
 tab=show["arms"]["D"]["table"]; D=t214["D"];U=set(D)
 assert len(tab)==len(fb)+6
 ct["D_25"]+=len(tab)==25;ct["D_kept_distinct_span_key"]+=len(dups&U)
 for j,k in zip(tab,D):
  if k not in perkey:ct["D_skipped"]+=1;continue
  a=perkey[k];u=a["full"]
  add_bind(ct,"D",a,u)
  if u:
   ct["D_suffix"]+=u[0]!=k[1]
   ct["D_single_unique"]+=single[j] is not None
   ct["D_single_diff"]+=single[j] is not None and single[j]!=u
   if k in dups:ct["D_duplicated_slot_same_first"]+=single[j]==u
 # Candidate D does not include any extra field for the canonical ID. Rebuild verbatim.
 cards=[material(lib[j],pos) for pos,j in enumerate(tab)]
 id2key={c["id"]:(c["path"],c["qname"])for c in cards}
 random.Random("198-source-final-"+i).shuffle(cards)
 prompt=instruction+js(dict(issue=issue,candidates=cards))
 dig=h(prompt.encode());assert dig==show["arms"]["D"]["sha256"]
 row=events[i,dig]
 assert row["status"]=="ok" and row["finish_reason"]=="stop" and row["request_id"]==sel["request_id"]
 out=json.loads(row["text"])["locations"]
 assert len(set(out))==len(out)==10 and set(out)<=id2key.keys()
 final=[id2key[z] for z in out]
 assert final==list(map(tuple,sel["selected"]))
 ct["verified_prompt"]+=1;ct["verified_reply"]+=1;ct["verified_LOC"]+=len(final)
 ct["selected_duplicated_key"]+=len(dups&set(final))
 # Planned symbol text is not independently authenticated source evidence.
 assert pl["status"]=="ok"
 for c in pl["checks"]:
  k=c["path"],c["symbol"];path,q=k
  ct["checks"]+=1
  if k in pool:ct["checks_exact"]+=1;continue
  ct["checks_unmatched"]+=1
  ls=[u for u in pool if u[0]==path and leaf(u[1])==leaf(q)]
  su=[u for u in ls if suffix(q,u[1]) or suffix(u[1],q)]
  full=list(fullq[path,normalize(q)])
  ct["checks_no_file"]+=not any(a==path for a,b in pool)
  ct["checks_leaf_possible"]+=bool(ls)
  ct["checks_leaf_ambiguous"]+=len(ls)>1
  ct["checks_any_leaf_outside_D"]+=bool(set(ls)-U)
  for label,v in [("leaf",ls),("suffix",su),("canonical",full)]:
   ct["checks_"+label+"_unique"]+=len(v)==1
   ct["checks_"+label+"_new"]+=len(v)==1 and v[0] not in U
 # No labels. Rewriting a lexical alias alone is specifically disallowed.
 ct["further_test"]=int(any(ct[k] for k in ("p214_D_repeat_physical","p214_D_conflicting","D_single_diff","checks_canonical_new","checks_suffix_new","fallback_first_span_mismatch","nfkc_conflicts")))
 return dict(ct),dict(s2=F,oldB=set(fb),wide=pool,plan=t200["new_evidence"],D=U,final=set(final),collapsed=dups)
def collect(rows,keys):
 res={}
 for label in ("all","discovery","audit"):
  q=[r for r in rows if r["split"]==label or label=="all"]
  sums=Counter()
  for t in q:sums.update(t[keys])
  res[label]=dict(sums)
 return res

def main(seq):
 assert __debug__ and sys.version_info>=(3,10)
 mode=seq[0];assert mode in ("probe","score")
 cases,per,extract,rows,instruction=get_inputs(seq[1:])
 s2=extract("112",["s1_10","extra"])
 old=extract("125_candidates.jsonl",["cand","files"])
 ex=extract("200_execution.jsonl",["tables","extra"])
 pl=extract("200_plan.jsonl",["checks","status"])
 d=extract("214.rows",["arms"])
 reply=extract("terminal.rows",["request_id","selected"])
 events={}
 for name in REL:
  if name.endswith("_requests.jsonl"):
   for q in rows(name):
    k=q["iid"],q["prompt_sha256"]
    if q["stage"]!="final":continue
    assert k not in events
    events[k]={a:q[a] for a in ("text","status","finish_reason","request_id")}
 out=[];coh={};internal=[]
 for j,(i,m) in enumerate(sorted(cases.items())):
  a,b=case(i,m,per(i),s2[i],old[i],ex[i],pl[i],d[i],reply[i],events,instruction)
  out.append(dict(split=m["split"],counts=a))
  coh[i]={k:set(v)for k,v in b.items()}
  internal.append([i,m["snapshot_id"],{k:sorted(v)for k,v in coh[i].items()}])
  if j%25==0:print("done",j+1,file=sys.stderr,flush=True)
 report=dict(revision=REV,n=len(out),identity_projection=h(internal),totals=collect(out,"counts"),rows=out)
 if mode=="probe":print(json.dumps(report,sort_keys=True,indent=1));return
 # Do not open scoring targets until the probe has been saved, locked and repeated exactly.
 for line in Path("seal.sha256").read_text().splitlines():
  digest,label=line.split()
  assert label in {"PLAN.md","k1.py","probe.json"} and h(Path(label).read_bytes())==digest
 assert report==json.loads(Path("probe.json").read_bytes()) and report["totals"]["all"]["further_test"]==0
 truth=extract("gold.rows",["snapshot_id","targets"])
 scored=[]
 for i,m in sorted(cases.items()):
  assert truth[i]["snapshot_id"]==m["snapshot_id"]
  y=set(map(tuple,truth[i]["targets"]));v=coh[i]
  assert v["final"]<=v["D"]<=v["wide"]
  c=dict(issues=1,targets=len(y),multi=int(len(y)>1),no_targets=int(not y))
  for k,src in v.items():c[k]=len(y&src)
  c["D_with_multiple_spans"]=int(bool(v["collapsed"]))
  # If there is no admissible change, the projected candidate set for every arm is the frozen D.
  assert v["collapsed"]<=v["D"]
  c["covered_collapsed"]=len(v["collapsed"]&y&v["D"])
  scored.append(dict(split=m["split"],counts=c))
 print(json.dumps(dict(identity_projection=report["identity_projection"],totals=collect(scored,"counts"),rows=scored),sort_keys=True,indent=1))
if __name__=="__main__":main(sys.argv[1:])

