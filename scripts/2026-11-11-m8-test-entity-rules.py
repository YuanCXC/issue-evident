"""测试实体的识别规则：先测规则本身，再谈过滤。

为什么单独测规则：
  用户明确指出「不能简单地认为文件名包含 test 就应该删除」。
  常见的反例就在本项目数据里——`django/test/testcases.py` 是 Django
  发布的**生产模块**（测试基础设施），它有 test_ 前缀的名字但不是测试用例；
  而 `django/db/backends/sqlite3/creation.py::DatabaseCreation.test_db_signature`
  是生产方法，只是名字以 test_ 开头。

  故规则必须分层，并逐层报告「会误删多少 gold」。
"""
import json
import re
import sys

PATHS = [
    ("seg_tests", lambda p: "/tests/" in "/" + p.lower() or p.lower().startswith("tests/")),
    ("basename_test_", lambda p: p.split("/")[-1].lower().startswith("test_")),
    ("basename__test", lambda p: p.split("/")[-1].lower().endswith("_test.py")),
    ("basename_testpy", lambda p: p.split("/")[-1].lower() == "test.py"),
    ("conftest", lambda p: "conftest" in p.lower()),
]


def seg_tests(p):
    p = p.lower()
    return p.startswith("tests/") or "/tests/" in p


def base(p):
    return p.split("/")[-1].lower()


RULES = {
    "path_only": lambda p, q: (seg_tests(p) or base(p).startswith("test_")
                               or base(p).endswith("_test.py")
                               or base(p) == "test.py" or "conftest" in p.lower()),
    "qname_only": lambda p, q: _qname_test(q),
    "path_or_qname": lambda p, q: ((seg_tests(p) or base(p).startswith("test_")
                                    or base(p).endswith("_test.py")
                                    or base(p) == "test.py" or "conftest" in p.lower())
                                   or _qname_test(q)),
}


def _qname_test(q):
    q = q or ""
    parts = q.split(".")
    if parts[-1].startswith("test_"):
        return True
    heads = parts[:-1]
    return any(h.startswith("Test") or h.endswith("Tests") or h.endswith("TestCase")
               for h in heads)


def main():
    sys.path.insert(0, "experiments/009-mechanism-library/code")
    import evaluate as E
    import pool as P0

    c = json.load(open("runs/early-probes/009-mechanism-library/bodies-cache.json", encoding="utf-8"))
    gold = E.load_gold(P0.lite_ids())

    allg = []
    for iid, g in gold.items():
        for (p, q) in (g.get("targets") or []):
            allg.append((iid, p, q))
    print("gold 函数 %d（294 题）" % len(allg))
    print()

    print("%-16s %10s %10s %10s" % ("规则", "判为测试", "误删 gold", "假阳率"))
    for name, fn in RULES.items():
        n = sum(1 for (_, p, q) in allg if fn(p, q))
        print("%-16s %10d %10d %9.2f%%" % (name, n, n, 100.0 * n / len(allg)))
    print()

    print("被任何规则命中的 gold（须逐条人读）：")
    for (iid, p, q) in allg:
        hit = [k for k, fn in RULES.items() if fn(p, q)]
        if hit:
            print("  %-30s %s :: %s   <- %s" % (iid, p, q, ",".join(hit)))
    print()

    # 短名单与已读集合里的测试占比（按最宽松规则）
    fn = RULES["path_or_qname"]
    sl_tot = sl_t = rd_tot = rd_t = 0
    for r in c:
        for x in (r.get("shortlist") or []):
            sl_tot += 1
            sl_t += fn(x["path"], x["qname"])
        for b in r["bodies"]:
            rd_tot += 1
            rd_t += fn(b["path"], b["qname"])
    print("短名单：%d / %d = %.1f%% 判为测试实体" % (sl_t, sl_tot, 100.0 * sl_t / sl_tot))
    print("已读集：%d / %d = %.1f%% 判为测试实体" % (rd_t, rd_tot, 100.0 * rd_t / rd_tot))
    return 0


if __name__ == "__main__":
    sys.exit(main())
