"""池缓存：把建好的池落盘，供多个机制复用。

为什么需要
----------
`Pool.build()` 每题要做全仓 BM25 + 两万余函数的 tokenize，实测约 **10.4s/题**。
若 7 个机制各跑一遍全量，光建池就要 6 小时。建池结果与机制无关，
故缓存一次、复用多次。

缓存内容（每题）
  s0_paths   S0 文件序（前 10 即可，保留前 20 备用）
  pool       冻结池前 200 个函数的元数据

用法
----
    from pool_cache import build_cache, CachedPool

    build_cache()                    # 一次性建好，约 52 min
    p = CachedPool(iid)
    cand = p.pool(200)               # 与 Pool.pool 同形
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "runs/early-probes/009-mechanism-library/pool_cache.jsonl.gz"
POOL_TOP = 200
S0_KEEP = 20


def build_cache(iids=None, out: Path = CACHE, verbose=True):
    """为每题建池并落盘。幂等：已存在的题会跳过。"""
    import pool as P

    done = set()
    if out.exists():
        with gzip.open(out, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    done.add(json.loads(line)["iid"])
    if verbose:
        print(f"已缓存 {len(done)} 题")

    if iids is None:
        iids = sorted(P.lite_ids())
    todo = [i for i in iids if i not in done]
    if not todo:
        if verbose:
            print("无需新建")
        return len(done)

    if verbose:
        print(f"待建 {len(todo)} 题 → {out}")
    mode = "at" if out.exists() else "wt"
    n_ok = n_err = 0
    with gzip.open(out, mode, encoding="utf-8") as f:
        for n, iid in enumerate(todo, 1):
            try:
                p = P.Pool(iid)
                terms, _ = P.issue_terms(iid)
                p.build(terms)
                rec = {
                    "iid": iid,
                    "snapshot_id": p.snapshot_id,
                    "n_files": len(p.paths),
                    "n_functions": len(p.functions),
                    "s0_paths": p.s0_paths[:S0_KEEP],
                    "pool": [{k: c[k] for k in
                              ("path", "qname", "s0_rank", "in_file_rank",
                               "score", "start", "end")}
                             for c in p.pool(POOL_TOP)],
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                p.close()
                n_ok += 1
            except Exception as e:
                n_err += 1
                if verbose:
                    print(f"  ! {iid}: {type(e).__name__}: {e}")
            if verbose and n % 10 == 0:
                print(f"  ... {n}/{len(todo)}  ok={n_ok} err={n_err}")
    if verbose:
        print(f"完成 ok={n_ok} err={n_err} 累计 {len(done)+n_ok} 题")
    return len(done) + n_ok


class CachedPool:
    """与 Pool 的消费接口兼容的轻量包装。"""

    def __init__(self, iid: str, cache: Path = CACHE):
        with gzip.open(cache, "rt", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec["iid"] == iid:
                    self.iid = iid
                    self.snapshot_id = rec["snapshot_id"]
                    self.s0_paths = rec["s0_paths"]
                    self._pool = rec["pool"]
                    return
        raise KeyError(f"缓存无 {iid}")

    def pool(self, top: int = POOL_TOP):
        return self._pool[:top]

    def close(self):
        pass


def has_cache(cache: Path = CACHE) -> bool:
    return cache.exists() and cache.stat().st_size > 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    build_cache()
