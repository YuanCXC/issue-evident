# 010 忠实复现运行产物索引

| 目录 | 阶段 | 状态 |
|---|---|---|
| `20261115T0950-adapt-smoke` / `-smoke2` | S2 3 题探针（路径前缀修正） | 完成 |
| `20261115T1000-adapt-full` | S2 全量 300 题结构注入 | 运行中 |
| `20261115T1010-mock-smoke` | G1 零调用闸门 3 题 smoke | PASS |
| `20261115T1030-compare-smoke` | S5 桥接验证（作者官方参考预测，300 题） | 仅验管道 |
| `gate/gate0.json` | G0 结构闸门 | PASS |
| `20261115T1030-gate4/verdict.json` | S4 汇总 | G0/G1 PASS，G2/G3 NOT_RUN |

详见 [协议](../../experiments/010-faithful-baseline/protocol.md)。
