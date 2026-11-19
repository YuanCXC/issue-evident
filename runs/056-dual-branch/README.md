# 双分支补查运行产物

协议见 [056 实验](../../experiments/056-dual-branch/README.md)。运行目录保存冻结输入、源码副本、复用出处、逐题结果、请求账本、汇总与核对结果。派生索引缓存可重建，完成后删除。

本轮后台启动后不跟跑。运行结束以 `completion.json` 标识成功或失败；`summary.json` 是逐题更新的中间汇总，未完成时不得当作最终成绩。`verification.json` 为结束审计，`console.log` 与 `error.log` 保留实际日志。输入不含 gold，评分保存在 `decisions/` 和 `rows.jsonl`。

2026-11-19 17:28（北京时间）已完成，`completion.json` 为 `complete`，`verification.json` 为 `PASS`。用户询问后读取结果，归档为 [双分支补查比较](../../docs/archive/2026-11-19-全仓与定向双分支补查比较.md)。实际 82 次请求、952,851 token，新增前 5 的补回两臂均为 8/14。分支有效性后处理见 `branch-audit.json`，入口为 `scripts/2026-11-19-dual-branch-analyse.py`，不调用模型。
