#!/usr/bin/env python3
"""从 DSH 会话日志里抢救文本文件的历史内容。

用途
----
当某个文本文件被误写 / 误删、且工作区没有版本控制时，DSH 的会话日志仍保留着
每一次 `read` 返回的内容（带行号）与每一次 `write` / `edit` 的载荷。
本脚本把这些历史提取出来，供人工核对后重建文件。

本脚本**只提取，不写回**。重建必须由人用编辑工具完成——自动重放会被行号漂移、
跨版本差异污染，实测不可靠（详见文末「为什么不做自动重放」）。

用法
----
    # 1) 列出所有会话里与目标文件相关的快照，按行数排序
    python scripts/2026-11-08-session-recover.py list --name 研究记录.md

    # 2) 导出最大的单一连续快照（未被跨版本污染的片段）
    python scripts/2026-11-08-session-recover.py snapshot --name 研究记录.md --out /tmp/snap.md

    # 3) 导出所有 write / edit 载荷（新的正文片段，常含完整小节）
    python scripts/2026-11-08-session-recover.py payloads --name 研究记录.md --outdir /tmp/payloads

    # 4) 指定会话（默认扫描当前工作目录对应的全部会话）
    python ... --session session-283ebf05 --session session-1e63a392 ...

参数
----
--name      目标文件名（子串匹配，如 `2026-11-07-候选晋级方向研究记录.md`）
--root      会话根目录，默认 `~/.dsh/sessions/--<cwd 转义>--`
--session   只扫描指定会话目录（可重复）
--min-rows  list/snapshot 模式的最小行数，默认 5

依赖：`zstandard`（`pip install zstandard`）。日志格式为 zstd 压缩的 JSONL，
可能包含多帧，故用 stream_reader 逐帧累加解压。

为什么不做自动重放
------------------
实测把「初始 write + 全部 edit」按时间顺序重放，会在 `old_string` 匹配失败处
断链（会话日志里同一 tool call 常有多条重复记录，去重策略不同结果不同），
且文件增长导致行号漂移，使按行号合并不同快照会把不同版本拼在一起。
唯一可靠的路径是：**人工**从单一连续快照 + 新正文载荷里挑选段落拼装，
再用 `scripts/2026-11-08-doc-content-guard.py` 做内容丢失校验。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from pathlib import Path

try:
    import zstandard as zstd
except ImportError:  # pragma: no cover
    sys.exit("需要 zstandard：pip install zstandard")


# ---------------------------------------------------------------- 日志读取

def session_root_for_cwd(cwd: Path) -> Path:
    """把 cwd 转成 DSH 的会话目录名：`--E-Code-...-evident--`。"""
    slug = str(cwd).replace("\\", "-").replace("/", "-").replace(":", "")
    return Path.home() / ".dsh" / "sessions" / f"--{slug.lstrip('-')}--"


def load_records(path: Path) -> list:
    """解压 zstd（可能多帧）并解析 JSONL。"""
    raw = path.read_bytes()
    dec = zstd.ZstdDecompressor()
    reader = dec.stream_reader(io.BytesIO(raw))
    buf = b""
    while True:
        chunk = reader.read(1 << 20)
        if not chunk:
            break
        buf += chunk
    out = []
    for line in buf.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def walk_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from walk_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_strings(v)


def walk_dicts(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk_dicts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_dicts(v)


def iter_sessions(root: Path, only: list[str]):
    if not root.is_dir():
        sys.exit(f"会话目录不存在：{root}")
    for name in sorted(os.listdir(root)):
        if only and not any(name.startswith(s) for s in only):
            continue
        d = root / name
        if not d.is_dir():
            continue
        for fn in os.listdir(d):
            if fn.endswith(".zstd"):
                yield name, d / fn


def session_created(recs: list) -> int:
    for r in recs[:3]:
        if isinstance(r, dict) and r.get("createdAt"):
            try:
                return int(r["createdAt"])
            except Exception:
                pass
    return 0


# ---------------------------------------------------------- read 快照解析

LINE_RE = re.compile(r"^\s*(\d+)[:\t] ?(.*)$")


def parse_read_block(text: str) -> dict[int, str]:
    """把 `<path>...</path><content>\\n  12: foo\\n</content>` 解析成 {行号: 内容}。"""
    m = re.search(r"<content>\n(.*?)\n?</content>", text, re.S)
    if not m:
        return {}
    rows: dict[int, str] = {}
    for line in m.group(1).split("\n"):
        mm = LINE_RE.match(line)
        if mm:
            rows[int(mm.group(1))] = mm.group(2)
    return rows


# ------------------------------------------------------------------- 模式

def cmd_list(args) -> None:
    root = Path(args.root).expanduser() if args.root else session_root_for_cwd(Path.cwd())
    snaps = []
    for sid, path in iter_sessions(root, args.session):
        recs = load_records(path)
        created = session_created(recs)
        for ri, rec in enumerate(recs):
            for s in walk_strings(rec):
                if not s.startswith("<path>") or args.name not in s:
                    continue
                rows = parse_read_block(s)
                if len(rows) < args.min_rows:
                    continue
                snaps.append((len(rows), max(rows), created, sid, ri, min(rows)))
    snaps.sort(key=lambda x: -x[0])
    if not snaps:
        print("没有找到匹配的 read 快照。")
        return
    print(f"共 {len(snaps)} 个快照（按行数降序）：\n")
    print(f"{'rows':>6} {'maxline':>8} {'contig':>7}  {'session':<26} {'rec':>6}  created")
    for n, mx, created, sid, ri, mn in snaps:
        contig = "yes" if (mn == 1 and n == mx) else "no"
        print(f"{n:>6} {mx:>8} {contig:>7}  {sid[:26]:<26} {ri:>6}  {created}")
    print("\n提示：contig=yes 且 rows 最大的那个，是单一连续快照，最适合做重建底本。")


def cmd_snapshot(args) -> None:
    root = Path(args.root).expanduser() if args.root else session_root_for_cwd(Path.cwd())
    best = None
    for sid, path in iter_sessions(root, args.session):
        recs = load_records(path)
        for ri, rec in enumerate(recs):
            for s in walk_strings(rec):
                if not s.startswith("<path>") or args.name not in s:
                    continue
                rows = parse_read_block(s)
                if len(rows) < args.min_rows or min(rows) != 1 or len(rows) != max(rows):
                    continue  # 只要连续快照
                if best is None or len(rows) > len(best[0]):
                    best = (rows, sid, ri)
    if best is None:
        sys.exit("没有找到连续快照。试试 `list` 看有哪些候选。")
    rows, sid, ri = best
    text = "\n".join(rows[i] for i in range(1, max(rows) + 1))
    out = Path(args.out)
    out.write_text(text, encoding="utf-8")
    print(f"来源 {sid[:26]} rec{ri}，{len(rows)} 行")
    print(f"-> {out}  ({len(text)} 字符)")


def cmd_payloads(args) -> None:
    root = Path(args.root).expanduser() if args.root else session_root_for_cwd(Path.cwd())
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    seen: set[int] = set()
    items = []
    for sid, path in iter_sessions(root, args.session):
        recs = load_records(path)
        created = session_created(recs)
        for ri, rec in enumerate(recs):
            for d in walk_dicts(rec):
                nm = d.get("name") or d.get("toolName")
                if nm not in ("edit", "write"):
                    continue
                a = d.get("arguments") or d.get("args") or d.get("input") or {}
                if isinstance(a, str):
                    try:
                        a = json.loads(a)
                    except Exception:
                        continue
                if not isinstance(a, dict):
                    continue
                if args.name not in str(a.get("file_path") or ""):
                    continue
                body = a.get("new_string") or a.get("content") or ""
                if len(body) < args.min_chars:
                    continue
                h = hash(body)
                if h in seen:
                    continue
                seen.add(h)
                items.append((created, ri, nm, body))

    items.sort(key=lambda x: (x[0], x[1]))
    index = []
    for i, (created, ri, nm, body) in enumerate(items):
        fn = outdir / f"{i:03d}_{nm}_{len(body)}.md"
        fn.write_text(body, encoding="utf-8")
        first = body.strip().split("\n")[0][:78]
        index.append((i, len(body), nm, first))

    print(f"导出 {len(items)} 个载荷 -> {outdir}\n")
    for i, n, nm, first in index:
        print(f"{i:03d}  {n:>7}  {nm:<5}  {first}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="从 DSH 会话日志抢救文本文件的历史内容（只提取，不写回）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--name", required=True,
                    help="目标文件名（子串匹配）")
    ap.add_argument("--root", default=None,
                    help="会话根目录，默认按 cwd 推导")
    ap.add_argument("--session", action="append", default=[],
                    help="只扫描指定会话（可重复）")
    ap.add_argument("--min-rows", type=int, default=5,
                    help="list/snapshot 的最小行数（默认 5）")
    ap.add_argument("--min-chars", type=int, default=200,
                    help="payloads 的最小载荷长度（默认 200）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="列出所有 read 快照")
    p2 = sub.add_parser("snapshot", help="导出最大的连续快照")
    p2.add_argument("--out", required=True)
    p3 = sub.add_parser("payloads", help="导出 write/edit 载荷")
    p3.add_argument("--outdir", required=True)
    args = ap.parse_args()

    {"list": cmd_list, "snapshot": cmd_snapshot, "payloads": cmd_payloads}[args.cmd](args)


if __name__ == "__main__":
    main()
