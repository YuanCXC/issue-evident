"""python -m src 入口。"""
import sys

from .cli.run import main as run_main

USAGE = """evident 定位器

  python -m src run    批量定位
  python -m src verify 三级验证（逐位 / 指标 / 隔离）

零调用冒烟：
  python -m src run --limit 20 --no-client --outdir scratch/smoke
"""


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    cmd = argv.pop(0)
    if cmd == "run":
        return run_main(argv)
    if cmd == "verify":
        from .cli.verify import main as verify_main
        return verify_main(argv)
    print("未知子命令 %r" % cmd)
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main())
