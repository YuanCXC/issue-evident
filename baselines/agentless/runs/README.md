# 忠实复现批次索引

运行产物实际落在 `experiments/010-faithful-baseline/runs/<时间戳>/`（与实验同 id），本目录只作索引。

| 批次 | 阶段 | 口径 |
|---|---|---|
| `20261115T1000-adapt-full` | S2 全量 300 题结构注入 | 零 API，`PROJECT_FILE_LOC` 格式 |
| `20261115T1010-mock-smoke` | G1 零调用闸门 3 题 smoke | 零 API，作者 `--mock` |
| `20261115T1030-compare-smoke` | S5 桥接验证（作者官方参考预测） | 300 题，仅验管道 |
| `gate` / `20261115T1030-gate4` | G0 / S4 汇总 | 零 API |

详见 [010 预注册协议](../../experiments/010-faithful-baseline/protocol.md)。
