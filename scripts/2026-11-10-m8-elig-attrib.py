
import json, sys, re
from pathlib import Path
ROOT = Path(r"E:\Code_Personal\Subject\evident")
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT/"scripts"))
sys.stdout.reconfigure(encoding="utf-8")
import importlib.util
spec = importlib.util.spec_from_file_location("d", ROOT/"scripts/2026-11-10-m8-b12-driver.py")
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
import pool as P0

recs = d.load_firstread(ROOT/"runs/early-probes/009-mechanism-library/20261110T1920-s2a3-firstread300")
gold = d.gold_map()

n_task_gold=0; inwin_task=0; inwin_gold=0; sl_task=0; sl_gold=0
lost_gold=0; lost_detail=[]
for r in recs:
    iid=r["iid"]; tgt=d.targets_of(gold,iid)
    if not tgt: continue
    n_task_gold+=1
    P=P0.Pool(iid); P.build(list(P0.issue_terms(iid)[0]))
    window=set(P.s0_paths[:15])
    read={tuple(k) for k in (r.get("read_keys") or [])}
    sl={(x["path"],x["qname"]) for x in (r.get("shortlist") or [])}
    inwin={k for k in tgt if k[0] in window} - read
    if inwin:
        inwin_task+=1; inwin_gold+=len(inwin)
    got=inwin & sl
    if got:
        sl_task+=1; sl_gold+=len(got)
    miss=inwin-sl
    if miss:
        lost_gold+=len(miss)
        for k in miss: lost_detail.append((iid,k[0],k[1]))
    P.close()

print("有 gold 的题            : %d" % n_task_gold)
print()
print("口径 1  窗口内未读 gold（无短名单截断）")
print("   题数 %d    gold 数 %d" % (inwin_task, inwin_gold))
print()
print("口径 2  再与短名单取交（= B0'/B1/B2 的实际可选项）")
print("   题数 %d    gold 数 %d" % (sl_task, sl_gold))
print()
print("短名单截断丢掉的 gold   : %d 个（%.1f%%）" % (lost_gold, 100.0*lost_gold/max(1,inwin_gold)))
print()
print("协议 §4.14.5 预估: 157 题 / 199 gold")
print("实测              : %d 题 / %d gold" % (sl_task, sl_gold))
print("差值题数 %d，gold %d" % (157-sl_task, 199-sl_gold))
