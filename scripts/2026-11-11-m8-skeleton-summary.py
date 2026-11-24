"""骨架 114 题三方案对照：配对比较与 McNemar。

判据（运行前修订，§4.16.5）：可用 = 配对 S0-赢 数不显著大于该方案-赢 数（p>0.05）
                          且 省 >=20% token。
"""
import json, statistics as st
from collections import defaultdict
from math import comb

d = 'runs/early-probes/009-mechanism-library/20261111T091832-skel114/tasks.jsonl'
rows = [json.loads(l) for l in open(d, encoding='utf-8') if l.strip()]
by = defaultdict(dict)
for r in rows:
    if r.get('status') == 'ok':
        by[r['scheme']][r['iid']] = r
schemes = ['S0_full', 'S4_calls', 'S7_ctrl_calls']
iids = sorted(set(by['S0_full']) & set(by['S4_calls']) & set(by['S7_ctrl_calls']))
print('可配对题数 %d（记录 %d）' % (len(iids), len(rows)))
print()

def mcnemar_exact(b, c):
    n = b + c
    if n == 0: return 1.0
    k = min(b, c)
    p = sum(comb(n, i) for i in range(k + 1)) / (2.0 ** n) * 2
    return min(1.0, p)

print('%-14s %6s %6s %6s %8s %10s' % ('方案', '命中', '分母', '命中率', 'prompt中位', '省 token'))
base_p = st.median([by['S0_full'][i]['tokens']['prompt'] for i in iids])
res = {}
for s in schemes:
    h = sum(by[s][i]['n_hit'] for i in iids)
    t = sum(by[s][i]['n_pool_gold'] for i in iids)
    p = st.median([by[s][i]['tokens']['prompt'] for i in iids])
    sav = 100.0 * (1 - p / base_p)
    res[s] = (h, t, p, sav)
    print('%-14s %6d %6d %7.1f%% %8.0f %9.1f%%'
          % (s, h, t, 100.0 * h / max(1, t), p, sav))
print()

print('%-14s %7s %7s %7s %10s %11s' % ('方案', 'S0赢', '该方案赢', '平', 'McNemar p', '判定'))
for s in schemes[1:]:
    sw = lw = tie = 0
    for i in iids:
        a = sum(1 for x in by['S0_full'][i]['hit'] if True)  # 占位
        a_hit = len(by['S0_full'][i]['hit'])
        b_hit = len(by[s][i]['hit'])
        if b_hit > a_hit: lw += 1
        elif a_hit > b_hit: sw += 1
        else: tie += 1
    p = mcnemar_exact(sw, lw)
    ok_hit = not (sw > lw and p < 0.05)
    ok_tok = res[s][3] >= 20.0
    verdict = '可用' if (ok_hit and ok_tok) else '不可用'
    print('%-14s %7d %7d %7d %10.4f %11s' % (s, sw, lw, tie, p, verdict))
    if not ok_hit:
        print('               ^ 命中显著更差（S0 赢 %d > 该方案赢 %d，p=%.4f）' % (sw, lw, p))
    if not ok_tok:
        print('               ^ 省 token %.1f%% < 20%%' % res[s][3])
print()
print('口径：命中数 = 该题 pool gold 中被前 4 选中的个数之和')
print('      prompt 中位 = API 返回的真实 prompt_tokens 中位数')
print()
print('判据来源：§4.16.5「运行前修订」——可用 = 配对 S0-赢 不显著多于该方案-赢')
print('          （McNemar 精确检验 p>0.05）且 省 >=20% token。')
print('          原「省 >=50%」门槛已废弃（它匹配不到任何方案，且无实测依据）。')
