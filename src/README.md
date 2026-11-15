# src/ 结构（2026-11-15 重建）

用户裁定「src 可以清理」：删除旧 P1 / F2 机制适配层的 11 层实现，
围绕**有源码的冻结作者底座**重建。旧实现在 git 历史中可恢复。

## 保留逐字不动（用户拍板的度量衡与边界）

- `config/paths.py` — 只读数据边界、`data/` 只读 URI、派生资产路径。
- `evaluation/` — S1 评价协议：`GOLD_KEY="S1"`、`KS=(1,3,5,6,8,10,20)`、
  `HISTORICAL_KS=(6,8,10,20)`、Micro 372 / Macro 294 / 文件 300 分母。
  **唯一允许读 gold 的层**。

## 新增

- `config/faithful.py` — 冻结复现配置（`FaithfulSettings`）。
- `faithful/base.py` — 作者路径注入、G0 冻结 hash 校验、逐阶段差异表。
- `cli/faithful.py` — S0–S5 命令行入口（流程正式落在 src 内）。
- `cli/gate` 子命令 — 汇总 G0–G3 到 `verdict.json`。

## 作者源码位置

`baselines/agentless/upstream/5ce5888b9f149beaace393957a55ea8ee46c9f71/`，
字节级原样、27 文件 sha256 校验。**作者源码一行不改、不进 src/**。

## 单向依赖

`config → faithful → evaluation → cli`；`evaluation` 只被 `cli` 调用。
作者源码以外部冻结件被 `faithful` 层加入 `sys.path` 读取。

## 流程

详见 [010 预注册协议](../experiments/010-faithful-baseline/protocol.md) 与
[有源码底座选型与忠实复现流程](../docs/archive/2026-11-15-有源码底座选型与忠实复现流程.md)。

S0 口径冻结 → S1 底座冻结 → S2 适配 → S3 复现 → S4 闸门 → S5 评测 → S6 机制（仅全闸通过后）。
