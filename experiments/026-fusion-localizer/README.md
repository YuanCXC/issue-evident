# 026 全仓函数检索与计划取证融合

## 1. 实验定义

机制假设、共用预算与四臂定义见 [融合设计](../../docs/design/2026-11-17-全仓函数检索与计划取证融合.md)。代码复用 012 的源码图、证据窗、终排与模型请求账本，以及 004 的 BM25 和 RRF。数据通过 SQLite 只读 URI 访问；gold 在各题预测完成后才读取。

## 2. 运行

零调用回放历史 CuraLoc 计划。默认优先从不同仓库各取 1 道有完整历史计划的题，再按 Lite 官方题单补足。

```powershell
py -3.12 experiments/026-fusion-localizer/run_experiment.py --run-id 20261117-replay12 --count 12
```

使用新函数目录生成计划并比较端到端定位时，显式选择 `live`。每题共享 1 次计划调用，至多 4 个终排提示，相同提示复用回复。可重复 `--iid` 预先固定题单。

```powershell
py -3.12 experiments/026-fusion-localizer/run_experiment.py --mode live --run-id <批次名> --count 12
```

同一命令可按 `rows.jsonl` 续跑。每题重建并释放一个 `Repository`，内存闸门为 1800 MiB，每 4 题记录 RSS 和 `Pool._cache` 大小。运行目录为 `runs/curaloc-base/026-fusion-localizer/<批次名>/`。
