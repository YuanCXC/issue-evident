"""018 预检：类字段类型来源是否落在 CuraLoc 实际检查的位置上。

这一版回答什么
--------------
017 的结论是「推断边 99.985% 不在 S2 起点上」。所以本轮**不实现**字段类型推断，
只测一个位置问题：

    CuraLoc 真正会去看的那些函数里，`self.field.method()` 形态的未知接收者调用有多少？
    其中多少能由类内字段赋值唯一确定类型？

四个数字（A / B / C / D）与三个对照（G / N / R）的定义见 README §3。
判据在 README §5，运行前冻结。

三条纪律
--------
1. **零模型调用、零 embedding。** 起点集 S 与取证序列 E 都从 012 已落盘的
   stage-2 回复确定性还原，不重跑、不重采样、不读 gold。
2. **不猜类型。** 字段赋值含参数注入、工厂调用、别名、`setattr`、无法定型的表达式时
   一律记 `gap`，不产出类型（用户明确要求不得凭唯一赋值认定运行时唯一类型）。
3. **新增必须超过随机基线。** D 与 R 同时报，R 是「随机抽取同样多目标」的期望命中。

内存纪律（AGENTS §7）：逐题 `del repo` + `gc.collect()`，`memguard.watch(1800)`，
逐题追加 `rows.jsonl`，中断可用同一 `--run-id` 断点续跑。
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict, deque
from contextlib import closing
import gc
import json
import sqlite3
import sys
import time
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code"),
                str(ROOT / "experiments/009-mechanism-library/code"),
                str(ROOT / "experiments/017-curaloc-flow-graph")]

import memguard
from curaloc import InvalidOutput, Repository, evidence_order, json_object
from flowgraph import SourceCache, _dotted, _method_of, iter_calls
from src.config.paths import PATHS
from src.evaluation.gold import load_gold

FUNC_KINDS = ("function", "method")
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
SOURCE = "20261116T003720-siliconflow-lite300"
RSS_LIMIT = 1800
ACCEPTED = ("bare", "none_ok")
SAMPLE_PER_TASK = 3


# ---------------------------------------------------------------- 基础设施

def rows(path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def walk_scoped(body):
    """遍历但不进入嵌套函数/类/lambda —— 与 `curaloc.call_names` 同一作用域规则。"""
    pending, out = list(body), []
    while pending:
        child = pending[0]
        pending = pending[1:]
        if isinstance(child, NESTED):
            continue
        out.append(child)
        pending.extend(ast.iter_child_nodes(child))
    return out


def method_receiver(node):
    """方法体里代表实例的形参名（通常是 `self`，但允许改名）。"""
    args = node.args.posonlyargs + node.args.args
    return args[0].arg if args else "self"


def unparse(node):
    try:
        return ast.unparse(node)
    except Exception:
        return ""


# ---------------------------------------------------------------- 单题只读视图

class Analysis:
    """一道题的只读视图。全部缓存逐题丢弃，不跨题复用。"""

    def __init__(self, repo):
        self.repo = repo
        self.fnodes = {}
        self.segments = SourceCache(repo.source)
        self.by_path = {}
        self.by_name = defaultdict(set)
        self._fields = {}
        self._methods = {}
        self._ancestors = {}

        for path, text in repo.source.items():
            try:
                tree = ast.parse(text, filename=path)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self.fnodes[(path, node.lineno)] = node
        for sid, sym in repo.symbols.items():
            if sym.kind == "class":
                tail = sym.name.rsplit(".", 1)[-1]
                self.by_path[(sym.path, tail)] = sid
                self.by_name[tail].add(sid)

    def resolve_class(self, path, text):
        """类型名 → (唯一类 sid, 类型文本)。本文件优先，否则要求全仓唯一。不猜。"""
        if not text:
            return None, text
        head = text.split("[", 1)[0].split(".")[-1].strip()
        if not head.isidentifier():
            return None, text
        local = self.by_path.get((path, head))
        if local is not None:
            return local, head
        matches = self.by_name.get(head, set())
        return (next(iter(matches)) if len(matches) == 1 else None), head

    def ancestors(self, cls_sid):
        if cls_sid not in self._ancestors:
            seen, pending = {cls_sid}, deque(sorted(self.repo.bases[cls_sid]))
            while pending:
                base = pending.popleft()
                if base in seen:
                    continue
                seen.add(base)
                pending.extend(sorted(self.repo.bases[base]))
            self._ancestors[cls_sid] = seen
        return self._ancestors[cls_sid]

    def method_of(self, cls_sid, head):
        key = (cls_sid, head)
        if key not in self._methods:
            self._methods[key] = _method_of(self.repo, cls_sid, head)
        return self._methods[key]

    # -- 字段证据 ----------------------------------------------------------

    def value_entry(self, value, path):
        """一个赋值右侧的类型证据。无法定型一律 `other`，不猜。

        第二个元素的细分标签只用于诊断分类，**不参与任何判据**：
        `status_of` 只区分 kind ∈ {type, none, other}，不看标签。
        """
        if isinstance(value, ast.Constant) and value.value is None:
            return ("none",)
        if isinstance(value, ast.Call):
            callee = _dotted(value.func)
            if callee and "." not in callee:
                sid, text = self.resolve_class(path, callee)
                if sid is not None:
                    return ("type", sid, text)
            return ("other", "call_factory")
        if isinstance(value, (ast.Name, ast.Attribute)):
            return ("other", "alias_or_param")
        if isinstance(value, (ast.Dict, ast.List, ast.Tuple, ast.Set, ast.JoinedStr)):
            return ("other", "literal")
        if isinstance(value, ast.Subscript):
            return ("other", "subscript")
        if isinstance(value, (ast.BinOp, ast.BoolOp, ast.Compare, ast.IfExp)):
            return ("other", "operator")
        return ("other", type(value).__name__)

    def field_entries(self, cls_sid):
        """{字段名: [证据]}。只收**该类自己**的类体与方法体；基类由 field_status 沿链查。"""
        if cls_sid in self._fields:
            return self._fields[cls_sid]
        entries = defaultdict(list)
        sym = self.repo.symbols[cls_sid]
        node = self.fnodes.get((sym.path, sym.start))
        if node is not None:
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    receiver = method_receiver(child)
                    for sub in walk_scoped(child.body):
                        if isinstance(sub, ast.Assign):
                            for target in sub.targets:
                                if (isinstance(target, ast.Attribute)
                                        and isinstance(target.value, ast.Name)
                                        and target.value.id == receiver):
                                    entries[target.attr].append(
                                        self.value_entry(sub.value, sym.path))
                        elif isinstance(sub, ast.AnnAssign):
                            target = sub.target
                            if (isinstance(target, ast.Attribute)
                                    and isinstance(target.value, ast.Name)
                                    and target.value.id == receiver):
                                sid, text = self.resolve_class(sym.path,
                                                               unparse(sub.annotation))
                                entries[target.attr].append(
                                    ("type", sid, text) if sid is not None
                                    else ("other", "annotation"))
                                if sub.value is not None:
                                    entries[target.attr].append(
                                        self.value_entry(sub.value, sym.path))
                elif isinstance(child, ast.Assign):
                    for target in child.targets:
                        if isinstance(target, ast.Name):
                            entries[target.id].append(self.value_entry(child.value, sym.path))
                elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                    sid, text = self.resolve_class(sym.path, unparse(child.annotation))
                    entries[child.target.id].append(
                        ("type", sid, text) if sid is not None else ("other", "annotation"))
                    if child.value is not None:
                        entries[child.target.id].append(
                            self.value_entry(child.value, sym.path))
        self._fields[cls_sid] = entries
        return entries

    @staticmethod
    def status_of(entries):
        """证据清单 → (等级, 类型 sid, 类型文本)。

        bare     只有一个可解析类型，且没有任何其他赋值
        none_ok  只有一个可解析类型，其余赋值全部是字面 None
        gap      只有一个可解析类型，但还有无法定型的赋值
        conflict 两个以上可解析类型
        untyped  没有可解析类型
        """
        types = {rest[0] for kind, *rest in entries if kind == "type" and rest[0] is not None}
        names = {rest[1] for kind, *rest in entries if kind == "type" and rest[0] is not None}
        has_none = any(kind == "none" for kind, *_ in entries)
        has_other = any(kind == "other" for kind, *_ in entries)
        if len(types) >= 2:
            return "conflict", None, ""
        if not types:
            return "untyped", None, ""
        sid = next(iter(types))
        text = next(iter(names)) if len(names) == 1 else ""
        if has_other:
            return "gap", sid, text
        if has_none:
            return "none_ok", sid, text
        return "bare", sid, text

    def field_status(self, cls_sid, field):
        """沿类链 BFS，第一个定义了该字段的类为准（子类遮蔽基类）。"""
        seen, pending = set(), deque([cls_sid])
        while pending:
            current = pending.popleft()
            if current in seen:
                continue
            seen.add(current)
            entries = self.field_entries(current)
            if field in entries:
                status, sid, text = self.status_of(entries[field])
                return status, sid, text
            pending.extend(sorted(self.repo.bases[current]))
        return "untyped", None, ""


# ---------------------------------------------------------------- 位置还原

def function_keys(repo, sids):
    return {(repo.symbols[sid].path, repo.symbols[sid].name)
            for sid in sids if repo.symbols[sid].kind in FUNC_KINDS}


def old_reach(repo, starts):
    """原图一跳可达的**最宽**定义：四种 action 的全部候选取并集。

    把旧图放宽是为了让「新增」更难成立——若仍成立则为真增量。
    """
    reach = set(starts)
    for sid in starts:
        sym = repo.symbols[sid]
        reach |= set(repo.calls[sid]) | set(repo.called_by[sid])
        reach |= set(repo.overrides[sid]) | set(repo.overridden_by[sid])
        if sym.kind == "method":
            reach |= set(repo.methods.get(sym.owner, []))
        elif sym.kind == "class":
            for cls in (sid, *repo.derived[sid]):
                reach |= set(repo.methods.get(cls, []))
    return reach


def classify_call(call, receiver):
    """调用点 → (类别, 字段名)。类别只看形态，不看能否解析。"""
    name = _dotted(call.func)
    if name is None:
        return "no_name", None
    if not isinstance(call.func, ast.Attribute):
        return "undotted", None
    recv = _dotted(call.func.value) or ""
    tail = recv[len(receiver) + 1:] if receiver and recv.startswith(receiver + ".") else ""
    if tail and "." not in tail and tail.isidentifier():
        return "self_field", tail
    return "other_receiver", None


# ---------------------------------------------------------------- 主分析

def analyse(connection, iid, snapshot, issue, targets, row, plan_text):
    started = time.monotonic()
    repo = Repository(connection, snapshot, issue["repo"], issue["base_commit"])
    try:
        view = Analysis(repo)
        admitted = repo.admit(list(row.get("scoped_files") or []))

        # A0：复刻的准入集必须与落盘一致，否则位置口径不可信
        recorded = {(path, name) for path, name in (row.get("admitted_functions") or [])}
        reproduced = function_keys(repo, admitted)
        a0_ok = bool(admitted) and recorded == reproduced

        route = json_object(plan_text)
        allowed = set(admitted)
        starts = list(dict.fromkeys(
            entry["sid"] for entry in (route.get("starts") or [])
            if isinstance(entry, dict) and type(entry.get("sid")) is int
            and entry["sid"] in allowed))
        if not starts:
            raise InvalidOutput("No valid starting symbols in stage 2")
        ordered, _, _ = evidence_order(repo, route, admitted)
        in_starts, in_evidence = set(starts), set(ordered)
        reach = old_reach(repo, starts)

        buckets_all, buckets_starts, buckets_evidence = Counter(), Counter(), Counter()
        accepted = []           # E 内全部被接受的 self_field 调用点（不截断）
        global_recoverable = 0  # G：全仓
        fails = Counter()
        fail_detail = []

        for sid, sym in repo.symbols.items():
            if sym.kind not in FUNC_KINDS:
                continue
            node = view.fnodes.get((sym.path, sym.start))
            if node is None:
                continue
            receiver = method_receiver(node) if sym.kind == "method" else None
            watched = sid in in_evidence
            at_start = sid in in_starts

            for call in iter_calls(node.body):
                name = _dotted(call.func)
                if name is not None and repo.resolve(sym, name) is not None:
                    continue
                kind, field = classify_call(call, receiver)
                buckets_all[kind] += 1
                if watched:
                    buckets_evidence[kind] += 1
                    if at_start:
                        buckets_starts[kind] += 1
                if kind != "self_field" or sym.kind != "method":
                    continue

                status, type_sid, type_text = view.field_status(sym.owner, field)
                if status not in ACCEPTED:
                    if watched:
                        buckets_evidence[f"self_field_{status}"] += 1
                    continue
                target = view.method_of(type_sid, call.func.attr)
                if target is None or target == sid:
                    if watched:
                        buckets_evidence["self_field_target_unresolved"] += 1
                    continue
                if target in repo.calls.get(sid, set()):
                    if watched:
                        buckets_evidence["self_field_duplicate"] += 1
                    continue

                global_recoverable += 1
                if not watched:
                    continue

                text = view.segments.segment(sym.path, call)
                accepted.append({
                    "iid": iid, "caller": sym.name, "path": sym.path, "line": call.lineno,
                    "call": text[:160], "field": field, "status": status,
                    "type": type_text, "method": call.func.attr,
                    "target_sid": target, "target": repo.symbols[target].name,
                    "in_starts": at_start, "receiver": receiver,
                })

                # A1：源码跨度必须同时含字段名与方法名
                if field not in text or call.func.attr not in text:
                    fails["a1"] += 1
                # A2：目标必须真在类型类链上，且尾名相等
                owner = repo.symbols[target].owner
                if owner is None or type_sid not in view.ancestors(owner):
                    fails["a2"] += 1
                elif repo.symbols[target].name.rsplit(".", 1)[-1] != call.func.attr:
                    fails["a2"] += 1
                # A3：不得与既有调用边重复
                if target in repo.calls.get(sid, set()):
                    fails["a3"] += 1
                # A4：方法名加后缀后匹配器必须失败（证明不是恒真）
                if view.method_of(type_sid, call.func.attr + "_nope") is not None:
                    if len(fail_detail) < 5:
                        fail_detail.append(("a4", sid, call.func.attr))
                    fails["a4"] += 1
                # A5：类型名加后缀后类型解析必须失败
                if view.resolve_class(sym.path, type_text + "_nope")[0] is not None:
                    if len(fail_detail) < 5:
                        fail_detail.append(("a5", type_text))
                    fails["a5"] += 1

        # ---- 冻结后的离线评估：此刻才读 gold ----
        pool = {sid for sid, sym in repo.symbols.items()
                if sym.kind in FUNC_KINDS and sid in allowed} - reach
        gold = {(repo.symbols[sid].path, repo.symbols[sid].name)
                for sid in pool
                if (repo.symbols[sid].path, repo.symbols[sid].name) in targets}

        novel_all = {item["target_sid"] for item in accepted} - reach
        novel_admitted = {sid for sid in novel_all if sid in allowed}
        hits = {sid for sid in novel_admitted
                if (repo.symbols[sid].path, repo.symbols[sid].name) in targets}

        samples = sorted(accepted, key=lambda item: sha256(
            f"{item['path']}:{item['line']}:{item['method']}".encode()).hexdigest())

        return {
            "iid": iid, "a0_ok": a0_ok,
            "a_detail": "" if a0_ok else f"recorded={len(recorded)} reproduced={len(reproduced)}",
            "starts": len(starts), "evidence": len(ordered), "admitted": len(admitted),
            "buckets_all": dict(buckets_all),
            "buckets_starts": dict(buckets_starts),
            "buckets_evidence": dict(buckets_evidence),
            "C_accepted": len(accepted),
            "A_starts_accepted": sum(1 for item in accepted if item["in_starts"]),
            "G_global_recoverable": global_recoverable,
            "N_novel_all": len(novel_all),
            "N_novel_admitted": len(novel_admitted),
            "D_novel_gold": len(hits),
            "pool": len(pool), "pool_gold": len(gold),
            "a1_failures": fails["a1"], "a2_failures": fails["a2"],
            "a3_failures": fails["a3"], "a45_failures": fails["a4"] + fails["a5"],
            "fail_detail": fail_detail,
            "samples": samples[:SAMPLE_PER_TASK],
            "wall_s": round(time.monotonic() - started, 3),
            "rss_mb": round(memguard.rss_mb(), 1),
        }
    finally:
        del repo
        gc.collect()


# ---------------------------------------------------------------- 驱动

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in (".", ".."):
        parser.error("Expected a run directory name")

    source = ROOT / "baselines/curaloc/runs" / SOURCE
    baseline = {row["iid"]: row for row in rows(source / "rows.jsonl")
                if row.get("outcome") == "ok"}
    plans = {event["iid"]: event["text"] for event in rows(source / "requests.jsonl")
             if event.get("stage") == "plan" and event.get("status") == "ok"}
    iids = [iid for iid in baseline if iid in plans][:args.limit]
    if not iids:
        raise SystemExit("No task with both an ok outcome and a saved plan reply")

    out = ROOT / "runs/s0-preprocess/018-curaloc-field-reach" / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"experiment": "018-curaloc-field-reach", "source": SOURCE,
                "model_calls": 0, "embedding_calls": 0, "iids": iids,
                "accepted_statuses": list(ACCEPTED), "rss_limit_mb": RSS_LIMIT}
    if not (out / "manifest.json").exists():
        save(out / "manifest.json", manifest)
    elif json.loads((out / "manifest.json").read_text(encoding="utf-8")) != manifest:
        raise ValueError("Resume parameters must match the manifest")

    memguard.watch(limit_mb=RSS_LIMIT)
    selected = set(iids)
    snapshots = {row["iid"]: row["snapshot_id"] for row in rows(PATHS.derived_snapshot_map)
                 if row["iid"] in selected}
    issues = {row["instance_id"]: row for row in rows(PATHS.issues_jsonl)
              if row["instance_id"] in selected}
    gold = load_gold(iids)
    done = {row["iid"]: row for row in rows(out / "rows.jsonl")}

    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for index, iid in enumerate(iids, 1):
            if iid in done:
                continue
            target = gold.get(iid)
            result = analyse(connection, iid, snapshots[iid], issues[iid],
                             set(target.targets) if target else set(),
                             baseline[iid], plans[iid])
            samples = result.pop("samples")
            append(out / "rows.jsonl", result)
            for sample in samples:
                append(out / "samples.jsonl", sample)
            done[iid] = result
            print(f"[{index}/{len(iids)}] {iid} a0={result['a0_ok']} E={result['evidence']} "
                  f"selfS={result['buckets_starts'].get('self_field', 0)} "
                  f"selfE={result['buckets_evidence'].get('self_field', 0)} "
                  f"C={result['C_accepted']} novel={result['N_novel_admitted']} "
                  f"D={result['D_novel_gold']} {result['wall_s']:.0f}s", flush=True)
            memguard.check(RSS_LIMIT, iid)

    records = [done[iid] for iid in iids if iid in done]
    if len(records) != len(iids):
        print(f"Awaiting {len(iids) - len(records)} tasks", flush=True)
        return 1

    all_b, start_b, ev_b = Counter(), Counter(), Counter()
    for record in records:
        all_b.update(record["buckets_all"])
        start_b.update(record["buckets_starts"])
        ev_b.update(record["buckets_evidence"])

    def dotted_of(counter):
        return counter.get("self_field", 0) + counter.get("other_receiver", 0)

    summary = {
        "tasks": len(records),
        "a0_failed": sum(1 for r in records if not r["a0_ok"]),
        "assertion_failures": sum(r["a1_failures"] + r["a2_failures"] + r["a3_failures"]
                                  + r["a45_failures"] for r in records),
        "assertion_detail": [r["fail_detail"] for r in records if r["fail_detail"]][:5],
        "A_self_field": start_b.get("self_field", 0),
        "A_dotted": dotted_of(start_b),
        "A_buckets": dict(start_b),
        "B_self_field": ev_b.get("self_field", 0),
        "B_dotted": dotted_of(ev_b),
        "B_buckets": dict(ev_b),
        "C_accepted": sum(r["C_accepted"] for r in records),
        "A_starts_accepted": sum(r["A_starts_accepted"] for r in records),
        "G_global_recoverable": sum(r["G_global_recoverable"] for r in records),
        "N_novel_all": sum(r["N_novel_all"] for r in records),
        "N_novel_admitted": sum(r["N_novel_admitted"] for r in records),
        "D_novel_gold": sum(r["D_novel_gold"] for r in records),
        "R_random_expected": round(sum(
            r["N_novel_admitted"] * r["pool_gold"] / r["pool"]
            for r in records if r["pool"]), 3),
        "all_callsites": sum(all_b.values()),
        "buckets_all": dict(all_b),
        "wall_s_per_task": round(sum(r["wall_s"] for r in records) / len(records), 2),
        "peak_rss_mb": max(r["rss_mb"] for r in records),
        "rows": records,
    }
    summary["C_over_B"] = round(summary["C_accepted"] / max(1, summary["B_self_field"]), 4)
    summary["C_over_G"] = round(summary["C_accepted"] / max(1, summary["G_global_recoverable"]), 4)
    save(out / "summary.json", summary)
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in ("rows", "assertion_detail")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
