# 动作接口修复运行产物

协议见 [057 实验](../../experiments/057-action-interface/README.md)。先看 `gate.json` 与 `completion.json`：闸门失败为 `gate_failed`，主比较完成且核对通过才为 `complete`；没有完成标记时不把中间 `summary.json` 当最终结果。

冻结的无标签输入位于 `inputs/`，模型原始账本为 `started.jsonl`、`requests.jsonl`；逐题评分位于 `decisions/`、`rows.jsonl`。`interface-audit.json` 区分非法键、空动作、有效动作和实际读取变化；合法键不等于定位正确。相同提示的回复来源和费用逐条保留。

2026-11-19 18:19（北京时间）闸门失败停止，`completion.json` 为 `gate_failed`，主比较未启动，无新增补回成绩。实际 6 次请求、56,117 token，18 个动作中 16 个仍指向初始文件。后处理 `gate-verification.json` 为审计 `PASS`，表示失败记录及停止行为核对通过；不替代主比较的 `verification.json`。报告见 [动作接口小样本验证](../../docs/archive/2026-11-19-动作接口小样本验证.md)，审计脚本为 `scripts/2026-11-19-action-interface-audit.py`，不新增模型调用。
