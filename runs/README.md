# runs/ 目录结构

- 建立日期：2026-11-24
- 结构：`runs/<阶段>/<实验编号>/<时间戳>/`
- 生成脚本：`scripts/2026-11-24-reorganise-runs.py`

---

## 1. 二级目录（阶段）

| 阶段目录 | 含义 | 实验数 |
|---|---|---:|
| `s0-preprocess` | 仓库静态预处理：AST、符号表、调用 / 继承 / 重写 / 导入关系图 | 3 |
| `s1-file-selection` | 选文件：四路 RRF ＋ 千问单列表，输出前 10 个文件 | 13 |
| `s2-recovery` | 补查：`dir_import` 从 S1 第 11–300 位补回遗漏文件，及导向它的全部轮次 | 60 |
| `s3-function-locator` | 函数定位：在 15 个文件窗内把 372 个目标函数排进前 10（115–129） | 15 |
| `curaloc-base` | CuraLoc 底座重写与其阶段消融；不属于本项目的 S 阶段 | 21 |
| `early-probes` | 采纳 CuraLoc 底座之前的早期探查 | 16 |

## 2. 三级目录（实验编号）

三级目录名与 `experiments/<id>/` 一一对应，`runs/<阶段>/<id>/<时间戳>/` 与 `experiments/<id>/` 用同一 `<id>` 关联。

两个编号共用 `073`：
- `073-cached-union-audit`（071 与 072 的缓存并集核对）
- `073-exact-binding`（修正绑定后的精确引用）

## 3. 保留在顶层、不归属任何阶段

| 目录 | 内容 |
|---|---|
| `_guard` | 文档守卫基线 |
| `baselines` | 外部基线复现批次（3 个） |
| `locator` | 定位器验证批次（4 个） |

## 4. 散落日志

原 `runs/` 顶层有 43 个 `.log`，按文件名数字前缀归入对应实验目录。改动后顶层无散落日志。

## 5. 引用改写

全库 `runs/<编号>` 形式的引用一并改写为 `runs/<阶段>/<编号>`，共 **2591** 处、**1140** 个文件。

| 目录 | 改写数 |
|---|---:|
| `runs/` | 1387 |
| `scripts/` | 458 |
| `docs/` | 376 |
| `experiments/` | 346 |
| `.gitignore` | 8 |
| `outputs/` | 7 |
| `.gitattributes` | 6 |
| `src/` | 3 |

改写采用二进制读写，只替换 `runs/<编号>` 片段，不触碰行尾。核验：LF 文件仍为 LF、CRLF 文件仍为 CRLF；改写后重跑 `scripts/2026-11-23-dir-import-k-curve.py` 输出与改写前一致。

## 6. 不属于本工作区的同名片段

全库另有 6 处 `runs/` 前缀文本并非本仓库目录，未改写：

| 位置 | 内容 |
|---|---|
| `baselines/beta-localizer/inputs/requirements_merged.jsonl` | 3 处 Azure / GitHub 的 `actions/runs/<数字>/jobs` URL |
| `docs/design/2026-11-07-外部对比实验迁入方案.md` | 1 处被禁外部工作区的 `runs/lite300-bm25-20261025/bm25-r01` |
| `docs/design/2026-11-13-定位器架构基线.md` | 1 处 CLI 示例 `--outdir runs/locator/p1` |
