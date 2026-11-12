
"""【本脚本的读数已作废，不可引用；保留作反面教材】

## 为什么作废（2026-11-12 08:45，协议 §4.24.5）

本脚本想测「把 query 从 issue 原文换成人写需求，BM25 能涨多少」。
它跑出了「需求反而更差」（K=10：24.79% vs 33.33%），**那个结论是错的**。

根因是测度错误：beta 的需求 claim 是**中文**写的（76.6% 的字符是中文），
而本项目分词器（coverage004.tokenize_text）只认英文标识符，整句中文被丢弃。示例：

    claim: 确定 HttpResponse 当前如何处理传入的 memoryview 对象……
    分词 -> [http, response, memoryview, content]

即本脚本测的其实是「把中文句子扔掉、只剩 1 个英文 token 会怎样」，
与「人写需求有没有用」无关。

## 这个错误最危险的地方

它产生了一个**方向明确、看起来合理**的负结论（「人工标注没用」）。
如果不是多查了一步语言构成，它会直接推翻用户关于需求标注价值的判断。

## 正确的做法

见 scripts/2026-11-12-m8-multiquery-bm25.py：不依赖任何人工标注，
把 issue 原文自己切碎成多条 query，各自查同一个 BM25 再融合。
294 题实测 K=10 从 36.29% 提升到 42.20%（+5.91pp，p=0.0186）。

## 原始意图（已无法用本脚本实现）

把 query 从 issue 原文换成人写需求，测「人工需求标注」这一数据资产的价值。
若要重做，必须先解决中文分词（或改用英文版 claim），否则读数无意义。
"""
import json, gc, os, sys, time
from collections import Counter
from pathlib import Path
ROOT = Path(r"E:/Code_Personal/Subject/evident")
sys.path.insert(0, str(ROOT/"experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")
import evaluate as E, pool as P0, p1_access as P1

def rss_mb():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])/1024
    except Exception:
        pass
    try:
        import ctypes, ctypes.wintypes
        class PMC(ctypes.Structure):
            _fields_=[("cb",ctypes.c_ulong),("PageFaultCount",ctypes.c_ulong),
                      ("PeakWorkingSetSize",ctypes.c_size_t),("WorkingSetSize",ctypes.c_size_t),
                      ("QuotaPeakPagedPoolUsage",ctypes.c_size_t),("QuotaPagedPoolUsage",ctypes.c_size_t),
                      ("QuotaPeakNonPagedPoolUsage",ctypes.c_size_t),("QuotaNonPagedPoolUsage",ctypes.c_size_t),
                      ("PagefileUsage",ctypes.c_size_t),("PeakPagefileUsage",ctypes.c_size_t)]
        pmc=PMC(); pmc.cb=ctypes.sizeof(PMC)
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(),
                                                 ctypes.byref(pmc), pmc.cb)
        return pmc.WorkingSetSize/1024/1024
    except Exception:
        return -1.0

def is_test(p):
    segs = p.split("/")
    if any(s in ("test","tests","testing") for s in segs[:-1]): return True
    b = segs[-1]
    return b.startswith("test_") or b.endswith("_test.py") or b=="test.py" or b.startswith("conftest")

reqp = Path(r"E:/Code_Personal/Subject/evident-beta/data/处理数据/需求处理数据-type/benchmark_merged.jsonl")
beta_req = {}
with reqp.open(encoding="utf-8") as f:
    for line in f:
        if not line.strip(): continue
        d = json.loads(line)
        beta_req.setdefault(d["instance_id"], d)

gold = E.load_gold(P0.lite_ids())
iids = sorted([i for i in gold if gold[i]["targets"] and i in beta_req])[:100]
print("题数 %d  RSS 起始 %.0f MB" % (len(iids), rss_mb()), flush=True)

KS = [6,10,20,40]
acc = {k:{K:0 for K in KS} for k in ("issue","req","evid","union")}
tot = 0; done = 0
t0 = time.time()
try:
    for n, iid in enumerate(iids, 1):
        w = None
        try:
            terms, text = P0.issue_terms(iid)
            w = P1.P1World(iid)
            w.build(terms)
            allf = w.all_functions()
            meta, cnts = [], []
            for f in allf:
                body = w.read_function(f, max_lines=None) or ""
                toks = P0.tokenize_text(f["qname"] or "")*2 + P0.tokenize_text(body)
                if not toks: continue
                meta.append(f); cnts.append(Counter(toks))
            if not meta: continue
            bm = P0.BM25(cnts, [max(1,sum(c.values())) for c in cnts])
            def rank(qtext):
                q = P0.tokenize_text(qtext)
                if not q: return []
                sc = bm.score_query(q)
                order = sorted(range(len(meta)), key=lambda i:(-sc[i], meta[i]["path"], meta[i]["qname"]))
                return [(meta[i]["path"], meta[i]["qname"]) for i in order[:40]]
            d = beta_req.get(iid) or {}
            reqs = d.get("requirements") or []
            issue_r = rank(text)
            req_r   = rank(" ".join((r.get("claim") or "")+" "+(r.get("issue_evidence") or "") for r in reqs))
            evid_r  = rank(" ".join((r.get("issue_evidence") or "") for r in reqs if r.get("issue_evidence")))
            u=[]
            for x in req_r+evid_r+issue_r:
                if x not in u: u.append(x)
            tg = {(a,b) for a,b in gold[iid]["targets"]}
            tot += len(tg); done += 1
            for K in KS:
                acc["issue"][K] += len(set(issue_r[:K])&tg)
                acc["req"][K]   += len(set(req_r[:K])&tg)
                acc["evid"][K]  += len(set(evid_r[:K])&tg)
                acc["union"][K] += len(set(u[:K])&tg)
        finally:
            if w is not None: w.close()
            del w
            gc.collect()
        if n % 10 == 0:
            print("  %3d/%d  RSS %.0f MB  %.0fs" % (n, len(iids), rss_mb(), time.time()-t0), flush=True)
        if rss_mb() > 4096:
            print("[中止] RSS 超 4 GB", flush=True); break
except KeyboardInterrupt:
    print("[中止] 用户中断", flush=True)

print()
print("完成 %d 题，gold %d 个，总耗时 %.0fs" % (done, tot, time.time()-t0))
print()
print("%4s %12s %12s %12s %12s" % ("K","issue原文","beta需求","需求证据","三路并集"))
for K in KS:
    print("%4d %11.2f%% %11.2f%% %11.2f%% %11.2f%%" % (K,
        100*acc["issue"][K]/tot, 100*acc["req"][K]/tot,
        100*acc["evid"][K]/tot, 100*acc["union"][K]/tot))
json.dump({k:{str(K):v for K,v in vv.items()} for k,vv in acc.items()} | {"tot":tot,"done":done},
          open(ROOT/"scratch/qcmp_result.json","w",encoding="utf-8"))
