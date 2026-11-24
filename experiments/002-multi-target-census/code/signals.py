"""实验 002 Q2：六族信号抽取（T/R/F/M 文本侧 + C/H 源码侧）。

红线（本文件的硬约束，写死在代码里）：
  * 输入只允许 problem_statement + 修复前快照源码 + evidence_units / imports / attributes。
  * 严禁读取 patch / test_patch / FAIL_TO_PASS / PASS_TO_PASS —— 连解析都不做：
    test.jsonl 用 object_pairs_hook 白名单过滤，禁用键根本不进入内存。
  * DB 只读：file:...?mode=ro&immutable=1；查询只走 snapshot_id / file_version_id 索引，
    不对 payload_json 做全库 json_extract 扫描。
  * 不执行仓库代码、不装依赖、不联网；不触碰 experiments/001-* 与 runs/early-probes/001/。

用法：
  python signals.py --stage text     # features_text.jsonl（T/R/F/M，全量 2294）
  python signals.py --stage source   # features_source.jsonl（C/H，Lite 300）
  python signals.py --stage bench --limit 3   # 只测单题耗时
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import Counter

WS = "E:/Code_Personal/Subject/evident"
DB = f"{WS}/data/原始数据/repository_runtime_benchmark.sqlite3"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
OUTDIR = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"

# ---------------------------------------------------------------------------
# 白名单：允许从 SWE-bench jsonl 里读的键。其余键（含 patch / test_patch /
# FAIL_TO_PASS / PASS_TO_PASS）在解析阶段就被丢弃，不进内存、不打印、不计数。
# ---------------------------------------------------------------------------
ALLOWED_KEYS = frozenset(
    {"instance_id", "repo", "base_commit", "version", "problem_statement", "hints_text"}
)
FORBIDDEN_KEYS = frozenset({"patch", "test_patch", "FAIL_TO_PASS", "PASS_TO_PASS"})


def _filter_pairs(pairs):
    return {k: v for k, v in pairs if k in ALLOWED_KEYS}


def load_test_rows():
    """instance_id -> 仅含白名单键的行。禁用键不进入内存。"""
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line, object_pairs_hook=_filter_pairs)
            iid = d.get("instance_id")
            if iid:
                # 红线自检：解析后内存里不得出现任何禁用键
                assert not (set(d) & FORBIDDEN_KEYS), f"forbidden key leaked for {iid}"
                rows[iid] = d
            del d
    return rows


# ---------------------------------------------------------------------------
# 分词器：与 experiments/001-cross-granularity-complementarity/code/complementarity.py
# 的 tokenize_text 逐字一致（原样复制，不 import 那个模块、不改那个文件）。
# ---------------------------------------------------------------------------
WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")

STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "be",
    "with", "this", "that", "as", "at", "by", "from", "but", "not", "are", "was",
    "were", "when", "which", "would", "should", "could", "can", "will", "if", "then",
    "than", "there", "these", "those", "we", "you", "i", "my", "our", "its", "have",
    "has", "had", "do", "does", "did", "so", "such", "also", "only", "some", "any",
    "all", "no", "self", "none", "true", "false", "return", "def", "class", "import",
    "print", "elif", "else", "while", "try", "except", "finally", "lambda", "yield",
    "pass", "raise", "assert", "global", "nonlocal", "del",
}


def tokenize_text(text: str) -> list[str]:
    out = []
    for m in WORD.finditer(text):
        for part in m.group(0).split("_"):
            if not part:
                continue
            for sub in CAMEL.findall(part):
                sub = sub.lower()
                if len(sub) >= 2 and sub not in STOP:
                    out.append(sub)
    return out


# ---------------------------------------------------------------------------
# T / R / F / M 族的正则（原文见 q2_features_NOTES.md，一行一条）
# ---------------------------------------------------------------------------
RE_FENCE = re.compile(r"^```", re.M)                       # T-3 / F-4
RE_BULLET = re.compile(r"^\s{0,3}[-*+][ \t]+\S", re.M)     # R-2
RE_NUMBERED = re.compile(r"^\s{0,3}\d+[.)][ \t]+\S", re.M)  # R-3
RE_STEP_HEAD = re.compile(
    r"(?:steps?\s+to\s+reproduce|to\s+reproduce|how\s+to\s+reproduce|reproduc\w+"
    r"|复现|步骤|重现)", re.I)                              # R-4 段头
RE_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+\S")            # R-4 段边界（md 标题）
RE_STEP_ITEM = re.compile(r"^\s{0,3}(?:\d+[.)]|[-*+])[ \t]+\S")  # R-4 段内编号/列表条目
RE_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)          # 预处理：屏蔽 HTML 注释（模板样板）
RE_MODAL = re.compile(r"\b(?:must|should|expected|expects?)\b|必须|应该", re.I)  # R-1
RE_SENT_SPLIT = re.compile(r"[.!?\u3002\uff01\uff1f]+|\n+")  # R-1 句子切分
RE_TRACEBACK = re.compile(r"\bTraceback\b")                 # F-1
RE_ERROR_COLON = re.compile(
    r"\b(?:[A-Za-z_][\w.]*(?:Error|Exception)|Error|Exception)\s*:")  # F-2
RE_EXCEPTION = re.compile(r"\bException\b")                # F-3
RE_PY_PATH = re.compile(
    r"(?<![\w./%\\-])(?:[A-Za-z]:[\\/])?(?:[\w.-]+[\\/])+[\w.-]+\.py\b"
    r"|(?<![\w./%\\-])[\w.-]+\.py\b"
)   # M-1
RE_DOTTED = re.compile(r"\b[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+\b")  # M-2
NON_CODE_SUFFIX = {"py", "txt", "md", "json", "cfg", "ini", "rst", "yaml", "yml",
                   "toml", "html", "xml", "csv", "sh", "bat", "c", "h", "so", "dll"}

PARA_SPLIT = re.compile(r"\n[ \t]*\n")


def strip_html_comments(text: str) -> str:
    """把 HTML 注释替换为等行数的空行 —— 模板样板（astropy/django 的 issue 模板）不参与计数。"""
    def repl(m):
        return "\n" * m.group(0).count("\n")
    return RE_HTML_COMMENT.sub(repl, text)


def extract_py_paths(text: str) -> list[str]:
    """M-1：抽出 issue 提到的 .py 路径；归一化分隔符并去掉盘符前缀（快照路径是仓库相对路径）。"""
    out = []
    for m in RE_PY_PATH.finditer(text):
        p = m.group(0).replace("\\", "/").strip("./")
        p = re.sub(r"^[A-Za-z]:/", "", p)
        if p:
            out.append(p)
    return out


def text_features(iid: str, repo: str, ps: str) -> dict:
    """T/R/F/M 四族，纯文本，不碰快照。"""
    ps = ps.replace("\r\n", "\n").replace("\r", "\n")
    ps_work = strip_html_comments(ps)      # 计数口径：去掉模板注释，行结构不变

    # ---- T 文本长度（用原始正文，不剥注释）----
    t_n_chars = len(ps)
    t_n_nonempty_lines = sum(1 for ln in ps.splitlines() if ln.strip())
    fences = RE_FENCE.findall(ps_work)
    t_n_code_blocks = len(fences) // 2
    t_n_paragraphs = len([p for p in PARA_SPLIT.split(ps_work) if p.strip()])

    # ---- R 要求计数 ----
    sents = [s for s in RE_SENT_SPLIT.split(ps_work) if s.strip()]
    r_n_req_sentences = sum(1 for s in sents if RE_MODAL.search(s))
    r_n_modal_hits = len(RE_MODAL.findall(ps_work))
    r_n_bullets = len(RE_BULLET.findall(ps_work))
    r_n_numbered = len(RE_NUMBERED.findall(ps_work))
    # R-4：步骤/复现 段头之后、到下一个 md 标题之前的编号/列表条目
    r_n_step_items = 0
    r_step_sections = 0
    lines = ps_work.splitlines()
    i = 0
    while i < len(lines):
        if RE_STEP_HEAD.search(lines[i]):
            r_step_sections += 1
            j = i + 1
            while j < len(lines):
                ln = lines[j]
                if RE_HEADING.match(ln) and ln.strip():
                    break
                if RE_STEP_ITEM.match(ln):
                    r_n_step_items += 1
                j += 1
            i = j if j > i else i + 1
        else:
            i += 1

    # ---- F 现象计数 ----
    f_n_traceback = len(RE_TRACEBACK.findall(ps_work))
    f_n_error_colon = len(RE_ERROR_COLON.findall(ps_work))
    f_n_exception = len(RE_EXCEPTION.findall(ps_work))
    f_n_code_fences = len(fences)

    # ---- M 模块线索 ----
    py_paths = extract_py_paths(ps_work)
    m_n_py_paths = len(set(py_paths))
    m_n_py_path_mentions = len(py_paths)
    dotted = []
    for m in RE_DOTTED.finditer(ps_work):
        s = m.group(0)
        if s.rsplit(".", 1)[-1].lower() in NON_CODE_SUFFIX:
            continue
        dotted.append(s)
    m_n_dotted_uniq = len(set(dotted))
    m_n_dotted_total = len(dotted)

    return {
        "iid": iid,
        "repo": repo,
        # T
        "t_n_chars": t_n_chars,
        "t_n_nonempty_lines": t_n_nonempty_lines,
        "t_n_code_blocks": t_n_code_blocks,
        "t_n_paragraphs": t_n_paragraphs,
        # R
        "r_n_req_sentences": r_n_req_sentences,
        "r_n_modal_hits": r_n_modal_hits,
        "r_n_bullets": r_n_bullets,
        "r_n_numbered": r_n_numbered,
        "r_n_step_items": r_n_step_items,
        "r_step_sections": r_step_sections,
        # F
        "f_n_traceback": f_n_traceback,
        "f_n_error_colon": f_n_error_colon,
        "f_n_exception": f_n_exception,
        "f_n_code_fences": f_n_code_fences,
        # M
        "m_n_py_paths": m_n_py_paths,
        "m_n_py_path_mentions": m_n_py_path_mentions,
        "m_n_dotted_uniq": m_n_dotted_uniq,
        "m_n_dotted_total": m_n_dotted_total,
        "t_ok": bool(ps.strip()),
    }


# ---------------------------------------------------------------------------
# 快照访问
# ---------------------------------------------------------------------------
def load_snapshot_index(cur) -> dict:
    """(repo, base_commit) -> snapshot_id，全表扫一次存内存。"""
    return {(repo, base): sid for sid, repo, base in
            cur.execute("SELECT snapshot_id, repo, base_commit FROM snapshots")}


def source_features(cur, sid: str, qm: set, mentioned_paths=()) -> dict:
    """C/H 两族：按 snapshot_id 一次性 JOIN 出 py 文件与 function/method 单元。

    mentioned_paths：M 族的「与快照路径比对」分支（README §4 M 族取得方式）
    ——只在已取到的 path 列表上做集合判定，不额外查库。
    """
    t0 = time.time()
    files = cur.execute(
        "SELECT m.path, f.payload_json FROM snapshot_file_memberships m "
        "JOIN file_versions f ON f.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py'",
        (sid,),
    ).fetchall()
    t_fetch = time.time() - t0

    t0 = time.time()
    units = cur.execute(
        "SELECT m.path, e.payload_json FROM snapshot_file_memberships m "
        "JOIN evidence_units e ON e.file_version_id=m.file_version_id "
        "WHERE m.snapshot_id=? AND m.path LIKE '%.py' "
        "AND e.unit_type IN ('function','method')",
        (sid,),
    ).fetchall()
    t_units_fetch = time.time() - t0

    units_by_path = {}
    for path, pj in units:
        units_by_path.setdefault(path, []).append(pj)
    del units

    # 文件内容：一次性取出后逐文件分词、算贡献、释放（O(单文件) 内存）
    content_by_path = {}
    for path, pj in files:
        try:
            content_by_path[path] = json.loads(pj).get("content") or ""
        except Exception:
            content_by_path[path] = ""
    del files

    t0 = time.time()
    n_fn_total = 0            # 可测（有 start/end 且有源码）的 function/method 单元数
    n_fn_no_span = 0          # 无 start/end 行或所属文件无源码，无法判断交集
    c_hit_units = 0           # 与 issue 词项有 >=1 交集的单元数
    hits_per_path = Counter()  # 命中单元按文件计数（C-2 用）
    df = Counter()            # 词项在 function/method 单元文档上的 df
    for path, u_list in units_by_path.items():
        content = content_by_path.get(path)
        if content is None:
            n_fn_no_span += len(u_list)
            continue
        lines_tok = [tokenize_text(ln) for ln in content.splitlines()]
        if not any(lines_tok):
            n_fn_no_span += len(u_list)
            continue
        for pj in u_list:
            u = json.loads(pj)
            s, e = u.get("start_line"), u.get("end_line")
            if not s or not e:
                n_fn_no_span += 1
                continue
            n_fn_total += 1
            toks = set(tokenize_text(u.get("qualified_name") or u.get("symbol") or ""))
            for ln in range(s, min(e, len(lines_tok)) + 1):
                toks.update(lines_tok[ln - 1])
            hit = toks & qm
            if hit:
                c_hit_units += 1
                hits_per_path[path] += 1
                for t in hit:
                    df[t] += 1
        content_by_path[path] = None      # 释放
    t_scan = time.time() - t0

    # M 族补充分支：issue 里提到的 .py 路径能否在快照路径集合里对上（README §4「正则 + 与快照路径比对」）
    all_paths = set(content_by_path)
    base_names = {p.rsplit("/", 1)[-1] for p in all_paths}
    m_path_exact = sum(1 for p in mentioned_paths if p in all_paths)
    m_path_suffix = sum(
        1 for p in mentioned_paths
        if p not in all_paths and any(ap.endswith("/" + p) for ap in all_paths)
    )
    m_path_basename = sum(1 for p in mentioned_paths if p.rsplit("/", 1)[-1] in base_names)

    # C-2：命中单元的最大单文件占比
    c_hit_max_file_share = (max(hits_per_path.values()) / c_hit_units) if c_hit_units else None

    # H-1：issue 词项的 IDF 加权熵（IDF 用 BM25 idf，与 001 同式）
    n = n_fn_total
    idfs = {}
    for t in qm:
        d = df.get(t, 0)
        if d > 0:
            idfs[t] = math.log(1 + (n - d + 0.5) / (d + 0.5))
    tot_w = sum(idfs.values())
    if tot_w > 0:
        h_idf_entropy = -sum((w / tot_w) * math.log(w / tot_w) for w in idfs.values())
        k = len(idfs)
        h_idf_entropy_norm = (h_idf_entropy / math.log(k)) if k > 1 else 0.0
    else:
        h_idf_entropy, h_idf_entropy_norm = 0.0, 0.0

    # H-2：能命中 >=1 词函数的比例
    h_fn_hit_ratio = (c_hit_units / n) if n else None

    return {
        "snapshot_id": sid,
        "n_issue_terms": len(qm),
        "n_fn_units_total": n_fn_total,
        "n_fn_units_no_span": n_fn_no_span,
        "n_py_files": len(content_by_path),
        # C 候选竞争度
        "c_hit_units": c_hit_units,
        "c_hit_max_file_share": c_hit_max_file_share,
        "c_hit_file_spread": len(hits_per_path),
        # M 族（续，需快照路径集合）
        "m_n_py_paths_in_snapshot": m_path_suffix + m_path_exact,
        "m_n_py_paths_exact": m_path_exact,
        "m_n_py_paths_suffix": m_path_suffix,
        "m_n_py_paths_basename": m_path_basename,
        # H 查询聚焦度
        "h_idf_entropy": round(h_idf_entropy, 6),
        "h_idf_entropy_norm": round(h_idf_entropy_norm, 6),
        "h_n_terms_df_pos": len(idfs),
        "h_fn_hit_ratio": h_fn_hit_ratio,
        "timing": {"fetch_files_s": round(t_fetch, 2),
                   "fetch_units_s": round(t_units_fetch, 2),
                   "scan_s": round(t_scan, 2)},
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["text", "source", "bench"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--outdir", default=OUTDIR)
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    rows = load_test_rows()
    lite = json.load(open(LITE, encoding="utf-8"))["tasks"]
    lite = [t for t in lite if t["instance_id"] in rows]

    if args.stage == "text":
        out = os.path.join(args.outdir, "features_text.jsonl")
        t_start = time.time()
        n = 0
        with open(out, "w", encoding="utf-8") as fo:
            for iid, d in rows.items():
                try:
                    rec = text_features(iid, d.get("repo") or "", d.get("problem_statement") or "")
                except Exception as e:
                    rec = {"iid": iid, "repo": d.get("repo") or "",
                           "error": f"{type(e).__name__}: {e}"}
                fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
        print(f"text stage done n={n} in {time.time()-t_start:.1f}s -> {out}", flush=True)
        return

    con = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True)
    cur = con.cursor()
    snap = load_snapshot_index(cur)

    tasks = lite if args.stage == "source" else lite[: max(1, args.limit)]
    if args.limit:
        tasks = tasks[: args.limit]

    out = os.path.join(args.outdir, "features_source.jsonl") if args.stage == "source" \
        else os.path.join(args.outdir, "bench_source.jsonl")
    t_start = time.time()
    with open(out, "w", encoding="utf-8") as fo:
        for i, t in enumerate(tasks):
            iid = t["instance_id"]
            d = rows[iid] if iid in rows else {}
            t0 = time.time()
            rec = {"iid": iid, "repo": t["repo"]}
            sid = snap.get((t["repo"], t["base_commit"]))
            if not sid:
                rec.update({"error": "no_snapshot"})
            else:
                ps = d.get("problem_statement") or ""
                qm = set(tokenize_text(ps))
                mentioned = sorted(set(extract_py_paths(ps)))
                if not qm:
                    rec.update({"snapshot_id": sid, "error": "empty_query_terms"})
                else:
                    try:
                        rec.update(source_features(cur, sid, qm, mentioned))
                    except Exception as e:
                        rec.update({"snapshot_id": sid,
                                    "error": f"{type(e).__name__}: {e}"})
            rec["wall_s"] = round(time.time() - t0, 2)
            fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fo.flush()
            if i % 10 == 0 or i == len(tasks) - 1:
                el = time.time() - t_start
                eta = el / (i + 1) * (len(tasks) - i - 1)
                print(f"[{i+1}/{len(tasks)}] {iid:34s} {rec['wall_s']:6.2f}s "
                      f"el={el/60:.1f}m eta={eta/60:.1f}m {rec.get('error','')}",
                      flush=True)
    con.close()
    print(f"\nDONE {args.stage} {(time.time()-t_start)/60:.1f} min -> {out}", flush=True)


if __name__ == "__main__":
    main()
