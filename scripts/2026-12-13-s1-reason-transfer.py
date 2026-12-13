"""Replay file-conditioned evidence selection on the frozen 214 table."""
import json, math, re, runpy
from collections import Counter, defaultdict
from pathlib import Path
import psutil

here = Path(__file__)
d = runpy.run_path(str(here.with_name("2026-12-08-s3-issue-fact-terminal.py")))
P,F,R,S,T = (d[k] for k in "PFRST")
F.memguard.watch(1600)
src = R.RUNS / "214-s3-issue-fact-priority/20261208-frozen-exchange"
out = R.RUNS / "217-s1-reason-transfer/20261213-replay"
out.mkdir(parents=True, exist_ok=True)
rows, prev, records, interface, _, _ = d["inputs"](src)
reasons = runpy.run_path(str(here.with_name("2026-11-24-s3-r5-anchor.py")))["load_r5"]()
meter = R.S171.Meter(R.SOURCES["tokenizer"], S.SYSTEM)

def words(s):
    return set(re.findall("[a-z]{3,}", re.sub("([a-z])([A-Z])",r"\1 \2",s).lower()))

def choose(mapping):
    moves = []
    for path, reason in mapping.items():
        ids = groups[path]
        inside = [i for i in ids if i in base]
        outside = [i for i in ids if i not in base and blocks[i]]
        if not inside or not outside:
            continue
        df = Counter(t for i in ids for t in tokens[i] & words(reason))
        score = {i: sum(math.log(len(ids)/df[t]) for t in sorted(tokens[i] & df.keys())) for i in ids}
        old = min(inside,key=lambda i:(score[i],-base.index(i)))
        new = max(outside,key=score.get)
        if score[new] > score[old]:
            moves.append((score[old]-score[new],new,-base.index(old)))
    if not moves:
        return base
    _,new,j = min(moves)
    table = base.copy()
    table[-j] = new
    prompt,_ = T.render(iid, case, table, interface)
    return table if meter.prompt(prompt) <= ref["estimate"] else base

file = out/"rows.jsonl"
done = R.read_jsonl(file) if file.exists() else {}
for n,iid in enumerate(sorted(rows)):
    if iid in done:
        continue
    case = P.source_case(iid,records)
    case["library"].extend(prev[iid]["extra"])
    ref = rows[iid]["arms"]["D"]
    base = ref["table"]
    assert R.digest(T.render(iid,case,base,interface)[0]) == ref["sha256"]
    groups = defaultdict(list)
    tokens,blocks,seen = {},{},set()
    for i in base + list(range(len(case["library"]))):
        card = case["library"][i]
        path,name = card["key"]
        if (path,name) in seen:
            continue
        seen.add((path,name))
        groups[path].append(i)
        blocks[i] = F.block_rows(card)
        tokens[i] = words(name+" "+" ".join(t for _,t in blocks[i]))
    real = {p:r for p,r in reasons.get(iid,[]) if p in groups and r}
    v = list(real.values())
    tables = dict(D=base,B=choose(real),C=choose(dict(zip(real,v[1:]+v[:1]))))
    S.append(file,dict(iid=iid,paths=len(real),tables=tables,
                       visible={k:sorted(P.visibility(case,t)) for k,t in tables.items()}))
    if n%20==0:
        print(n,psutil.Process().memory_info().rss//2**20,len(S.P0.Pool._cache),flush=True)
data = R.read_jsonl(file)
assert len(data)==299
R.freeze_json(out/"freeze.json",dict(rows=P.file_hash(file),script=P.file_hash(here)))
truth = R.read_jsonl(R.SOURCES["gold"])
counts=Counter()
for iid,row in data.items():
    g=set(map(tuple,truth[iid]["targets"]))
    hits={k:g & set(map(tuple,v)) for k,v in row["visible"].items()}
    counts.update(gold=len(g),multi=row["paths"]>=2)
    for k,h in hits.items():
        counts[k]+=len(h)
        counts[k+"_moves"]+=row["tables"][k]!=row["tables"]["D"]
        for a in hits:
            counts[k+"-only-vs-"+a]+=len(h-hits[a])
print(counts)
assert counts["D"]==236 and counts["gold"]==321
R.freeze_json(out/"summary.json",dict(counts))
