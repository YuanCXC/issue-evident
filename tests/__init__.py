"""正式系统的自动化测试。

范围严格限定：**零数据、零模型、零 IO 的纯函数**。
需要建池或调模型的验证一律走 src/cli/verify.py，不进 pytest
（那些动辄 25 分钟、峰值 500MB，不适合当单元测试）。

分层对应：
  tests/test_ir_*.py          L1 逐位一致性（必须与 001-007 完全相同）
  tests/test_selection_*.py   L5 排序键与 2x2 开关
  tests/test_evaluation_*.py  L9 指标计算
  tests/test_config_*.py      L0 注册表与路径
"""
