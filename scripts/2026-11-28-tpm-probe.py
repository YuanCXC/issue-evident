"""限流标定：直接测「token 桶」的两个参数（容量、补充速率）。

已测读数（2026-11-28 09:00–10:30）：
  · 空窗口下单发 82,869 token 通过；单发 53k 通过。
  · 11.5k × 10 发、间隔 32 秒 → 10/10 通过，337 秒累计 115,130 token（≈ 20.5k/min）。
  · 11.5k 首发通过、25 秒后再发 11.5k → 被 `TPM limit reached` 拒绝。
  · 1.1k 首发通过、2.7 秒后再发 1.1k → 被拒。
  · 1.1k × 4 + 65 秒间隔 → 全部通过。
  · 36.4k 通过后 35 秒再发 13.2k → 被拒。

据此假设：服务端是**token 桶**（容量 C、补充速率 R），单发超过剩余量即拒。
本脚本用「固定大小请求、固定间隔」扫描，找到稳态可承受的最小间隔，从而估 R。

用法：python scripts/2026-11-28-tpm-probe.py --tokens 11500 --gaps 40,32,24
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments/012-curaloc/code")]

from src.faithful.bridge import load_env  # noqa: E402

MODEL = "Qwen/Qwen3-8B"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", type=int, default=11500)
    ap.add_argument("--gaps", default="40,32,24")
    ap.add_argument("--rest", type=float, default=380.0)
    ap.add_argument("--n", type=int, default=8)
    args = ap.parse_args()

    import openai
    env = load_env()
    client = openai.OpenAI(base_url=env["LLM_BASE_URL"], api_key=env["LLM_API_KEY"],
                           max_retries=0, timeout=300)
    probe = "x " * max(1, int(args.tokens / 0.87))
    print(f"model={MODEL} probe_est={args.tokens} rest={args.rest}s", flush=True)

    for gap in [float(x) for x in args.gaps.split(",")]:
        print(f"--- rest {args.rest:.0f}s, gap {gap:.0f}s, n={args.n}", flush=True)
        time.sleep(args.rest)
        accepted, cum, t0 = 0, 0, time.monotonic()
        for i in range(args.n):
            try:
                r = client.chat.completions.create(
                    model=MODEL, messages=[{"role": "user", "content": probe}],
                    max_tokens=4, extra_body={"enable_thinking": False})
                accepted += 1
                cum += r.usage.prompt_tokens
                print(f"  {i} ok pt={r.usage.prompt_tokens} cum={cum} "
                      f"t={time.monotonic()-t0:.0f}s", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"  {i} REJ cum={cum} t={time.monotonic()-t0:.0f}s "
                      f"{str(getattr(exc, 'body', ''))[:70]}", flush=True)
                break
            if i < args.n - 1:
                time.sleep(gap)
        rate = cum / max(1e-9, time.monotonic() - t0) * 60
        print(f"  accepted={accepted}/{args.n} cum={cum} rate={rate:.0f} tok/min", flush=True)

    client.close()


if __name__ == "__main__":
    main()
