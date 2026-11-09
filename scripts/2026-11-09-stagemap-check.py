"""STAGE_MAP 补登记的验收：M4F/M4Fsig/M8 各臂的档位必须正确。

这是 §17.30.11 记录缺陷的回归测试：未登记时 info()['tier'] 回退 'P0'，
而实际跑在 P1，任何按它取宇宙边界的工具都会误用池前 200。

用法：python scripts/2026-11-09-stagemap-check.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/009-mechanism-library/code"))
sys.stdout.reconfigure(encoding="utf-8")

import mechanism as M            # noqa: E402
import m0_baseline               # noqa: E402,F401  注册 M0
import m3_reponav                # noqa: E402,F401  注册 M3
import m5_rivet                  # noqa: E402,F401  注册 M5
import m4_curaloc                # noqa: E402,F401  注册 M4
import m4f_curaloc_body          # noqa: E402,F401  注册 M4F
import m4f_ablation              # noqa: E402,F401  注册 M4Fsig
import m8_constraint_adaptive    # noqa: E402,F401  注册 M8A*

EXPECT = {
    # mid: (tier, tier_run, fidelity)
    "M0":     ("P0", None, "F3"),
    "M3":     ("P0", None, "F2"),
    "M5":     ("P1", "P0", "F2"),
    "M4":     ("P1", "P1", "F2"),
    "M4F":    ("P1", "P1", "F2"),
    "M4Fsig": ("P1", "P1", "F3"),
    "M8A1":   ("P1", "P1", "F3"),
    "M8A2":   ("P1", "P1", "F3"),
    "M8A3":   ("P1", "P1", "F3"),
    "M8A3r":  ("P1", "P1", "F3"),
    "M8A4":   ("P1", "P1", "F3"),
}

fails = []


def chk(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + ("  |  " + str(detail) if detail else ""))
    if not cond:
        fails.append(name)


print("[1] 每个已实现机制的档位必须与预注册一致")
reg = set(M.REGISTRY)
unregistered = sorted(set(EXPECT) - reg)
chk("E1 all expected mids are registered", not unregistered, unregistered)

for mid, (tier, tier_run, fid) in EXPECT.items():
    if mid not in M.REGISTRY:
        continue
    d = M.REGISTRY[mid]().info()
    # 已实现的机制，tier_run 不得回退成 None 以外的东西
    if mid not in ("M0", "M3"):
        chk("E2 %-7s tier=%s tier_run=%s" % (mid, d["tier"], d["tier_run"]),
            d["tier"] == tier and d["tier_run"] == tier_run,
            (d["tier"], d["tier_run"]))
    chk("E3 %-7s fidelity=%s" % (mid, d["fidelity"]), d["fidelity"] == fid,
        d["fidelity"])

print()
print("[2] 未登记会回退 P0 —— 这条必须是**旧行为的反例**，证明补登记有效")
chk("E4 M4F 的 info()['tier'] 不再是 P0", M.REGISTRY["M4F"]().info()["tier"] != "P0")
chk("E5 M8A4 的 info()['tier'] 不是 P0", M.REGISTRY["M8A4"]().info()["tier"] != "P0")

print()
print("[3] 跨阶段声明：M8 各臂的 spans 必须含 S1 与 S5（约束来自问题理解，"
      "状态消费在最终排序）")
for mid in ("M8A2", "M8A3", "M8A3r", "M8A4"):
    sp = M.REGISTRY[mid]().info()["spans"]
    chk("E6 %-7s spans=%s" % (mid, sp), "S1" in sp and "S5" in sp, sp)

print()
print("[4] F1 不带 dropped —— M4F/M4Fsig/M8 全部是 F2/F3，不会触发该断言")
chk("E7 no F1 mechanism has dropped ops",
    all(not (M.REGISTRY[m]().info()["fidelity"] == "F1"
             and M.REGISTRY[m]().info()["dropped"])
        for m in M.REGISTRY))

print()
print("[5] M8 五臂的 isolation 声明：全部不可单阶段消融（跨阶段连接本身是机制）")
for mid in ("M8A1", "M8A2", "M8A3", "M8A3r", "M8A4"):
    d = M.REGISTRY[mid]().info()
    chk("E8 %-7s isolatable=%s" % (mid, d["isolatable"]), d["isolatable"] is False)

print()
if fails:
    print("失败 %d 项：%s" % (len(fails), fails))
    sys.exit(1)
print("STAGE_MAP 验收：全部通过")
