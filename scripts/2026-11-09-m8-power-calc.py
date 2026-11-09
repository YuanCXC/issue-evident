"""判据功效计算：在「已读函数里 gold vs 非 gold」上比 responsible 判断，可检出多大效应。

为什么必须先算这一个数
----------------------
「已读集合内 gold 占比」约 2.7%（40 题读到 17 个 gold / 640 次读），不是 50%。
在这个基数下，正例只有十几个。若不先算功效，测出一个 3/17 时：
  · 说「有信号」——可能是噪声；
  · 说「接近随机」——可能是样本不足。
两者对下一步的意义完全不同：前者要扩样本，后者才支持「闭环不成立」。

故本脚本只做一件事：给定正例数 n_pos 与负例数 n_neg，算 80% 功效下可检出的
AUC 下界（单侧）。若可检出下界高到不现实（>0.75），就该先扩样本再测。

零 API、零 gold、不读任何 run 产物。
"""
import math


def se_auc(n_pos, n_neg):
    """Hanley-McNeil 的 AUC 标准误，取 A=0.5 时的上界（最保守）。

    SE = sqrt( (n1+n2+1) / (12*n1*n2) )，A=0.5 时这是最大方差。
    """
    return math.sqrt((n_pos + n_neg + 1.0) / (12.0 * n_pos * n_neg))


def detectable(n_pos, n_neg, z=2.8):
    """80% 功效、alpha=0.05 单侧（z_alpha=1.645 + z_beta=0.84 = 2.485；取 2.8 更保守）。

    返回 A=0.5 基础上可检出的最小 AUC 增量。
    """
    return z * se_auc(n_pos, n_neg)


print("=" * 78)
print("判据功效：AUC of responsible-indicator over read functions")
print("=" * 78)
print("")
print("假设：每题读 16 个函数，已读集合内 gold 占比 2.7%（40 题实测基数）")
print("")
print("%8s %8s %9s %9s %12s %10s"
      % ("n_task", "n_pos", "n_neg", "SE(AUC)", "可检出AUC", "判定"))
for n_task in (12, 40, 100, 300):
    n_pos = max(1, round(16 * n_task * 0.027))
    n_neg = 16 * n_task - n_pos
    se = se_auc(n_pos, n_neg)
    det = 0.5 + detectable(n_pos, n_neg)
    verdict = ("功效充足" if det <= 0.65 else
               ("勉强" if det <= 0.75 else "功效不足"))
    print("%8d %8d %9d %9.4f %12.3f %10s"
          % (n_task, n_pos, n_neg, se, det, verdict))

print("")
print("读法：")
print("  · 可检出AUC 是「在 80% 功效下能检出多大 AUC」的下界；低于它看不到。")
print("  · 若真实效应是 AUC=0.65（中等偏弱），需要 n_pos ≈ 40 才有功效。")
print("  · 40 题（n_pos≈17）可检出的下界约 0.70——只有强效应才看得见。")
print("")
print("=" * 78)
print("预注册含义")
print("=" * 78)
print("1. 必须预注册「样本不足」这一档，且在观测到正例数之前不设「接近随机」的判定线。")
print("2. 若 n_pos < 20，无论 AUC 是多少都只能报「功效不足」，不得报「接近随机」。")
print("3. 想区分「随机」与「弱信号」，最低需要 n_pos ≈ 40，即 40 题 x 读 16 不够，")
print("   要么把读预算提到 40+，要么把题数提到 100。")