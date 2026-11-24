# evident

仓库级问题定位基线工作区。输入一条 Issue，在修复前代码快照上定位需要修改的文件与实体，输出 File / Entity / Span，不生成补丁。

## 目录

| 目录 | 作用 |
|---|---|
| `data/` | 只读原料：SWE-bench test/dev 任务定义、test 侧修复前代码快照、Lite 300 / Verified 500 官方名单 |
| `src/` | 定位器正式源码 |
| `experiments/` | 实验定义：一个实验一个目录，含预注册、`config/`、`code/` |
| `runs/` | 自有方法的运行结果，结构为 `runs/<阶段>/<实验编号>/<时间戳>/`，见 [runs/README.md](runs/README.md) |
| `docs/design/` | 活文档：架构、形式化定义、接口约定 |
| `docs/archive/` | 冻结文档：按日期的实验报告与审查结论（**实验报告一律放这里**） |
| `baselines/` | 外部基线：按方法名组织的冻结源码、复现配置与该方法的复现批次 |
| `scripts/` | 数据构建与工作区维护脚本 |
| `outputs/` | **只放最终交付件**（论文、图表、投稿材料），实验全部做完后才用；**实验报告不放这里** |
| `scratch/` | 临时文件，随时可清空 |

> 易混边界：`outputs/` 与 `docs/archive/` 的分工见 [outputs/README.md](outputs/README.md)。判断标准是「最终要交出去的产品」还是「研究过程的一条记录」——拿不准时默认不进 `outputs/`。

## 分工约定

- `data/` 只读，任何运行不得回写。
- 实验的定义在 `experiments/<id>/`，该实验的运行产物在 `runs/<阶段>/<id>/<时间戳>/`，用同一个 `<id>` 关联。
- 顶层 `runs/` 只放自有方法；外部方法的复现批次放 `baselines/<方法名>/runs/`，两边 manifest 独立，不混算指标。
- `scratch/` 不存放任何需要留档的证据。

## 工作方式硬规则

1. **文档只用编辑工具写，禁止用脚本批量改写。** 大改后先扫 `## ` 标题序列确认无重复编号，再跑 `scripts/2026-11-08-doc-content-guard.py` 核对内容有无丢失。
2. **每完成一项任务即收尾三步**：产物归位（结论进 `docs/`、可复用脚本进 `scripts/`、产物进 `runs/`）→ 清空 `scratch/` → Git 保存。
3. **不得在无版本控制状态下做破坏性操作。**

详见 [AGENTS.md](AGENTS.md)。

## 版本控制

已纳入 Git（2026-11-08）。`.gitignore` 排除 `data/` 与 `scratch/*`（仅保留 `scratch/README.md`）。

各目录边界与命名约定见 [目录结构设计](docs/archive/2026-11-07-工作区目录结构设计.md)、[AGENTS.md](AGENTS.md) 及各级 README。
