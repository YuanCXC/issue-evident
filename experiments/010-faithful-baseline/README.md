# 010 有源码底座的忠实复现

- 日期：2026-11-15。
- 触发：用户「换一个有源码的底座」「E:\...\evident-beta 中有你需要的源码 开始吧」「src 可以清理」。
- 底座：[Agentless 5ce5888](../../baselines/agentless/README.md) 冻结源码，字节级原样。
- 详细流程与闸门：[有源码底座选型与忠实复现流程](../../docs/archive/2026-11-15-有源码底座选型与忠实复现流程.md)。
- 预注册判据：[protocol.md](protocol.md)。

## 目录

- `protocol.md` — S0–S7、G0–G3、停止规则（运行前冻结）
- `code/` — `freeze.py`（S1 校验）、`adapt.py`（S2 结构注入）、`reproduce.py`（S3 编排）、`gate.py`（S4）、`compare.py`（S5）
- `runs/<时间戳>/` — 运行产物
- `src/`（仓库根） — 编排入口 `src/cli/faithful.py` 与冻结配置 `src/config/faithful.py`

## 边界

- 作者源码一行不改；适配只发生在结构注入、依赖路径、模型角色桥接三处。
- `data/` 全程只读；Gold 只允许 `src/evaluation/` 读取。
- 忠实复现通过 G0–G3 之前，不挂载任何本项目机制。

## G3 真模型批次的边界决策（2026-11-15）

beta `exp/reproduction/run.py` 的 `inside()` 强制 `--output` 落在 **beta 仓库内**，`--cohort lite300` 读 beta 自己的名单常量，`--env-file` 默认 beta `.env`。本工作区对 beta 的授权是**只读源码**，产物归位规则要求落在 `runs/early-probes/010-faithful-baseline/`。二者冲突时：

- **不启动** beta `run.py` 真模型批次，不写 beta 工作区，不改其 `inside()`；
- G3 在 `verdict.json` 中如实记 **NOT_RUN**，`S6_allowed=false`；
- 已完成的 G0 / S2 / G1 / S5 桥均为零 API，不受此限，照常归档。

这不是「跳过」，而是按预注册 §7「任一 FAIL / NOT_RUN 即停、不进入 S6」执行。真模型批次须在明确「跨工作区产物边界」后另立批次，不借本次授权放宽。

## 实现原理核对（本轮实际读到源码的证据）

- 作者 `PROJECT_FILE_LOC` 注入点：`preprocess_data.py:648-663`；结构由作者 `parse_python_file()` 生成。
- 作者 `--mock` 零 API：`FL.py:325-333`。
- beta 注入式适配：`native.py:135-185` `run_agentless()`、`framework.py:7-99`、`transport.py:408-435`、`run.py:22`。
- 两个独立 `top_n`：`combine=5`（`native.py:174`）与 `related=3`（`native.py:178`）。
