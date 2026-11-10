"""G0 检验：反转桩（全 responsible vs 全 not_responsible）看读序是否变化。

这是 Lead 提出的最基础检验：若判断全部反过来而读序不变，
说明动作与判断无关，后续所有 H2/H3/H4 读数作废。

对每个臂、每题，用两种极端桩跑，比较 read_keys。
"""
import sys
from pathlib import Path
ROOT = Path(r"E:\Code_Personal\Subject\evident")
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")
import pool as P0, p1_access as P1, evaluate as E
import m8_constraint_adaptive as M8


def extreme_stub(mode):
    """mode="all_resp" -> 全 responsible；"all_no" -> 全 not_responsible。

    evidence 一律取函数体首行，保证能过闸门（否则降级为 unknown，
    就分不清「判断没影响读序」与「判断被闸门全拦了」。）
    """
    import re
    def caller(prompt, max_tokens=400):
        if "start_symbol" in prompt and "## 已读函数体" not in prompt:
            syms = re.findall(r"\[(S\d+)\] (\S+)", prompt)
            start = syms[0][0] if syms else "S1"
            cons = [{"cid": "C%d" % (i + 1), "trigger": "t", "actual": "a",
                     "expected": "e", "anchors": ["main"],
                     "source_span": "s"} for i in range(3)]
            return ({"constraints": cons, "start_symbol": start,
                     "relation": "contain", "edit_hypothesis": "h"}, {})
        fmap = {k: (p, s) for k, p, s in re.findall(
            r"\[(F\d+)\] path=(\S+) symbol=(\S+)", prompt)}
        cmap = dict(re.findall(r"\[(C\d+)\] cid=(\S+)", prompt))
        body = dict(re.findall(
            r"\[(F\d+)\][^\n]*\n```python\n(.*?)\n```", prompt, re.S))
        verdict = "responsible" if mode == "all_resp" else "not_responsible"
        js = []
        for fk in sorted(fmap, key=lambda x: int(x[1:])):
            lines = [x.strip() for x in (body.get(fk) or "").splitlines()
                     if x.strip() and not x.strip().startswith("#")]
            ev = lines[0] if lines else ""
            for ck in sorted(cmap):
                js.append({"f": fk, "c": ck, "verdict": verdict,
                           "evidence": ev})
        return ({"judgments": js}, {})
    return caller


def run_arm(arm, iid, terms, text, mode):
    w = P1.P1World(iid)
    try:
        w.build(terms)
        m = M8.get_arm(arm)()
        m.caller = extreme_stub(mode)
        m.run_world(w, terms, text, budget=10)
        rep = m.last_arm_report or {}
        return [(k[0], k[1]) for k in (rep.get("read_keys") or [])]
    finally:
        w.close()


gold = E.load_gold(P0.lite_ids())
iids = sorted(gold)[:5]
for arm in ("A2", "A3", "A4"):
    print("=" * 74)
    print("臂 %s" % arm)
    print("=" * 74)
    same = 0
    for iid in iids:
        try:
            terms, text = P0.issue_terms(iid)
        except Exception:
            continue
        try:
            ra = run_arm(arm, iid, terms, text, "all_resp")
            rn = run_arm(arm, iid, terms, text, "all_no")
        except Exception as e:
            print("  %-30s ERR %s" % (iid[:30], e))
            continue
        s = (ra == rn)
        same += s
        mark = "SAME" if s else "DIFF"
        print("  %-30s %s" % (iid[:30], mark))
        if not s:
            print("     all_resp: %s" % [q for _p, q in ra][:6])
            print("     all_no  : %s" % [q for _p, q in rn][:6])
    print("  -> 读序相同 %d/%d" % (same, len(iids)))
    print()