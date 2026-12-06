# S3 按源码片段的名次增量取证

| 字段 | 内容 |
| --- | --- |
| 编号 | `189-s3-source-rank-gain` |
| 目的 | 验证在宽候选表和相同源码预算下，按加入原始片段后的名次增量分配源码，能否提高函数 Recall@10。 |
| 对象与范围 | SWE-bench Lite 的 299 道有效题，159 核验的 321 个目标函数。使用修复前快照和现有候选产物。 |
| 方法 | A 给多查询原序的 125 B 源码卡。B 从同批原卡出发，按冻结 BM25 名次增量比较候选源码片段与原卡，允许预算内换片及用余量补片。两臂使用同一份全仓目录和同一字符串 ID 映射，千问单次选 10 个函数。 |
| 变量 | 源码分配。每题以 A 的原卡源码用量为共同预算，逐题校验装包后的完整提示也在 A 的用量内。 |
| 度量 | 全 321 个目标的 Recall@10、B 对 A 的新增和挤出、原 125 命中保留量、证据实际展示、完整交付、token 和延迟。相同提示哈希共用一次回复，API 失败或无效项按缺失计入。 |
| 产物路径 | [脚本](../../scripts/2026-12-06-s3-source-rank-gain.py)，[运行目录](../../runs/s3-function-locator/189-s3-source-rank-gain/20261206-paired/) |
| 状态 | 2026-12-06 完成 299 题预检及 598 次正式请求。见[归档报告](../../docs/archive/2026-12-06-S3源码片段名次增量验证.md)。 |

## 方法

1. 目录取六类冻结输入的并集。窗内来自 125 多查询前 40、126 四路各前 40、187 调用和 188 的读写／值定义与使用关系／继承图、162 单查询前 200。窗外来自 054 全仓函数前 400 中的窗外条目。函数按 `(path, qname)` 去重。
2. 使用 125 的 issue section 切分规则。每个查询使用同一候选池的 IDF 和完整文档长度。在文件路径与限定名上加一段可回溯到源码的完整语句，只改变该条目的词频和得分。其他条目的分数固定。片段效用取各查询的 `1/(60+r)` 增量之和。原卡也用同一规则计算效用。
3. B 按每个 token 的效用检查片段。容量允许时直接补片，需要换片时比较新片段与可移除原片段的效用。最终复核 Qwen tokenizer 的完整提示用量。无法唯一绑定原始函数的目录条目仍留在目录中。
4. 两臂各调用一次 `Qwen/Qwen3-8B`。按题用固定哈希决定两臂的发出顺序。程序源码处理限于静态读取和 AST 解析。正式评分使用 159 核验的目标。

## 复算

```powershell
python -B scripts/2026-12-06-s3-source-rank-gain.py prepare --out runs/s3-function-locator/189-s3-source-rank-gain/20261206-paired
python -B scripts/2026-12-06-s3-source-rank-gain.py coverage --out runs/s3-function-locator/189-s3-source-rank-gain/20261206-paired
python -B scripts/2026-12-06-s3-source-rank-gain.py model --out runs/s3-function-locator/189-s3-source-rank-gain/20261206-paired
```
