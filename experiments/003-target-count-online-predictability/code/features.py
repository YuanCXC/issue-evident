"""实验 003：自足特征抽取（T/R/F/M 文本侧 + C/H 源码侧 + G 仓库）。

红线（写死在代码里）：
  * 输入只允许 problem_statement / hints_text + 修复前快照源码 + evidence_units。
  * 严禁读取 patch / test_patch / FAIL_TO_PASS / PASS_TO_PASS —— 连解析都不做：
    test.jsonl 用 object_pairs_hook 白名单过滤，禁用键根本不进入内存。
  * **严禁读取 n_gold_files / n_hunks / targets**：这些是标签侧信息。
    加载 labels 只用于「事后加标签」，不参与特征计算；代码里有断言。
  * DB 只读：mode=ro&immutable=1；不执行仓库代码、不装依赖、不联网。
  * 不写 experiments/001-*、runs/early-probes/001/、experiments/002-*、runs/early-probes/002/。

用法：
  python features.py --stage text --outdir <dir>
  python features.py --stage source --outdir <dir> [--limit N]
  python features.py --stage crosscheck --outdir <dir>   # 与 002 产物逐字段比对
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
TEST = f"{WS}/data/原始数据/SWE-bench/jsonl/test.jsonl"
LITE = f"{WS}/data/处理数据/公开基准/swebenchlitevalidated.json"
R002 = f"{WS}/runs/early-probes/002/20261108T0117-mtcensus"

ALLOWED_KEYS = frozenset(
    {"instance_id", "repo", "base_commit", "version", "problem_statement", "hints_text"}
)
FORBIDDEN_KEYS = frozenset(
    {"patch", "test_patch", "FAIL_TO_PASS", "PASS_TO_PASS",
     "n_gold_files", "n_hunks", "targets", "gold_files"}
)


def _filter_pairs(pairs):
    return {k: v for k, v in pairs if k in ALLOWED_KEYS}


def load_test_rows():
    rows = {}
    with open(TEST, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line, object_pairs_hook=_filter_pairs)
            iid = d.get("instance_id")
            if iid:
                assert not (set(d) & FORBIDDEN_KEYS), f"forbidden key leaked for {iid}"
                rows[iid] = d
            del d
    return rows


# ---------------------------------------------------------------------------
# 分词器：与 001 / 002 逐字一致（原样复制，不 import 它们的模块）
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
# 正则：与 002 signals.py 逐条一致
# ---------------------------------------------------------------------------
RE_FENCE = re.compile(r"^```", re.M)
RE_BULLET = re.compile(r"^\s{0,3}[-*+][ \t]+\S", re.M)
RE_NUMBERED = re.compile(r"^\s{0,3}\d+[.)][ \t]+\S", re.M)
RE_STEP_HEAD = re.compile(
    r"(?:steps?\s+to\s+reproduce|to\s+reproduce|how\s+to\s+reproduce|reproduc\w+"
    r"|复现|步骤|重现)", re.I)
RE_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+\S")
RE_STEP_ITEM = re.compile(r"^\s{0,3}(?:\d+[.)]|[-*+])[ \t]+\S")
RE_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
RE_MODAL = re.compile(r"\b(?:must|should|expected|expects?)\b|必须|应该", re.I)
RE_SENT_SPLIT = re.compile(r"[.!?\u3002\uff01\uff1f]+|\n+")
RE_TRACEBACK = re.compile(r"\bTraceback\b")
RE_ERROR_COLON = re.compile(
    r"\b(?:[A-Za-z_][\w.]*(?:Error|Exception)|Error|Exception)\s*:")
RE_EXCEPTION = re.compile(r"\bException\b")
RE_PY_PATH = re.compile(
    r"(?<![\w./%\\-])(?:[A-Za-z]:[\\/])?(?:[\w.-]+[\\/])+[\w.-]+\.py\b"
    r"|(?<![\w./%\\-])[\w.-]+\.py\b")
RE_DOTTED = re.compile(r"\b[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+\b")
NON_CODE_SUFFIX = {"py", "txt", "md", "json", "cfg", "ini", "rst", "yaml", "yml",
                   "toml", "html", "xml", "csv", "sh", "bat", "c", "h", "so", "dll"}
PARA_SPLIT = re.compile(r"\n[ \t]*\n")


def strip_html_comments(text: str) -> str:
    return RE_HTML_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def extract_py_paths(text: str) -> list[str]:
    out = []
    for m in RE_PY_PATH.finditer(text):
        p = m.group(0).replace("\\", "/").strip("./")
        p = re.sub(r"^[A-Za-z]:/", "", p)
        if p:
            out.append(p)
    return out


def text_features(iid: str, repo: str, ps: str) -> dict:
    ps = ps.replace("\r\n", "\n").replace("\r", "\n")
    ps_work = strip_html_comments(ps)

    t_n_chars = len(ps)
    t_n_nonempty_lines = sum(1 for ln in ps.splitlines() if ln.strip())
    fences = RE_FENCE.findall(ps_work)
    t_n_code_blocks = len(fences) // 2
    t_n_paragraphs = len([p for p in PARA_SPLIT.split(ps_work) if p.strip()])

    sents = [s for s in RE_SENT_SPLIT.split(ps_work) if s.strip()]
    r_n_req_sentences = sum(1 for s in sents if RE_MODAL.search(s))
    r_n_modal_hits = len(RE_MODAL.findall(ps_work))
    r_n_bullets = len(RE_BULLET.findall(ps_work))
    r_n_numbered = len(RE_NUMBERED.findall(ps_work))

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

    f_n_traceback = len(RE_TRACEBACK.findall(ps_work))
    f_n_error_colon = len(RE_ERROR_COLON.findall(ps_work))
    f_n_exception = len(RE_EXCEPTION.findall(ps_work))
    f_n_code_fences = len(fences)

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
        "iid": iid, "repo": repo,
        "t_n_chars": t_n_chars,
        "t_n_nonempty_lines": t_n_nonempty_lines,
        "t_n_code_blocks": t_n_code_blocks,
        "t_n_paragraphs": t_n_paragraphs,
        "r_n_req_sentences": r_n_req_sentences,
        "r_n_modal_hits": r_n_modal_hits,
        "r_n_bullets": r_n_bullets,
        "r_n_numbered": r_n_numbered,
        "r_n_step_items": r_n_step_items,
        "r_step_sections": r_step_sections,
        "f_n_traceback": f_n_traceback,
        "f_n_error_colon": f_n_error_colon,
        "f_n_exception": f_n_exception,
        "f_n_code_fences": f_n_code_fences,
        "m_n_py_paths": m_n_py_paths,
        "m_n_py_path_mentions": m_n_py_path_mentions,
        "m_n_dotted_uniq": m_n_dotted_uniq,
        "m_n_dotted_total": m_n_dotted_total,
        "t_ok": bool(ps.strip()),
        "_mentioned_paths": sorted(set(py_paths)),
    }


# ---------------------------------------------------------------------------
# 源码侧
# ---------------------------------------------------------------------------
def load_snapshot_index(cur) -> dict:
    return {(repo, base): sid for sid, repo, base in
            cur.execute("SELECT snapshot_id, repo, base_commit FROM snapshots")}


def source_features(cur, sid: str, qm: set, mentioned_paths=()) -> dict:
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

    content_by_path = {}
    for path, pj in files:
        try:
            content_by_path[path] = json.loads(pj).get("content") or ""
        except Exception:
            content_by_path[path] = ""
    del files

    t0 = time.time()
    n_fn_total = 0
    n_fn_no_span = 0
    c_hit_units = 0
    hits_per_path = Counter()
    df = Counter()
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
        content_by_path[path] = None
    t_scan = time.time() - t0

    all_paths = set(content_by_path)
    base_names = {p.rsplit("/", 1)[-1] for p in all_paths}
    m_path_exact = sum(1 for p in mentioned_paths if p in all_paths)
    m_path_suffix = sum(
        1 for p in mentioned_paths
        if p not in all_paths and any(ap.endswith("/" + p) for ap in all_paths))
    m_path_basename = sum(1 for p in mentioned_paths if p.rsplit("/", 1)[-1] in base_names)

    c_hit_max_file_share = (max(hits_per_path.values()) / c_hit_units) if c_hit_units else None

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

    h_fn_hit_ratio = (c_hit_units / n) if n else None

    return {
        "snapshot_id": sid,
        "n_issue_terms": len(qm),
        "n_fn_units_total": n_fn_total,
        "n_fn_units_no_span": n_fn_no_span,
        "n_py_files": len(content_by_path),
        "c_hit_units": c_hit_units,
        "c_hit_max_file_share": c_hit_max_file_share,
        "c_hit_file_spread": len(hits_per_path),
        "m_n_py_paths_in_snapshot": m_path_suffix + m_path_exact,
        "m_n_py_paths_exact": m_path_exact,
        "m_n_py_paths_suffix": m_path_suffix,
        "m_n_py_paths_basename": m_path_basename,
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
    ap.add_argument("--stage", required=True,
                    choices=["text", "source", "crosscheck"])
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    rows = load_test_rows()
    print(f"loaded {len(rows)} test rows", flush=True)

    if args.stage == "text":
        out = os.path.join(args.outdir, "features_text.jsonl")
        t0 = time.time()
        with open(out, "w", encoding="utf-8") as fo:
            for i, (iid, d) in enumerate(rows.items()):
                f = text_features(iid, d["repo"], d.get("problem_statement") or "")
                fo.write(json.dumps(f, ensure_ascii=False) + "\n")
                if i % 500 == 0:
                    print(f"  [{i}/{len(rows)}] {iid}", flush=True)
        print(f"text done {(time.time()-t0):.1f}s -> {out}", flush=True)
        return

    if args.stage == "source":
        con = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True)
        cur = con.cursor()
        snap = load_snapshot_index(cur)
        print(f"snapshot index: {len(snap)}", flush=True)

        # 复用本地已算好的文本特征（M 族的 mentioned_paths 需要 issue 正文）
        t0 = time.time()
        tpath = os.path.join(args.outdir, "features_text.jsonl")
        text = {}
        if os.path.exists(tpath):
            for line in open(tpath, encoding="utf-8"):
                d = json.loads(line)
                text[d["iid"]] = d
        print(f"reused text features: {len(text)}", flush=True)

        out = os.path.join(args.outdir, "features_source.jsonl")
        items = list(rows.items())
        if args.limit:
            items = items[: args.limit]
        with open(out, "w", encoding="utf-8") as fo:
            for i, (iid, d) in enumerate(items):
                t1 = time.time()
                sid = snap.get((d["repo"], d["base_commit"]))
                if not sid:
                    fo.write(json.dumps(
                        {"iid": iid, "error": "no_snapshot"}, ensure_ascii=False) + "\n")
                    fo.flush()
                    continue
                tf = text.get(iid)
                if tf is not None:
                    qm = set(tokenize_text(d.get("problem_statement") or ""))
                    mp = tf.get("_mentioned_paths") or []
                else:
                    qm = set(tokenize_text(d.get("problem_statement") or ""))
                    mp = []
                try:
                    sf = source_features(cur, sid, qm, mp)
                except Exception as e:
                    fo.write(json.dumps(
                        {"iid": iid, "error": f"{type(e).__name__}: {e}"},
                        ensure_ascii=False) + "\n")
                    fo.flush()
                    continue
                sf["iid"] = iid
                sf["repo"] = d["repo"]
                sf["wall_s"] = round(time.time() - t1, 2)
                fo.write(json.dumps(sf, ensure_ascii=False) + "\n")
                fo.flush()
                if i % 25 == 0 or i == len(items) - 1:
                    el = time.time() - t0
                    eta = el / (i + 1) * (len(items) - i - 1)
                    print(f"  [{i+1}/{len(items)}] {iid:34s} {sf['wall_s']:5.2f}s "
                          f"el={el/60:5.1f}m eta={eta/60:5.1f}m", flush=True)
        con.close()
        print(f"source done {(time.time()-t0)/60:.1f} min -> {out}", flush=True)
        return

    if args.stage == "crosscheck":
        mine_t = {}
        for line in open(os.path.join(args.outdir, "features_text.jsonl"), encoding="utf-8"):
            d = json.loads(line)
            mine_t[d["iid"]] = d
        ref_t = {}
        for line in open(os.path.join(R002, "features_text.jsonl"), encoding="utf-8"):
            d = json.loads(line)
            ref_t[d["iid"]] = d
        text_keys = ["t_n_chars", "t_n_nonempty_lines", "t_n_code_blocks", "t_n_paragraphs",
                     "r_n_req_sentences", "r_n_modal_hits", "r_n_bullets", "r_n_numbered",
                     "r_n_step_items", "r_step_sections", "f_n_traceback", "f_n_error_colon",
                     "f_n_exception", "f_n_code_fences", "m_n_py_paths",
                     "m_n_py_path_mentions", "m_n_dotted_uniq", "m_n_dotted_total"]
        diffs_t = {}
        for k in text_keys:
            n = 0
            for iid, a in mine_t.items():
                if iid in ref_t and a.get(k) != ref_t[iid].get(k):
                    n += 1
            diffs_t[k] = n

        mine_s = {}
        sp = os.path.join(args.outdir, "features_source.jsonl")
        if os.path.exists(sp):
            for line in open(sp, encoding="utf-8"):
                d = json.loads(line)
                if "error" not in d:
                    mine_s[d["iid"]] = d
        ref_s = {}
        for line in open(os.path.join(R002, "features_source.jsonl"), encoding="utf-8"):
            d = json.loads(line)
            ref_s[d["iid"]] = d
        source_keys = ["n_issue_terms", "n_fn_units_total", "n_fn_units_no_span", "n_py_files",
                       "c_hit_units", "c_hit_max_file_share", "c_hit_file_spread",
                       "m_n_py_paths_in_snapshot", "m_n_py_paths_exact", "m_n_py_paths_suffix",
                       "m_n_py_paths_basename", "h_idf_entropy", "h_idf_entropy_norm",
                       "h_n_terms_df_pos", "h_fn_hit_ratio"]
        diffs_s = {}
        for k in source_keys:
            n = 0
            ex = []
            for iid, a in mine_s.items():
                if iid in ref_s and a.get(k) != ref_s[iid].get(k):
                    n += 1
                    if len(ex) < 2:
                        ex.append({"iid": iid, "mine": a.get(k), "ref": ref_s[iid].get(k)})
            diffs_s[k] = {"n_diff": n, "examples": ex}

        res = {
            "n_mine_text": len(mine_t), "n_ref_text": len(ref_t),
            "n_mine_source": len(mine_s), "n_ref_source": len(ref_s),
            "text_field_diffs": diffs_t,
            "source_field_diffs": diffs_s,
            "text_all_match": all(v == 0 for v in diffs_t.values()),
            "source_all_match": all(v["n_diff"] == 0 for v in diffs_s.values()),
        }
        out = os.path.join(args.outdir, "feature_crosscheck.json")
        json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(json.dumps({k: v for k, v in res.items()
                          if k in ("text_all_match", "source_all_match",
                                   "n_mine_text", "n_mine_source")}, ensure_ascii=False))
        if not res["text_all_match"]:
            print("TEXT DIFFS:", {k: v for k, v in diffs_t.items() if v})
        if not res["source_all_match"]:
            print("SOURCE DIFFS:", {k: v for k, v in diffs_s.items() if v["n_diff"]})
        print(f"-> {out}")
        return


if __name__ == "__main__":
    main()
