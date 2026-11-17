"""运行规则或 API 重排参考版，评价标签只在 exp 中使用。"""

import argparse
import logging
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))

from exp.common.config import load_config
from exp.common.runner import run

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行需求保持式三级代码定位参考版")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("default.json"), help="实验 JSON 配置")
    parser.add_argument("--limit", type=int, help="本次任务上限")
    parser.add_argument("--instance-id", action="append", default=[], help="选择实例，可以重复指定")
    parser.add_argument("--evaluate", action="store_true", help="在 exp 内读取 patch 并执行离线评价")
    parser.add_argument("--output", type=Path, help="运行产物父目录")
    parser.add_argument("--env", type=Path, default=PROJECT_ROOT / ".env", help="各模型角色 API 配置所在的 env 文件")
    parser.add_argument("--scorer-mode", choices=("rule", "discriminative"), help="规则排序或 API 判别式重排")
    parser.add_argument("--feedback-mode", choices=("off", "selective", "always"), help="关闭反馈、按需实体选择或门控消融")
    parser.add_argument("--max-operations", type=int, help="任务级控制操作安全上限")
    parser.add_argument("--max-inspected-tokens", type=int, help="任务级唯一代码词法 token 上限")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s：%(message)s")
    try:
        config = load_config(args.config)
        if args.limit is not None:
            config["limit"] = args.limit
        if args.output is not None:
            config["output"] = str(args.output.resolve())
        if args.evaluate:
            config["evaluation"] = True
        runtime = config.setdefault("runtime", {})
        if args.scorer_mode is not None:
            runtime["scorer_mode"] = args.scorer_mode
        if args.feedback_mode is not None:
            runtime["feedback_mode"] = args.feedback_mode
        for name in ("max_operations", "max_inspected_tokens"):
            value = getattr(args, name)
            if value is not None:
                runtime[name] = value
        run(config, set(args.instance_id) if args.instance_id else None, args.env.resolve())
        return 0
    except Exception:
        logger.exception("实验入口运行失败")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
