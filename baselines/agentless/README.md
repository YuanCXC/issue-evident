# Agentless 冻结底座

- 来源：[OpenAutoCoder/Agentless](https://github.com/OpenAutoCoder/Agentless)
- 冻结 commit：`5ce5888b9f149beaace393957a55ea8ee46c9f71`
- 迁入来源（用户 2026-11-15 授权只读）：`E:\Code_Personal\Subject\evident-beta\data\外部资源\baselines\Agentless\<commit>`
- 字节级原样，不改内部文件；`source.json` 记录 27 个作者文件的 sha256，迁入后复核 0 不匹配。
- `upstream/<commit>/` — 冻结作者源码、`README_swebench.md` 逐条复现命令
- `config/` — 无凭据复现参数摘要（模型角色、预算、seed、workers）
- `runs/` — 忠实复现批次索引（运行产物实际落在 `experiments/010-faithful-baseline/runs/`）

## 状态边界

1. 作者源码不进 `src/`；`src/` 只做编排与适配。
2. 忠实复现批次只作对照价值；新增机制是研究贡献，二者不混写成同一成果。
3. 外部 `evident-beta` 的历史复现数字不作为本工作区判据来源；本底座只用作者源码、官方发布参考与本工作区 `data/`。
4. AGENTS §5 的「禁止读取其他工作区」由用户 2026-11-15「E:\...\evident-beta 中有你需要的源码 开始吧」对该目录的本次读取授权覆盖；授权范围限于**只读源码与复现框架**，不含迁移旧性能结论。
