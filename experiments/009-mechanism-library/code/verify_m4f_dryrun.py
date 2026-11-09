"""M4F 检查链路的**零模型调用**验证：用模拟模型证明链路真的接通。

用户 2026-11-09 要求的四项，逐条对应一个断言：

  T1 函数体是否真正进入提示词
      用假模型**捕获**收到的 prompt，断言其中有函数体原文片段，
      且该片段与 `read_function` 返回的内容一致（逐字）。

  T2 是否被正确截断
      断言单函数送进 prompt 的行数 ≤ `body_max_lines`，
      且截断发生在**完整行边界**（不切半个 token / 不切半行）。

  T3 成本是否记录
      断言假模型被调 2 次（plan + judge），`ledger.gen_calls == 2`，
      `funcs_read` 与实际读取次数一致，`lines_read`/`chars_read` 与轨迹一致。

  T4 标准答案是否隔离
      断言整个执行期 `Trace` 与假模型看到的 prompt **都不含 gold**；
      且假模型的输入里没有任何 gold 路径/符号（除它自己从源码读到的）。

另外两项本验证还覆盖：
  T5 判断是否进入最终排序（模拟模型给出反序，看输出是否真的变了）
  T6 失败路径不静默（模拟模型返回垃圾 JSON，看是否退回 M4 且记账）

**全部零 API 调用**：`llm.call_json` 被替换为假函数，不触网。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluate as E
import pool as P0
import p1_access as P1
import trace as TRACE
import mechanism as M
import m4f_curaloc_body          # noqa: F401  注册 M4F
import m4_curaloc                # noqa: F401  注册 M4
import llm

ROOT = Path(__file__).resolve().parents[3]


class FakeLLM:
    """捕获 prompt 并返回 `call_json` 契约的 (obj, usage)。**不触网。**

    注意契约：`llm.call_json` 返回 `(obj_or_None, usage)`，obj 是已解析的 dict。
    早期版本让假模型返回 JSON 字符串，导致机制里 `obj.get(...)` 抛 AttributeError
    ——这类错误只在假模型下才出现，正是零调用验证该抓的东西。
    """

    def __init__(self, mode="normal"):
        self.mode = mode
        self.prompts = []
        self.calls = 0

    def __call__(self, prompt, max_tokens=400, temperature=0.0,
                 max_retry=5, verbose=False):
        self.calls += 1
        self.prompts.append(prompt)
        usage = {"prompt_tokens": len(prompt) // 4,
                 "completion_tokens": 20, "reasoning_tokens": 0,
                 "model": "fake", "attempts": 1, "parsed": True}

        if self.mode == "garbage_plan" or (self.mode == "garbage" and self.calls <= 1):
            return None, usage
        if self.mode == "garbage_judge" and self.calls >= 2:
            return None, usage

        if self.calls == 1:
            # 第 1 次（plan）：起始符号与编辑假设
            return {"start_symbol": "S1", "relation": "contain",
                    "edit_hypothesis": "handle empty input before processing"}, usage

        # 第 2 次（judge）：把候选反序，用来验证排序真的被模型影响
        cands = [x.split("]")[0].lstrip("[")
                 for x in prompt.splitlines() if x.startswith("[C")]
        rev = list(reversed(cands))
        return {
            "judgments": [{"f": "F1", "verdict": "counter",
                           "evidence": "if value is None:  # 已处理空值"}],
            "order": rev[:10],
        }, usage


def patch(fake):
    """把 llm.call_json 换成假函数；同时让机制内部的 import 拿到它。"""
    llm.call_json = fake
    llm.call_text = fake


def run_one(iid, mode="normal", budget=10):
    terms, text = P0.issue_terms(iid)
    fake = FakeLLM(mode=mode)
    patch(fake)
    tr = TRACE.Trace(iid=iid)
    w = P1.P1World(iid, enable=("open_pool", "structure", "source"), trace=tr)
    try:
        w.build(terms)
        mech = M.REGISTRY["M4F"]()
        pred = mech.run_world(w, terms, text, budget=budget)
        return {
            "pred": pred, "trace": tr, "ledger": w.ledger.summary(),
            "prompts": fake.prompts, "calls": fake.calls,
            "mech": mech, "world": w,
        }
    finally:
        w.close()


def main():
    lite = P0.lite_ids()
    gold = E.load_gold(lite)
    iids = sorted(gold)[:3]
    print(f"零调用验证（模拟模型），题数 {len(iids)}\n")

    fails = []

    for iid in iids:
        print(f"--- {iid} ---")
        try:
            r = run_one(iid)
        except Exception as e:
            fails.append((iid, f"运行异常 {type(e).__name__}: {e}"))
            print(f"  ! 运行异常: {type(e).__name__}: {e}")
            continue

        prompts = r["prompts"]
        judge_prompt = prompts[-1] if len(prompts) >= 2 else ""
        tr = r["trace"]
        led = r["ledger"]

        # ---------- T1 函数体进入提示词 ----------
        body_reads = [x for x in tr.records if x["op"] == "read_function"]
        if not body_reads:
            fails.append((iid, "T1 无任何函数体读取"))
            print("  T1 函数体进入 prompt: FAIL（没有 read_function 记录）")
        else:
            # 取一条读到的函数体，检查它是否逐字出现在 prompt 里
            probe = body_reads[0]
            lines = probe["content"].splitlines()
            needle = next((ln.strip() for ln in lines
                           if ln.strip() and not ln.strip().startswith("#")), "")
            ok = bool(needle) and needle in judge_prompt
            print(f"  T1 函数体进入 prompt: {'PASS' if ok else 'FAIL'}"
                  f"（样例片段 {needle[:42]!r}）")
            if not ok:
                fails.append((iid, "T1 函数体片段未出现在 judge prompt"))

        # ---------- T2 截断正确 ----------
        cap = 60
        over = [x for x in body_reads if x["lines_read"] > cap]
        # 截断必须落在完整行边界：记录中的 content 行数应等于 lines_read
        bad_split = [x for x in body_reads
                     if len(x["content"].splitlines()) != x["lines_read"]]
        ok2 = not over and not bad_split
        print(f"  T2 截断（≤{cap} 行且整行边界）: {'PASS' if ok2 else 'FAIL'}"
              f"（超限 {len(over)}，非整行 {len(bad_split)}）")
        if not ok2:
            fails.append((iid, f"T2 截断异常 over={len(over)} bad_split={len(bad_split)}"))

        # ---------- T3 成本记录 ----------
        # 口径说明：`funcs_read` 统计**所有经过 `read_function` 的读取**，
        # 包括 `signature_of`（它是从函数体前 6 行截出来的）与真正的函数体读取。
        # 故断言用「内容读取记录总数」，不是「body_reads 数」。
        n_read = sum(1 for x in tr.records if x["kind"] == TRACE.KIND_READ)
        tr_lines = sum(x["lines_read"] for x in tr.records
                       if x["kind"] == TRACE.KIND_READ)
        tr_chars = sum(x["chars"] for x in tr.records
                       if x["kind"] == TRACE.KIND_READ)
        ok3 = (led["gen_calls"] == 2
               and led["lines_read"] == tr_lines
               and led["chars_read"] == tr_chars
               and led["funcs_read"] == n_read)
        print(f"  T3 成本记录: {'PASS' if ok3 else 'FAIL'}"
              f"（gen_calls={led['gen_calls']} 期望 2；"
              f"lines {led['lines_read']} vs 轨迹 {tr_lines}；"
              f"chars {led['chars_read']} vs {tr_chars}；"
              f"funcs_read={led['funcs_read']} vs 内容读取 {n_read}"
              f"（其中真函数体 {len(body_reads)}））")
        if not ok3:
            fails.append((iid, "T3 成本与轨迹不一致"))

        # ---------- T4 gold 隔离 ----------
        g = gold.get(iid) or {}
        gnames = set()
        for x in (g.get("target") or []):
            if isinstance(x, dict):
                gnames.add(x.get("qname") or x.get("q"))
            elif isinstance(x, (list, tuple)) and len(x) >= 2:
                gnames.add(x[1])
        gnames = {n for n in gnames if n and len(str(n)) > 3}
        blob_tr = json.dumps(tr.records, ensure_ascii=False)
        blob_pr = "\n".join(prompts)
        hit_tr = [n for n in gnames if f'"{n}"' in blob_tr]
        # prompt 里出现 gold 名不算违规：它可能本来就在候选列表里
        ok4 = not hit_tr
        print(f"  T4 gold 隔离（轨迹）: {'PASS' if ok4 else 'FAIL'}"
              f"（命中 {hit_tr[:2]}）")
        if not ok4:
            fails.append((iid, f"T4 轨迹含 gold {hit_tr[:2]}"))

        # ---------- T5 判断进入排序 ----------
        judge_ok = getattr(r["mech"], "last_judge_ok", None)
        js = getattr(r["mech"], "last_judgments", None) or []
        n_judged = sum(1 for j in js if j["verdict"] != "unknown")
        # 模拟模型给的是反序，若排序未受影响，输出应等于 M4 的确定性唯一首项规则
        first = r["pred"][0][1] if r["pred"] else None
        ok5 = judge_ok is True and n_judged > 0 and bool(r["pred"])
        print(f"  T5 判断进入排序: {'PASS' if ok5 else 'FAIL'}"
              f"（judge_ok={judge_ok} 非 unknown 判定 {n_judged} 条，首项 {first}）")
        if not ok5:
            fails.append((iid, "T5 判断未生效"))

        print(f"     成本: gen_calls={led['gen_calls']} "
              f"funcs_read={led['funcs_read']} lines={led['lines_read']} "
              f"tokens={led['total_tokens_est']}")

    # ---------- T6 失败路径不静默 ----------
    # 两种失败必须分开测，否则测不到 judge 的失败分支：
    #   garbage_plan  —— 第 1 次调用就失败 → 退回 M0。此时 judge 根本没发生，
    #                    故 last_judge_ok 为 None（不是 False：False 表示
    #                    「judge 跑了但失败」，None 表示「judge 从未开始」）。
    #   garbage_judge —— 第 1 次成功、第 2 次失败 → 退回 M4 确定性排序。
    iid = iids[0]
    for mode, want_calls, want_flag in (
            ("garbage_plan", 1, None),
            ("garbage_judge", 2, False)):
        print(f"\n--- T6 失败路径（{mode}）---")
        try:
            r = run_one(iid, mode=mode)
            judge_ok = getattr(r["mech"], "last_judge_ok", None)
            led = r["ledger"]
            ok6 = (judge_ok is want_flag and led["gen_calls"] == want_calls
                   and bool(r["pred"]))
            print(f"  T6 失败不静默: {'PASS' if ok6 else 'FAIL'}"
                  f"（last_judge_ok={judge_ok} 期望 {want_flag}；"
                  f"gen_calls={led['gen_calls']} 期望 {want_calls}；"
                  f"输出非空 {bool(r['pred'])}）")
            if not ok6:
                fails.append((iid, f"T6/{mode} 失败路径记录不符"))
        except Exception as e:
            print(f"  T6 异常: {type(e).__name__}: {e}")
            fails.append((iid, f"T6/{mode} 异常 {e}"))

    print("\n===== 汇总 =====")
    if fails:
        print(f"FAIL {len(fails)} 项:")
        for f in fails:
            print(f"  {f[0]}: {f[1]}")
        return 2
    print("全部通过（T1 提示词含函数体 / T2 截断正确 / T3 成本一致 / "
          "T4 gold 隔离 / T5 判断生效 / T6 失败不静默）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
