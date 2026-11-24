# -*- coding: utf-8 -*-
"""S2 语义信号探针（方向 09）：rerank / embedding 在词面分歧题上能否奏效。

本文件是**唯一**实现，判据在运行前写死在本 docstring 里，跑完不改。

================================================================
0. 这一轮要回答什么
================================================================

项目至今所有读数（M0–M5、A1–A4、R3/R5、B12、骨架、约束闭环、多查询融合）
**全部是词面或结构信号**：BM25 词项、文件名、行号跨度、import/containment 边。
embedding 与 rerank **一次都没有用过**。本探针只回答一件事：

    一个非词面、非结构的语义打分器，能否把 BM25 前 10 之外、但确实在池内的
    gold 函数捞回来？

不做的事：不提出机制、不改生产默认值、不改 docs/、不碰 data/、不动 pool.py。

================================================================
1. 预注册判据（运行前冻结，事后不改）
================================================================

E-1  主判据（决定是否扩到 294 题）
     融合臂（BM25 ⊕ 语义，RRF k=60）相对纯 BM25 在 40 题上：
       函数 R@10 提升 >= +3.0pp  且  McNemar 精确检验 p < 0.10
     → 通过才值得扩到 294 题；否则止损，本方向按负结果归档。

E-2  必须如实报纯语义臂
     若纯语义臂显著劣于 BM25（McNemar p < 0.05），**必须单独报出**，
     不得只报融合臂、不得因为「融合还行」就隐去纯语义的失败。
     这条是为防止「挑好看的那一臂汇报」。

E-3  成本必须可换算
     必须报「每题 token 与调用次数」，口径与 §4.16 零调用读数可比
     （同口径 = 每题函数数 × 每题 token；embed/rerank token 单独列，
      不与生成式 gen_calls 混算）。

附加（不是判据，但必须报，否则结果不可解释）：
  位置控制 —— 语义分是否只是另一种位置偏置。若语义分与 s0_rank 高度单调，
  则「语义有效」只是「重排了一遍名次」，必须写明。

RRF k=60 写死。**不得调参**。BM25 侧一律沿用 pool.py 的生产实现，不重写。

================================================================
2. 分层（运行前写死）
================================================================

候选宇宙：每题冻结池 U_200（pool.pool(200)），剔除测试文件。
（gold 落在测试文件的数量为 0/372，与 window-arms 同一口径。）

可评题（eligible）：池内**至少有一个** gold 函数。
  池外 gold 语义也捞不回来（不在候选里），算进分母会污染对照，故排除并单列数量。

分层键 r_min = min{ s0_rank : gold 函数在池内 }：
  分歧层 D : r_min > 10   —— BM25 前 10 没覆盖到 gold，语义有机会
  对照层 C : r_min <= 10  —— BM25 已经对了，语义不应把它弄坏

抽样（冻结，确定性，不看任何读数）：
  每题先按 r_min 分层，层内按 iid 字典序升序；D 取前 20、C 取前 20，共 40。
  若某层不足 20，则用另一层补足到 40，并在报告里写明实际构成。

================================================================
3. 三个臂（冻结）
================================================================

  A  BM25     冻结池内按 s0_rank 升序（生产口径，零成本）
  B  语义     按 rerank relevance_score 降序（同候选集、同数量）
  C  融合     RRF(A, B, k=60)，k 写死

指标（全部报）：
  ① 函数 R@10（分母 = 该题池内 gold 数）
  ② 前 10 覆盖该题全部池内 gold 的题数（多 gold 完整覆盖）
  ③ gold 文件 R@15（文件级，用 gold_files）
  ④ 任务级配对 McNemar 精确双侧检验（A vs B、A vs C）
  ⑤ 每题调用次数 / token / 耗时（E-3）

================================================================
4. 成本与可行性（§4.16 已定，不在本文件重算）
================================================================

  全仓内容编码  4.11M tok/快照 × 297 唯一快照 = 1,220M token  → 不可行
  故本探针**只在池内**（每题 ≤200 个函数体）做语义打分。
  生成式 TPM ≈ 3400/min（llm.py 实测）。embedding / rerank 走独立配额
  （llm.py:16），但**本探针必须先实测**，不得假设它们不受限——
  这正是 mode=smoke 要做的事。

================================================================
5. 模式（按任务书硬性顺序）
================================================================

  --mode api-probe   只探接口形状（每条 1 次极短调用），不产生任何结论
  --mode plan        零调用：算 eligible / 分层 / 抽 40 题，落盘 sample.json
  --mode smoke       步骤 1：3 题，实测 token 与耗时，外推 40 题成本
  --mode run         步骤 3：40 题三臂对照（仅在 smoke 成本可接受时）

**smoke 未报出成本之前不得跑 run。** 这是任务书的硬性顺序。

================================================================
6. 纪律
================================================================

- gold 只在评测端 join（evaluate.load_gold），绝不进任何打分函数。
- 对照臂只能是：本项目已有基线（BM25，pool.py）或已发表做法（RRF，k=60，
  Cormack et al. 2009）。**不得用 beta 或任何未发表内部实现做对照。**
- API 不可用 / 限流跑不完 → 如实报「未完成」，**不得用 mock 数据凑结论**。
- data/ 只读。

用法
----
    python scripts/2026-11-12-m8-semantic-probe.py --mode api-probe
    python scripts/2026-11-12-m8-semantic-probe.py --mode plan
    python scripts/2026-11-12-m8-semantic-probe.py --mode smoke
    python scripts/2026-11-12-m8-semantic-probe.py --mode run
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "experiments/009-mechanism-library/code"
sys.path.insert(0, str(CODE))
sys.stdout.reconfigure(encoding="utf-8")

RUN = ROOT / "runs/early-probes/2026-11-12-semantic-probe"
ENV = ROOT / ".env"

# ---- 冻结常数（判据的一部分，不得运行时改）----
RRF_K = 60
POOL_TOP = 200
SPLIT_RANK = 10          # r_min > SPLIT_RANK -> 分歧层
N_PER_LAYER = 20
N_SMOKE = 3

# rerank 单次最多送多少文档（服务端上限未知，先取保守值并在 smoke 里核）
RERANK_BATCH = 32
EMBED_BATCH = 32


# ---------------------------------------------------------------- 环境
def load_env(path: Path = ENV) -> dict:
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


ENVV = load_env()


CURL = "curl.exe"


def _post_urllib(base, path, key, payload, timeout):
    url = base.rstrip("/") + path
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post_curl(base, path, key, payload, timeout):
    """用 curl 传同一份 payload。

    **为什么必须这样**（2026-11-12 实测，见 runs/.../transport-diag.json）：
    同一 endpoint、同一 payload、同一密钥：
        Python urllib   SSL UNEXPECTED_EOF，成功率  ~0-25%
        Python requests ConnectionAborted 10053，成功率 ~10-25%
        curl（Windows Schannel）              成功率 100%
    即失败在**本机 Python 的 TLS 栈与服务的握手**，不在服务端、不在配额、
    不在 payload 大小（2 文档小请求同样失败）。换 curl 传同样的请求是
    **真实的 API 调用**，不是 mock —— 把传输层缺陷混进「信号是否有效」的
    结论才是不可接受的。
    """
    url = base.rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False)
    cmd = [CURL, "-sS", "--max-time", str(int(timeout)),
           "-X", "POST", url,
           "-H", "Content-Type: application/json",
           "-H", f"Authorization: Bearer {key}",
           "--data-binary", "@-"]
    p = subprocess.run(cmd, input=body.encode("utf-8"),
                       capture_output=True, timeout=timeout + 10)
    if p.returncode != 0:
        raise ConnectionError(
            f"curl rc={p.returncode}: {p.stderr.decode('utf-8', 'ignore')[:200]}")
    out = p.stdout.decode("utf-8", "ignore")
    if not out.strip():
        raise ConnectionError("curl 返回空体")
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise ConnectionError(f"非 JSON 响应: {out[:200]}")


def _post(base, path, key, payload, timeout=180):
    """统一 POST 入口。优先 curl（实测唯一稳定通道），失败则退回 urllib。

    返回 (body, 耗时秒)。
    """
    t0 = time.time()
    try:
        return _post_curl(base, path, key, payload, timeout), time.time() - t0
    except Exception as exc_curl:
        try:
            return (_post_urllib(base, path, key, payload, timeout),
                    time.time() - t0)
        except Exception as exc_url:
            raise ConnectionError(
                f"curl={str(exc_curl)[:90]} | urllib={str(exc_url)[:90]}")


def _retry_post(base, path, key, payload, label, max_retry=10, timeout=180):
    """两类失败分开退避（实测依据见 net-diag 模式）。

    传输层（SSL UNEXPECTED_EOF / 连接重置）：实测单次成功率约 40%（embedding）
    与 20%（rerank），**不是配额问题**——同一时刻另一个端点可能成功。
    故用**短间隔多次重试**（1.5s 基数，最多 10 次），不要长退避。

    HTTP 429 / TPM：真限流，用长退避。

    失败达上限即抛，**不静默返回空**——否则「接口失败」会被误报成「信号无效」。
    """
    last = None
    for attempt in range(max_retry):
        try:
            return _post(base, path, key, payload, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")
            except Exception:
                pass
            last = f"HTTP {e.code}: {body[:200]}"
            if e.code == 429 or "rate" in body.lower() or "limit" in body.lower():
                wait = min(120.0, 20.0 * (2 ** attempt))
                print(f"    [{label} 限流退避 {wait:.0f}s] {last[:100]}",
                      file=sys.stderr, flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"{label} 失败: {last}")
        except (urllib.error.URLError, ConnectionError, subprocess.TimeoutExpired,
                TimeoutError, OSError) as e:
            last = f"{type(e).__name__}: {e}"
            time.sleep(min(8.0, 1.5 * (2 ** min(attempt, 3))))
    raise RuntimeError(f"{label} 重试耗尽({max_retry}次): {last}")


# ---------------------------------------------------------------- 语义打分
def rerank_scores(query: str, docs: list[str]) -> tuple[list[float], dict]:
    """对 docs 打分，返回 (与 docs 同序的分数, 成本账)。

    用 rerank 而不选 embedding 的理由（写进报告）：
      embedding 需要每候选一个向量（200×1024 float）并在本地存/载，
      且 query 与 doc 分开编码；rerank 一次调用直接给「query-doc 联合相关度」，
      对「这个函数是否就是该改的地方」这一判断更对口，也少一次本地存储。
      两者 token 量级相同（都是 query + 全部 doc 文本），故成本不构成选择依据，
      区别在信号形态：cross-encoder 见过 query 与 doc 的交互，bi-encoder 没有。
    """
    base = ENVV.get("RERANK_BASE_URL", "")
    key = ENVV.get("RERANK_API_KEY", "")
    path = ENVV.get("RERANK_API_PATH", "/rerank")
    model = ENVV.get("RERANK_MODEL", "")
    if not (base and key and model):
        raise RuntimeError("RERANK_* 未配置")

    scores = [0.0] * len(docs)
    cost = {"calls": 0, "tokens": 0, "secs": 0.0, "server_reported": False}
    for start in range(0, len(docs), RERANK_BATCH):
        chunk = docs[start:start + RERANK_BATCH]
        payload = {"model": model, "query": query,
                   "documents": chunk, "top_n": len(chunk),
                   "return_documents": False}
        body, secs = _retry_post(base, path, key, payload, "rerank")
        cost["calls"] += 1
        cost["secs"] += secs
        # 实测响应形状（2026-11-12 逐字段核过，见 payload-diag / batch 探针）：
        #   body["meta"]["tokens"]["input_tokens"]   <- 真实计数在这里
        #   body["usage"] 恒为 null（rerank 端点不填 usage）
        # 旧写法只读 usage，导致三次重试都取不到值，把实测 token 静默降级成
        # 「按字符/4 估」——那会把估算冒充实测。现按 meta -> usage 顺序取。
        tk = None
        for container in (body.get("meta"), body.get("usage")):
            if not isinstance(container, dict):
                continue
            inner = container.get("tokens")
            if isinstance(inner, dict):
                v = inner.get("input_tokens")
                if isinstance(v, int):
                    tk = v
                    break
            v = container.get("total_tokens")
            if isinstance(v, int):
                tk = v
                break
        if isinstance(tk, int):
            cost["tokens"] += tk
            cost["server_reported"] = True
        for item in (body.get("results") or []):
            i = item.get("index")
            s = item.get("relevance_score")
            if isinstance(i, int) and 0 <= i < len(chunk) and s is not None:
                scores[start + i] = float(s)
    return scores, cost


def embed_cost_only(docs: list[str]) -> dict:
    """embedding 路径的成本对照（只用于 smoke 比价，不参与主对照）。"""
    base = ENVV.get("EMBEDDING_BASE_URL", "")
    key = ENVV.get("EMBEDDING_API_KEY", "")
    path = ENVV.get("EMBEDDING_API_PATH", "/embeddings")
    model = ENVV.get("EMBEDDING_MODEL", "")
    if not (base and key and model):
        raise RuntimeError("EMBEDDING_* 未配置")
    cost = {"calls": 0, "tokens": 0, "secs": 0.0, "server_reported": False,
            "dim": None}
    for start in range(0, len(docs), EMBED_BATCH):
        chunk = docs[start:start + EMBED_BATCH]
        payload = {"model": model, "input": chunk}
        body, secs = _retry_post(base, path, key, payload, "embed")
        cost["calls"] += 1
        cost["secs"] += secs
        u = body.get("usage") or {}
        tk = u.get("total_tokens")
        if not isinstance(tk, int):
            tk = u.get("prompt_tokens")
        if isinstance(tk, int):
            cost["tokens"] += tk
            cost["server_reported"] = True
        data = body.get("data") or []
        if data and cost["dim"] is None:
            emb = data[0].get("embedding") or []
            cost["dim"] = len(emb)
    return cost


# ---------------------------------------------------------------- 候选与文本
def func_text(w, f, max_chars=4000) -> str:
    """函数体原文（真实源码切片，不是分词重建）。"""
    content = w.content.get(f["path"]) or ""
    s, e = f.get("start"), f.get("end")
    if not content or not s or not e:
        return ""
    lines = content.splitlines()
    seg = "\n".join(lines[max(0, s - 1): e])
    return seg[:max_chars]


def build_task(iid: str):
    """零调用构造：候选池、文本、gold 对齐。gold 只读取用于分组，不进打分。"""
    import evaluate as E
    import p1_access as P1
    import pool as P0

    terms, text = P0.issue_terms(iid)
    w = P1.P1World(iid, query_mode="single")
    w.build(terms, q_text=text)
    p0 = w._p0
    cands = [f for f in p0.pool(POOL_TOP)
             if not P0._is_test_path(f["path"])]
    return {"iid": iid, "issue": text, "world": w, "cands": cands}


def rank_by_scores(cands, scores):
    idx = list(range(len(cands)))
    idx.sort(key=lambda i: (-scores[i], cands[i]["s0_rank"],
                            cands[i]["path"], cands[i]["qname"]))
    return [cands[i] for i in idx]


def rrf_fuse(list_a, list_b, k=RRF_K):
    """RRF 融合两路函数序。k 写死 60，不调。"""
    score = {}
    key_of = {}
    for lst in (list_a, list_b):
        for i, f in enumerate(lst):
            key = (f["path"], f["qname"])
            key_of[key] = f
            score[key] = score.get(key, 0.0) + 1.0 / (k + i + 1)
    order = sorted(score.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
    return [key_of[k_] for k_, _s in order]


# ---------------------------------------------------------------- 指标
def recall_at(pred, gold_set, k):
    head = {(f["path"], f["qname"]) for f in pred[:k]}
    return len(head & gold_set), len(gold_set)


def file_recall_at(pred, gold_files, k):
    head = {f["path"] for f in pred[:k]}
    return 1 if (head & set(gold_files)) else 0


def exact_binom_two_sided(k, n, p=0.5):
    if n <= 0:
        return None

    def lpmf(i):
        return (math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                + i * math.log(p) + (n - i) * math.log(1 - p))

    obs = lpmf(k)
    tot = 0.0
    for i in range(n + 1):
        v = lpmf(i)
        if v <= obs + 1e-9:
            tot += math.exp(v)
    return min(1.0, tot)


def mcnemar(a_task_hits, b_task_hits):
    """任务级配对：某题「前 K 覆盖该题全部池内 gold」= 1，否则 0。"""
    b = c = 0
    for iid in a_task_hits:
        ha, hb = a_task_hits[iid], b_task_hits.get(iid, 0)
        if ha and not hb:
            b += 1
        elif hb and not ha:
            c += 1
    n = b + c
    return {"a_only": b, "b_only": c, "n_discordant": n,
            "p_two_sided": round(exact_binom_two_sided(b, n), 4) if n else None}


def spearman(xs, ys):
    n = len(xs)
    if n < 3:
        return None

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1
            for t in range(i, j + 1):
                r[order[t]] = avg
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return num / (dx * dy) if dx and dy else None


# ---------------------------------------------------------------- 分层与抽样
POOL_CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"


def load_pool_cache() -> dict:
    """读 009 已落盘的池缓存（300 题，每题 pool=200 条，含 s0_rank）。

    为什么用缓存而不是每题重建 Pool：重建 300 次 Pool 要读 297 个唯一快照的
    全部文件内容（实测跑到 250 题 RSS 17.7 GB），而分层只需要 (path, qname,
    s0_rank)。**两者口径相同**——缓存就是 pool.pool(200) 的落盘结果。
    """
    out = {}
    with gzip.open(POOL_CACHE, "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            out[d["iid"]] = d["pool"]
    return out


def compute_eligible(limit=None):
    """零调用：算 eligible 与分层键 r_min。**不建 Pool，用池缓存。**"""
    import evaluate as E
    import pool as P0

    gold = E.load_gold(P0.lite_ids())
    cache = load_pool_cache()
    iids = sorted(gold)
    if limit:
        iids = iids[:limit]
    rows = []
    for iid in iids:
        g = gold[iid]
        tset = {tuple(t) for t in (g.get("targets") or [])}
        if not tset:
            rows.append({"iid": iid, "eligible": False, "why": "no_func_gold"})
            continue
        pool = cache.get(iid)
        if pool is None:
            rows.append({"iid": iid, "eligible": False, "why": "no_pool_cache"})
            continue
        pool_ranks = {}
        for f in pool:
            if P0._is_test_path(f["path"]):
                continue
            pool_ranks[(f["path"], f["qname"])] = f["s0_rank"]
        in_pool = [pool_ranks[t] for t in tset if t in pool_ranks]
        if not in_pool:
            rows.append({"iid": iid, "eligible": False, "why": "gold_not_in_pool",
                         "m": len(tset)})
            continue
        rows.append({"iid": iid, "eligible": True, "m_pool": len(in_pool),
                     "m_total": len(tset), "r_min": min(in_pool),
                     "layer": "D" if min(in_pool) > SPLIT_RANK else "C"})
    return rows


def sample_40(rows):
    D = [r for r in rows if r.get("eligible") and r["layer"] == "D"]
    C = [r for r in rows if r.get("eligible") and r["layer"] == "C"]
    D.sort(key=lambda r: r["iid"])
    C.sort(key=lambda r: r["iid"])
    pick = D[:N_PER_LAYER] + C[:N_PER_LAYER]
    if len(pick) < 2 * N_PER_LAYER:
        have = {(r["iid"], r["layer"]) for r in pick}
        for r in D[N_PER_LAYER:] + C[N_PER_LAYER:]:
            if len(pick) >= 2 * N_PER_LAYER:
                break
            if (r["iid"], r["layer"]) not in have:
                pick.append(r)
    return pick, {"n_D_available": len(D), "n_C_available": len(C),
                  "n_D_picked": sum(1 for r in pick if r["layer"] == "D"),
                  "n_C_picked": sum(1 for r in pick if r["layer"] == "C")}


# ---------------------------------------------------------------- 模式
def mode_api_probe():
    """只探接口形状：每条 1 次极短调用。不产生任何结论。"""
    out = {}
    base = ENVV.get("RERANK_BASE_URL", "")
    key = ENVV.get("RERANK_API_KEY", "")
    path = ENVV.get("RERANK_API_PATH", "/rerank")
    model = ENVV.get("RERANK_MODEL", "")
    docs = ["def parse(s): return int(s)", "def other(): pass"]
    # rerank 的 payload 形状因服务而异，逐个试；**任何一种失败都不算结论**，
    # 只是接口探测。真实失败在 smoke 里必须原样报出，不许换形状掩盖。
    shapes = {
        "vllm": {"model": model, "query": "bug in parsing",
                 "documents": docs, "top_n": 2, "return_documents": False},
        "vllm_no_topn": {"model": model, "query": "bug in parsing",
                         "documents": docs},
        "cohere": {"model": model, "query": "bug in parsing",
                   "documents": docs, "top_n": 2},
        "openai_rerank": {"model": model, "query": "bug in parsing",
                          "input": docs, "top_n": 2},
        "sf": {"model": model, "query": "bug in parsing",
               "documents": docs, "top_n": 2, "return_documents": False},
    }
    tried = {}
    for name, payload in shapes.items():
        try:
            body, secs = _retry_post(base, path, key, payload,
                                     "rerank-" + name, max_retry=12, timeout=60)
            tried[name] = {"ok": True, "secs": round(secs, 3),
                           "top_keys": sorted(body.keys()),
                           "n_results": len(body.get("results") or []),
                           "sample": (body.get("results") or [None])[0],
                           "usage": body.get("usage") or body.get("meta")}
            break
        except Exception as exc:
            tried[name] = {"ok": False, "err": str(exc)[:200]}
    ok_any = [k for k, v in tried.items() if v.get("ok")]
    out["rerank"] = {"ok": bool(ok_any),
                     "working_shape": ok_any[0] if ok_any else None,
                     "tried": tried}

    ebase = ENVV.get("EMBEDDING_BASE_URL", "")
    ekey = ENVV.get("EMBEDDING_API_KEY", "")
    epath = ENVV.get("EMBEDDING_API_PATH", "/embeddings")
    emodel = ENVV.get("EMBEDDING_MODEL", "")
    try:
        body, secs = _retry_post(ebase, epath, ekey,
                                 {"model": emodel,
                                  "input": ["hello", "def f(): pass"]},
                                 "embed-probe", max_retry=3)
        d = (body.get("data") or [{}])[0]
        out["embedding"] = {"ok": True, "secs": round(secs, 3),
                            "top_keys": sorted(body.keys()),
                            "n_vectors": len(body.get("data") or []),
                            "dim": len(d.get("embedding") or []),
                            "usage": body.get("usage")}
    except Exception as exc:
        out["embedding"] = {"ok": False, "err": str(exc)[:300]}

    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "api-probe.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


def mode_plan():
    rows = compute_eligible()
    pick, comp = sample_40(rows)
    n_el = sum(1 for r in rows if r.get("eligible"))
    print("=" * 78)
    print("零调用分层统计")
    print("=" * 78)
    print("扫题数 %d" % len(rows))
    print("  eligible（池内至少一个 gold）%d" % n_el)
    why = {}
    for r in rows:
        if not r.get("eligible"):
            why[r.get("why", "?")] = why.get(r.get("why", "?"), 0) + 1
    for k, v in sorted(why.items()):
        print("  排除 %-22s %d" % (k, v))
    print("\n抽样构成：D(分歧) %d / C(对照) %d（可用 D %d / C %d）"
          % (comp["n_D_picked"], comp["n_C_picked"],
             comp["n_D_available"], comp["n_C_available"]))
    print("\n%-42s %-3s %6s %5s" % ("iid", "层", "r_min", "m池内"))
    for r in pick:
        print("%-42s %-3s %6d %5d" % (r["iid"], r["layer"], r["r_min"], r["m_pool"]))
    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "sample.json").write_text(
        json.dumps({"rows_total": len(rows), "eligible": n_el,
                    "composition": comp,
                    "picked": pick,
                    "excluded": [r for r in rows if not r.get("eligible")]},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n已写 %s" % (RUN / "sample.json"))
    return pick


def _score_one(iid, want_embed_compare=False):
    """对单题做语义打分，返回候选、分数与成本。"""
    t = build_task(iid)
    w, cands, issue = t["world"], t["cands"], t["issue"]
    docs = [func_text(w, f) for f in cands]
    rr_scores, rr_cost = rerank_scores(issue, docs)
    res = {"iid": iid, "n_cands": len(cands), "rerank": rr_cost,
           "n_empty_doc": sum(1 for d in docs if not d),
           "doc_chars": sum(len(d) for d in docs)}
    if want_embed_compare:
        res["embed"] = embed_cost_only(docs[:EMBED_BATCH])
    return t, rr_scores, res


def mode_smoke(n=N_SMOKE):
    """步骤 1：n 题实测，外推 40 题。**先报成本，再决定是否继续。**"""
    pick = None
    sp = RUN / "sample.json"
    if sp.exists():
        pick = json.loads(sp.read_text(encoding="utf-8"))["picked"]
    else:
        pick = mode_plan()
    iids = [r["iid"] for r in pick[:n]]

    print("=" * 78)
    print("步骤 1：成本冒烟（%d 题，实测）" % len(iids))
    print("=" * 78)
    rows = []
    for iid in iids:
        t0 = time.time()
        t, scores, res = _score_one(iid, want_embed_compare=(iid == iids[0]))
        wall = time.time() - t0
        res["wall_s"] = round(wall, 2)
        rows.append(res)
        w = t["world"]
        w.close()
        del t
        print("  %-42s 候选 %3d  文本 %6d 字符  rerank %d 次 / %s tok / %.1fs"
              % (iid, res["n_cands"], res["doc_chars"],
                 res["rerank"]["calls"],
                 res["rerank"]["tokens"] if res["rerank"]["server_reported"]
                 else "≈%d" % (res["doc_chars"] // 4),
                 res["rerank"]["secs"]))
        sys.stdout.flush()

    n = len(rows)
    tok = [r["rerank"]["tokens"] if r["rerank"]["server_reported"]
           else r["doc_chars"] // 4 for r in rows]
    calls = [r["rerank"]["calls"] for r in rows]
    secs = [r["rerank"]["secs"] for r in rows]
    wall = [r["wall_s"] for r in rows]
    med = lambda v: statistics.median(v) if v else 0
    summary = {
        "n_tasks": n,
        "server_reported_tokens": all(r["rerank"]["server_reported"] for r in rows),
        "tokens_per_task_median": med(tok),
        "tokens_per_task_mean": round(sum(tok) / n, 1) if n else 0,
        "calls_per_task_median": med(calls),
        "rerank_secs_per_task_median": round(med(secs), 2),
        "wall_secs_per_task_median": round(med(wall), 2),
        "per_task": rows,
    }
    ext40 = {
        "tasks": 40,
        "tokens_total_est": int(med(tok) * 40),
        "calls_total_est": int(med(calls) * 40),
        "api_secs_est": round(med(secs) * 40, 1),
        "wall_secs_est": round(med(wall) * 40, 1),
        "wall_min_est": round(med(wall) * 40 / 60, 1),
    }
    if "embed" in rows[0]:
        e = rows[0]["embed"]
        summary["embed_probe_single_batch"] = e
        summary["note_embed"] = (
            "embedding 仅用首批 %d 文档比价；全量需 %d 批"
            % (EMBED_BATCH, math.ceil(rows[0]["n_cands"] / EMBED_BATCH)))
    summary["extrapolate_40"] = ext40

    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "smoke.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print("--- 实测中位 ---")
    print("  每题 rerank 调用   %s 次" % med(calls))
    print("  每题 token         %s%s" % (
        med(tok), "" if all(r["rerank"]["server_reported"] for r in rows)
        else "（服务端未返回 usage，按 字符/4 估）"))
    print("  每题 rerank 耗时   %.1f s" % med(secs))
    print("  每题总墙钟耗时     %.1f s" % med(wall))
    print()
    print("--- 外推 40 题 ---")
    print("  token 合计   ≈ %d" % ext40["tokens_total_est"])
    print("  调用合计     ≈ %d 次" % ext40["calls_total_est"])
    print("  API 耗时合计 ≈ %.0f s (%.1f min)" % (ext40["api_secs_est"],
                                                ext40["api_secs_est"] / 60))
    print("  墙钟耗时合计 ≈ %.0f s (%.1f min)" % (ext40["wall_secs_est"],
                                                ext40["wall_min_est"]))
    if summary.get("embed_probe_single_batch"):
        e = summary["embed_probe_single_batch"]
        print("  [比价] embedding 首批 %d 文档：%s tok / %.1fs"
              % (EMBED_BATCH,
                 e["tokens"] if e["server_reported"] else "≈%d" % 0,
                 e["secs"]))
    print("\n已写 %s" % (RUN / "smoke.json"))
    return summary


def mode_run(limit=None):
    """步骤 3：40 题三臂对照。仅在 smoke 成本可接受后运行。"""
    import evaluate as E
    import pool as P0

    sp = RUN / "sample.json"
    if not sp.exists():
        raise SystemExit("先跑 --mode plan")
    picked = json.loads(sp.read_text(encoding="utf-8"))["picked"]
    if limit:
        picked = picked[:limit]

    gold = E.load_gold(P0.lite_ids())
    K = 10
    arms = ("A_bm25", "B_sem", "C_rrf")
    per = {a: {} for a in arms}
    task_full = {a: {} for a in arms}
    costs = []
    pos_ctrl = []

    print("=" * 78)
    print("步骤 3：%d 题三臂对照（BM25 / 语义 / RRF k=%d）" % (len(picked), RRF_K))
    print("=" * 78)
    t_all = time.time()
    for n, r in enumerate(picked, 1):
        iid = r["iid"]
        t, scores, cost = _score_one(iid)
        w, cands = t["world"], t["cands"]
        g = gold.get(iid) or {}
        gset = {(p, q) for p, q in (g.get("targets") or [])}
        gfiles = set(g.get("gold_files") or [])
        pool_keys = {(f["path"], f["qname"]) for f in cands}
        gset_pool = gset & pool_keys
        if not gset_pool:
            w.close(); del t
            continue

        A = list(cands)                       # s0_rank 升序
        B = rank_by_scores(cands, scores)     # 语义降序
        C = rrf_fuse(A, B)                    # RRF k=60
        preds = {"A_bm25": A, "B_sem": B, "C_rrf": C}

        rec = {"iid": iid, "layer": r["layer"], "r_min": r["r_min"],
               "m_pool": len(gset_pool)}
        for a in arms:
            hit, m = recall_at(preds[a], gset_pool, K)
            allhit = 1 if hit == m else 0
            task_full[a][iid] = allhit
            pred_rank = {}
            for pos, f in enumerate(preds[a][:K], 1):
                pred_rank[(f["path"], f["qname"])] = pos
            rec[a] = {"hits": hit, "m": m, "recall": hit / m,
                      "full": allhit,
                      "file_r15": file_recall_at(preds[a], gfiles, 15)}
        # 位置控制：语义分 vs BM25 名次（是否只是另一种位置偏置）
        rho_all = spearman([float(f["s0_rank"]) for f in cands], scores)
        pos_ctrl.append({"iid": iid, "layer": r["layer"],
                         "rho_sem_vs_s0rank": round(rho_all, 4)
                         if rho_all is not None else None,
                         "rho_rank_in_pool": round(
                             spearman([float(i + 1) for i in range(len(cands))],
                                      scores) or 0.0, 4)})
        rec["cost"] = {"rerank_calls": cost["rerank"]["calls"],
                       "rerank_tokens": cost["rerank"]["tokens"],
                       "rerank_tokens_estimated": not cost["rerank"]["server_reported"],
                       "secs": round(cost["rerank"]["secs"], 2),
                       "n_cands": cost["n_cands"],
                       "doc_chars": cost["doc_chars"]}
        per["A_bm25"][iid] = rec
        costs.append(rec["cost"])
        w.close(); del t
        if n % 5 == 0:
            print("  %d/%d  %.0fs" % (n, len(picked), time.time() - t_all),
                  flush=True)

    # ---- 汇总 ----
    def agg(a):
        vals = [v[a]["recall"] for v in per["A_bm25"].values()]
        fulls = [v[a]["full"] for v in per["A_bm25"].values()]
        f15 = [v[a]["file_r15"] for v in per["A_bm25"].values()]
        return {"n": len(vals),
                "recall@10": 100 * sum(vals) / len(vals) if vals else None,
                "full@10_tasks": sum(fulls),
                "file_r15_pct": 100 * sum(f15) / len(f15) if f15 else None}

    res = {a: agg(a) for a in arms}
    res["mcnemar"] = {"A_vs_B": mcnemar(task_full["A_bm25"], task_full["B_sem"]),
                      "A_vs_C": mcnemar(task_full["A_bm25"], task_full["C_rrf"])}
    res["layerwise"] = {"D": {"n": sum(1 for v in per["A_bm25"].values() if v["layer"] == "D")},
                        "C": {"n": sum(1 for v in per["A_bm25"].values() if v["layer"] == "C")}}
    for lay in ("D", "C"):
        sub = [v for v in per["A_bm25"].values() if v["layer"] == lay]
        if sub:
            for a in arms:
                res["layerwise"][lay][a] = {
                    "recall@10": 100 * sum(v[a]["recall"] for v in sub) / len(sub),
                    "full@10_tasks": sum(v[a]["full"] for v in sub)}

    delta = (res["C_rrf"]["recall@10"] or 0) - (res["A_bm25"]["recall@10"] or 0)
    p_c = res["mcnemar"]["A_vs_C"]["p_two_sided"]
    e1 = bool(delta >= 3.0 and p_c is not None and p_c < 0.10)
    p_b = res["mcnemar"]["A_vs_B"]["p_two_sided"]
    d_b = (res["B_sem"]["recall@10"] or 0) - (res["A_bm25"]["recall@10"] or 0)
    e2 = bool(d_b < 0 and p_b is not None and p_b < 0.05)
    res["criteria"] = {
        "E-1": {"delta_pp": round(delta, 2), "mcnemar_p": p_c,
                "threshold": "+3.0pp and p<0.10", "pass": e1},
        "E-2": {"sem_vs_bm25_delta_pp": round(d_b, 2), "mcnemar_p": p_b,
                "worse_and_significant": e2,
                "must_report": "纯语义臂结果必须单列，不得只报融合臂"},
        "E-3": {"tokens_per_task_median": statistics.median(
                    [c["rerank_tokens"] if not c["rerank_tokens_estimated"]
                     else c["doc_chars"] // 4 for c in costs]) if costs else None,
                "calls_per_task_median": statistics.median(
                    [c["rerank_calls"] for c in costs]) if costs else None,
                "server_reported": all(not c["rerank_tokens_estimated"] for c in costs)},
    }
    rhos = [p["rho_sem_vs_s0rank"] for p in pos_ctrl
            if p["rho_sem_vs_s0rank"] is not None]
    res["position_control"] = {
        "n": len(rhos),
        "spearman_sem_vs_s0rank_median": round(statistics.median(rhos), 4) if rhos else None,
        "spearman_sem_vs_s0rank_mean": round(sum(rhos) / len(rhos), 4) if rhos else None,
        "interpretation": ("语义分与 BM25 名次高度负相关时，"
                           "语义臂只是重排名次，不能称『语义有效』"),
        "per_task": pos_ctrl,
    }
    res["per_task"] = per["A_bm25"]
    res["wall_s"] = round(time.time() - t_all, 1)

    print()
    print("=== 三臂主指标（%d 题）===" % res["A_bm25"]["n"])
    print("%-10s %10s %14s %12s" % ("臂", "R@10", "完整覆盖题数", "文件R@15"))
    for a in arms:
        print("%-10s %9.2f%% %14d %11.2f%%"
              % (a, res[a]["recall@10"], res[a]["full@10_tasks"],
                 res[a]["file_r15_pct"]))
    print()
    print("=== 分层 ===")
    for lay, nm in (("D", "分歧层 r_min>10"), ("C", "对照层 r_min<=10")):
        d = res["layerwise"][lay]
        if "A_bm25" not in d:
            continue
        print("%s (n=%d): " % (nm, d["n"])
              + "  ".join("%s %.2f%%" % (a, d[a]["recall@10"]) for a in arms))
    print()
    print("=== McNemar（任务级，前10覆盖全部池内 gold）===")
    for k, v in res["mcnemar"].items():
        print("  %-8s a_only %2d  b_only %2d  discordant %2d  p=%s"
              % (k, v["a_only"], v["b_only"], v["n_discordant"], v["p_two_sided"]))
    print()
    print("=== 判据 ===")
    print("  E-1 融合 vs BM25  Δ=%+.2fpp  p=%s  → %s"
          % (delta, p_c, "PASS" if e1 else "FAIL"))
    print("  E-2 纯语义 vs BM25 Δ=%+.2fpp  p=%s  → %s"
          % (d_b, p_b, "显著更差（必须报）" if e2 else "未显著更差"))
    print("  E-3 每题 token 中位 %s  调用中位 %s"
          % (res["criteria"]["E-3"]["tokens_per_task_median"],
             res["criteria"]["E-3"]["calls_per_task_median"]))
    pc = res["position_control"]
    print("  位置控制 Spearman(语义分, s0_rank) 中位 %s（n=%d）"
          % (pc["spearman_sem_vs_s0rank_median"], pc["n"]))

    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "result.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n已写 %s" % (RUN / "result.json"))
    return res


def mode_transport_diag(n=6):
    """传输层诊断：同一请求分别用 curl 与 urllib，比成功率。

    这一步是**结论的前置条件**：如果 API 根本调不动，那么「语义信号无效」
    这个结论是假的。必须先证明调用通道可用，任何语义读数才有意义。
    """
    import requests  # 仅诊断用；不可用则跳过
    base = ENVV["EMBEDDING_BASE_URL"].rstrip("/")
    path = ENVV["EMBEDDING_API_PATH"]
    key = ENVV["EMBEDDING_API_KEY"]
    payload = {"model": ENVV["EMBEDDING_MODEL"], "input": ["hello world"]}

    rbase = ENVV["RERANK_BASE_URL"].rstrip("/")
    rpath = ENVV["RERANK_API_PATH"]
    rkey = ENVV["RERANK_API_KEY"]
    rpayload = {"model": ENVV["RERANK_MODEL"], "query": "q",
                "documents": ["a", "b"], "top_n": 2}

    out = {}
    for name, (b, p, k, pl) in {
            "embedding": (base, path, key, payload),
            "rerank": (rbase, rpath, rkey, rpayload)}.items():
        rec = {}
        # curl
        ok = 0
        for _ in range(n):
            try:
                _post_curl(b, p, k, pl, 60)
                ok += 1
            except Exception:
                pass
            time.sleep(0.5)
        rec["curl_ok"] = f"{ok}/{n}"
        # urllib
        ok = 0
        for _ in range(n):
            try:
                _post_urllib(b, p, k, pl, 60)
                ok += 1
            except Exception:
                pass
            time.sleep(0.5)
        rec["urllib_ok"] = f"{ok}/{n}"
        # requests
        try:
            s = requests.Session()
            ok = 0
            for _ in range(n):
                try:
                    r = s.post(b + p,
                               headers={"Content-Type": "application/json",
                                        "Authorization": "Bearer " + k},
                               json=pl, timeout=60)
                    if r.status_code == 200:
                        ok += 1
                except Exception:
                    pass
                time.sleep(0.5)
            rec["requests_ok"] = f"{ok}/{n}"
        except Exception as exc:
            rec["requests_ok"] = f"unavailable: {exc}"[:120]
        out[name] = rec
        print(name, rec, flush=True)

    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "transport-diag.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def mode_payload_diag():
    """payload 规模诊断：找出 rerank 在多大请求体上开始稳定失败。

    动机：smoke 首题即 10 次重试全失败，而 2 文档的探测请求能成功。
    必须分清「服务不稳」与「请求体过大」——后者是**我们必须适配的接口约束**，
    前者是环境问题，两者对能不能跑完 40 题的结论完全不同。
    """
    import pool as P0
    rows = []
    iid = "astropy__astropy-12907"
    t = build_task(iid)
    w, cands, issue = t["world"], t["cands"], t["issue"]
    docs = [func_text(w, f) for f in cands]
    print("候选 %d 个，文本合计 %d 字符" % (len(docs), sum(len(d) for d in docs)))
    for n in (2, 8, 16, 32, 64):
        chunk = docs[:n]
        payload = {"model": ENVV.get("RERANK_MODEL", ""), "query": issue,
                   "documents": chunk, "top_n": len(chunk),
                   "return_documents": False}
        size = len(json.dumps(payload).encode("utf-8"))
        rec = {"n_docs": n, "payload_bytes": size}
        t0 = time.time()
        try:
            body, secs = _retry_post(ENVV["RERANK_BASE_URL"],
                                     ENVV["RERANK_API_PATH"],
                                     ENVV["RERANK_API_KEY"], payload,
                                     "payload-%d" % n, max_retry=4,
                                     timeout=120)
            u = body.get("usage") or {}
            rec.update({"ok": True, "secs": round(secs, 2),
                        "tokens": (u.get("tokens") or {}).get("input_tokens"),
                        "n_results": len(body.get("results") or [])})
        except Exception as exc:
            rec.update({"ok": False, "err": str(exc)[:160],
                        "elapsed": round(time.time() - t0, 1)})
        rows.append(rec)
        print(json.dumps(rec, ensure_ascii=False), flush=True)
        time.sleep(2)
    w.close()
    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "payload-diag.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return rows


def mode_net_diag(tries=5, gap=15.0):
    """网络可达性诊断：同一极短请求重复 N 次，间隔 gap 秒。

    目的：区分「配额/限流」与「传输层不稳定」。前者会给 HTTP 429，
    后者表现为 SSL EOF / 连接重置——两者对结论的含义完全不同，
    不能混为一谈（混了就会把「网络抖动」误报成「语义信号无效」）。
    """
    rows = []
    base = ENVV.get("EMBEDDING_BASE_URL", "")
    key = ENVV.get("EMBEDDING_API_KEY", "")
    epath = ENVV.get("EMBEDDING_API_PATH", "/embeddings")
    emodel = ENVV.get("EMBEDDING_MODEL", "")
    rbase = ENVV.get("RERANK_BASE_URL", "")
    rkey = ENVV.get("RERANK_API_KEY", "")
    rpath = ENVV.get("RERANK_API_PATH", "/rerank")
    rmodel = ENVV.get("RERANK_MODEL", "")

    for i in range(tries):
        rec = {"try": i}
        try:
            body, secs = _post(base, epath, key,
                               {"model": emodel, "input": ["hello world"]},
                               timeout=45)
            rec["embed"] = {"ok": True, "secs": round(secs, 3),
                            "usage": body.get("usage")}
        except urllib.error.HTTPError as e:
            rec["embed"] = {"ok": False, "http": e.code,
                            "body": e.read().decode("utf-8", "ignore")[:200]}
        except Exception as e:
            rec["embed"] = {"ok": False, "err": f"{type(e).__name__}: {e}"[:200]}
        try:
            body, secs = _post(rbase, rpath, rkey,
                               {"model": rmodel, "query": "q",
                                "documents": ["a", "b"], "top_n": 2},
                               timeout=45)
            rec["rerank"] = {"ok": True, "secs": round(secs, 3),
                             "n": len(body.get("results") or []),
                             "keys": sorted(body.keys())}
        except urllib.error.HTTPError as e:
            rec["rerank"] = {"ok": False, "http": e.code,
                             "body": e.read().decode("utf-8", "ignore")[:200]}
        except Exception as e:
            rec["rerank"] = {"ok": False, "err": f"{type(e).__name__}: {e}"[:200]}
        rows.append(rec)
        print(i, "embed", rec["embed"], "| rerank", rec["rerank"], flush=True)
        if i < tries - 1:
            time.sleep(gap)
    RUN.mkdir(parents=True, exist_ok=True)
    (RUN / "net-diag.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True,
                    choices=("api-probe", "net-diag", "transport-diag",
                             "payload-diag", "plan", "smoke", "run"))
    ap.add_argument("--n", type=int, default=N_SMOKE)
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args()
    RUN.mkdir(parents=True, exist_ok=True)
    if a.mode == "api-probe":
        mode_api_probe()
    elif a.mode == "net-diag":
        mode_net_diag()
    elif a.mode == "transport-diag":
        mode_transport_diag()
    elif a.mode == "payload-diag":
        mode_payload_diag()
    elif a.mode == "plan":
        mode_plan()
    elif a.mode == "smoke":
        mode_smoke(a.n)
    else:
        mode_run(a.limit)


if __name__ == "__main__":
    main()
