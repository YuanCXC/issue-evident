# 动作接口修复运行产物

协议见 [057 实验](../../experiments/057-action-interface/README.md)。先看 `gate.json` 与 `completion.json`：闸门失败为 `gate_failed`，主比较完成且核对通过才为 `complete`；没有完成标记时不把中间 `summary.json` 当最终结果。

冻结的无标签输入位于 `inputs/`，模型原始账本为 `started.jsonl`、`requests.jsonl`；逐题评分位于 `decisions/`、`rows.jsonl`。`interface-audit.json` 区分非法键、空动作、有效动作和实际读取变化；合法键不等于定位正确。相同提示的回复来源和费用逐条保留。
