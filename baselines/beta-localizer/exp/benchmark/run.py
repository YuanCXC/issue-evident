"""运行完整公开名单或确定性分片，全部产物沿用项目定位器和模型配置。"""

import argparse
import logging
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT))

from exp.benchmark.cohort import load_cohort, shard_ids, validate_inputs
from exp.common.config import load_config, runtime_options
from exp.common.runner import run
from exp.common.manifest import write_json

logger = logging.getLogger(__name__)

# 允许通过 --set 覆盖的字符串运行参数；用于同一基准上的单变量对照。
STATIC_OVERRIDES = {"preview_scope": ("problem", "requirement"),
                    "state_sharing": ("none", "materials", "full"),
                    "gap_mode": ("off", "guided", "guided_query", "guided_full", "targeted"),
                    "requirement_mode": ("parsed", "whole"),
                    "query_mode": ("single", "multi"),
                    "relation_mode": ("off", "structured")}


def apply_overrides(config: dict, values: list[str]) -> dict:
    """把 --set name=value 写入 runtime，并按正式校验器检查组合是否合法。"""
    overrides = {}
    for raw in values or ():
        if "=" not in raw:
            raise ValueError(f"--set 需要 name=value 格式：{raw}")
        name, _, text = raw.partition("=")
        if name == "skeleton_selection":
            if text not in ("true", "false"):
                raise ValueError("skeleton_selection 只接受 true 或 false")
            overrides[name] = text == "true"
            continue
        if name in STATIC_OVERRIDES:
            if text not in STATIC_OVERRIDES[name]:
                raise ValueError(f"参数 {name} 只接受 {STATIC_OVERRIDES[name]}：{raw}")
            overrides[name] = text
            continue
        try:
            value = int(text)
        except ValueError:
            raise ValueError(f"未知或非整数覆盖参数：{raw}") from None
        if value < 1:
            raise ValueError(f"覆盖参数必须为正整数：{raw}")
        overrides[name] = value
    if overrides:
        runtime = config.setdefault("runtime", {})
        runtime.update(overrides)
        runtime_options(runtime)
    return overrides


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按完整公开名单运行定位基准")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("lite.json"), help="相邻实验配置")
    parser.add_argument("--shard-index", type=int, default=0, help="分片编号，从零开始")
    parser.add_argument("--shard-count", type=int, default=1, help="确定性分片数量，汇总时必须齐全")
    parser.add_argument("--output", type=Path, help="产物父目录，不覆盖历史运行")
    parser.add_argument("--env", type=Path, default=PROJECT_ROOT / ".env", help="现有模型 API 配置")
    parser.add_argument("--preflight", action="store_true", help="只校验输入，不调用任何模型")
    parser.add_argument("--set", action="append", metavar="NAME=VALUE",
                        help="覆盖单个运行参数（可重复），用于单变量对照")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s：%(message)s")
    try:
        config = load_config(args.config)
        overrides = apply_overrides(config, args.set)
        cohort = load_cohort(Path(config["benchmark_manifest"]))
        ids = shard_ids(cohort, args.shard_index, args.shard_count)
        preflight = validate_inputs(config, cohort)
        logger.info("公开基准预检：%s，共 %s 条，已有需求 %s 条，输入问题 %s 个",
                    cohort["dataset"], preflight["count"], preflight["requirements"], len(preflight["input_issues"]))
        if args.preflight:
            return 0 if not preflight["input_issues"] else 1
        if args.output is not None:
            config["output"] = str(args.output.resolve())
        metadata = {"dataset": cohort["dataset"], "count": cohort["count"],
                    "cohort_sha256": cohort["sha256"], "shard_index": args.shard_index,
                    "shard_count": args.shard_count}
        if overrides:
            metadata["option_overrides"] = overrides
        output = run(config, set(ids), args.env.resolve(), benchmark=metadata)
        write_json(output / "preflight.json", preflight)
        return 0
    except Exception:
        logger.exception("公开基准入口失败")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
