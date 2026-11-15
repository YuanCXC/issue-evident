# 实验 011 SWE-Adept 定位请求预算

## 实验设计

复用 SWE-Adept 的代码树、搜索工具、提示词和两阶段筛选。适配层从项目 SQLite 导出单题修复前快照，用硅基流动 `Qwen/Qwen3-8B` 发送真实请求。评估程序在预测落盘后读取 S1 标签。用相同 Lite 题对比总请求预算 5 和 8，分别保留最多 3 和 6 次搜索请求，另留 2 次给筛选。相邻题交替改变两档的执行顺序。

## 运行方式

使用 Python 3.12，在项目根目录执行。`.env` 需配置硅基流动中国端点和 `Qwen/Qwen3-8B`。

```powershell
py -3.12 -m pip install openai tiktoken psutil pyyaml tree-sitter==0.25.2 tree-sitter-language-pack==0.13.0 rapidfuzz==3.14.3
py -3.12 experiments/011-swe-adept-budget/code/run.py --run-id 20261115-pilot --limit 12 --budgets 5 8
```

同名批次续跑时加 `--resume`，沿用原有参数。`--prepare-only` 可核查快照物化和代码树生成，模型兼容性由真实批次验证。每题每档写入 `rows.jsonl`。遇到连接超时等服务端结果未确认的情况，停止本次启动并保留记录。`summary.json` 按两档共同已有记录的题计算指标，失败和空输出在这些题上计零。

## 适配口径

- 硅基流动以串行发送并关闭思考模式。应用层按真实发送次数封顶，连接层关闭自动重试。
- 过滤阶段选择文本输出。输入较长时优先裁剪工具返回的源码，记录裁剪次数。
- 文件榜保留作者预测顺序。函数榜用本地符号的文件、限定名和行号消歧，无法唯一定位的项计入映射失败。
- 临时快照逐题清理。内存闸门 1,800 MiB，日志逐题记录 RSS。批次产物归入 [SWE-Adept 基线目录](../../baselines/swe-adept/README.md)。
