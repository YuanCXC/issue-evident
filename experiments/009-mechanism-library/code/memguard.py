"""进程内存守卫：把「不要泄漏」从人的记忆里拿出来，变成代码里的硬闸门。

为什么需要这个模块
------------------
2026-11-13 事故：脚本逐题新建 P1World 却从不 close()，而 pool.Pool._cache 是
**类级**字典（按 snapshot_id 缓存整个快照的源码分词）。Lite 300 有 297 个唯一
快照，等于每题囤一整份仓库，跑到 260/294 时 RSS 19.5 GB，把整机内存吃满。

用户已就此不满四次。根因不是「某次忘了写 close」，而是三件事：
  1. 缓存的**生命周期由调用方负责**，而调用方每写一个新脚本就重新犯一次错；
  2. 泄漏的**表现是延迟的**——前 100 题看起来一切正常；
  3. 没有任何**独立于作者记忆**的终止条件。

本模块解决第 3 条；第 1 条在 pool.Pool 的缓存上界里解决（见 Pool.CACHE_MAX）。

用法
----
    import memguard
    memguard.watch(limit_mb=6000)   # 后台线程兜底，超了立即终止
    ...
    memguard.check()                # 或逐轮显式检查（推荐，便于先落盘再退）

watch() 用 os._exit 而不是 sys.exit：泄漏往往伴随巨大的 Python 堆，
抛 SystemExit 后解释器还要走清理路径，那一刻可能已经在交换分区上爬行。
先死得干脆，把已经写出去的文件保住，比优雅退出重要。
"""
from __future__ import annotations

import os
import sys
import threading
import time

DEFAULT_LIMIT_MB = 6000
"""默认上限。单快照实测 100-400 MB，正常单进程峰值不超过 1 GB；
6 GB 已高出正常用量十倍，触发即一定是泄漏，而不是「跑得比较大」。"""


def rss_mb() -> float:
    """当前进程常驻内存（MB）。取不到返回 -1，绝不抛异常打断主流程。"""
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        pass
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    except Exception:
        return -1.0


def check(limit_mb: float = DEFAULT_LIMIT_MB, note: str = "") -> float:
    """超限即 os._exit(9)。返回当前 RSS，便于调用方打印。"""
    cur = rss_mb()
    if 0 <= cur and cur > limit_mb:
        sys.stderr.write(
            "\n!! 内存守卫触发：RSS %.0f MB 超过上限 %.0f MB%s\n"
            "   已写出到磁盘的中间结果保留，可用断点续跑继续。\n"
            % (cur, limit_mb, ("（" + note + "）") if note else ""))
        sys.stderr.flush()
        os._exit(9)
    return cur


_watching = {"on": False}


def watch(limit_mb: float = DEFAULT_LIMIT_MB, interval: float = 2.0) -> bool:
    """起一个 daemon 线程定期采样。已在跑则返回 False，不重复起。

    与 check() 的分工：watch 兜住「卡在长循环里、根本没机会调 check」的情况；
    check 负责「在能安全落盘的位置停下」。两者都要有。
    """
    if _watching["on"]:
        return False
    _watching["on"] = True

    def _loop():
        while True:
            time.sleep(interval)
            cur = rss_mb()
            if 0 <= cur and cur > limit_mb:
                sys.stderr.write(
                    "\n!! 内存看门狗触发：RSS %.0f MB 超过上限 %.0f MB，立即终止进程。\n"
                    % (cur, limit_mb))
                sys.stderr.flush()
                os._exit(9)

    t = threading.Thread(target=_loop, name="memguard", daemon=True)
    t.start()
    return True
