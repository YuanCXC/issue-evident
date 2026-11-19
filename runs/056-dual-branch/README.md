# 双分支补查运行产物

协议见 [056 实验](../../experiments/056-dual-branch/README.md)。运行目录保存冻结输入、源码副本、复用出处、逐题结果、请求账本、汇总与核对结果。派生索引缓存可重建，完成后删除。

本轮后台启动后不跟跑。运行结束以 `completion.json` 标识成功或失败；`summary.json` 是逐题更新的中间汇总，未完成时不得当作最终成绩。`verification.json` 为结束审计，`console.log` 与 `error.log` 保留实际日志。输入不含 gold，评分保存在 `decisions/` 和 `rows.jsonl`。
