# 多起点定向补查预算运行

- 协议：experiments/058-directed-budget/README.md。
- 入口：scripts/2026-11-19-directed-budget.py。
- 批次：20261119-budget36。
- 复用 056 的 36 题开发集合，比较 independent、merged、mechanical。
- 先自动检查 6 题共享评分，通过才继续主比较；本文件为启动前记录，没有模型结果。
- 运行产物包含冻结输入、原始请求、共享评分、逐臂决定、逐题 rows.jsonl、资源日志和终止审计。
