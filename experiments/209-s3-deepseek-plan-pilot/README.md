# S3 低思考 DeepSeek 规划试跑

| 字段 | 内容 |
| --- | --- |
| 编号 | `209-s3-deepseek-plan-pilot` |
| 目的 | 用少量 `deepseek-v4.1-flash` 低思考请求，核对换规划模型对同宽候选覆盖的影响。 |
| 对象与范围 | 从 208 的留存诊断记录按固定随机种子取 4 题。2 题有原计划范围外的漏选金标，1 题有范围内的漏选金标，1 题的金标已由补位带进。抽样使用历史计分，模型输入逐字复用 200 已冻结提示。 |
| 方法 | 复用 S1、S2、宽索引及 200、205、206、208 执行器。以同一份计划提示调用一遍 DeepSeek，按原接口解析至多 3 条查阅。逐题复现千问对照，每题保留原 19–20 个核心候选以及 6 个补位。 |
| 变量 | 规划模型。DeepSeek 请求字段 `output_config.effort` 为 `low`，温度 0.3，输出上限 1,024 token。 |
| 度量 | 进入计划检索序列和最终 25–26 个候选的金标数、逐目标进出、响应状态与服务端用量。 |
| 产物路径 | [冻结清单](../../runs/s3-function-locator/209-s3-deepseek-plan-pilot/20261207-low-plan-pilot/manifest.json) · [执行脚本](../../scripts/2026-12-07-s3-deepseek-plan-pilot.py) |
| 状态 | 冻结并复现 4 题，规划请求上限 4。第一条请求完整计入，原解析器收到可用计划后继续。 |

## 试跑记录

第一道和第二道冻结题分别使用 1,024 和 3,072 个生成 token 上限，均返回 `max_tokens`，正文均为空。第二次请求沿用 `low`，只调高生成上限。用量字段合计为输入 390、缓存读取 5,376、输出 4,096。可计分规划 0 份，其余两题未发。见[归档记录](../../docs/archive/2026-12-07-S3低思考DeepSeek规划试跑.md)与[请求账本](../../runs/s3-function-locator/209-s3-deepseek-plan-pilot/20261207-low-plan-pilot/requests.jsonl)。

## 按网关默认上限续跑

第三道冻结题沿用 `low` 与原提示，请求省略 `max_tokens`。网关以 `end_turn` 结束，交付 3 条合法检查。使用同一执行器和 26 个名额，金标候选覆盖由 0／1 到 1／1。该条请求输入 2,577 token，其中 2,560 为缓存读取，输出 55,841 token。第四题未发。见[续跑报告](../../docs/archive/2026-12-07-S3按网关默认上限验证DeepSeek规划.md)及[逐题计分](../../runs/s3-function-locator/209-s3-deepseek-plan-pilot/20261207-low-plan-pilot/server-default/summary-1.json)。
