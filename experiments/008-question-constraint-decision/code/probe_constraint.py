"""008 预研第 1 关：8B 模型能否抽出「有原文依据」的问题约束。

主线：issue 正文 -> claims（每条必须带原文片段）-> 机械核验片段是否真在原文中。

只读 problem_statement，不看 patch/test/gold。
模型调用串行留间隔，避免 RPM 限流。
"""
from __future__ import annotations

import collections
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request

LITE = "data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = "data/原始数据/SWE-bench/jsonl/test.jsonl"
AUDIT_SAMPLE = "runs/early-probes/008-预研"  # 仅用于说明，实际从 Lite 重新抽样并排除旧 50

N = 20
SEED = 20261109
SLEEP = 7.0          # 串行间隔，规避 RPM 限流
MAX_CHARS = 4000     # issue 截断，控制输入成本


def load_env(path: str = ".env") -> dict:
    cfg = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def build_sample(n: int = N) -> list[dict]:
    lite = json.load(open(LITE, encoding="utf-8"))
    ids = set(lite["instance_ids"])
    rows = {}
    for line in open(TEST, encoding="utf-8"):
        d = json.loads(line)
        if d["instance_id"] in ids:
            rows[d["instance_id"]] = {
                "instance_id": d["instance_id"],
                "repo": d["repo"],
                "problem_statement": d.get("problem_statement") or "",
            }
    rng = random.Random(SEED)
    # 按仓库分层，尽量覆盖不同项目
    by_repo = collections.defaultdict(list)
    for iid in sorted(rows):
        by_repo[rows[iid]["repo"]].append(iid)
    picked: list[str] = []
    repos = sorted(by_repo, key=lambda r: -len(by_repo[r]))
    i = 0
    while len(picked) < n:
        progressed = False
        for repo in repos:
            if i < len(by_repo[repo]) and len(picked) < n:
                picked.append(by_repo[repo][i])
                progressed = True
        if not progressed:
            break
        i += 1
    rng.shuffle(picked)
    return [rows[x] for x in picked[:n]]


PROMPT = """You are analysing a bug report to decide what to verify in the source code.

Extract the VERIFIABLE FACTS expressed by the report. For each fact, you MUST quote the
exact substring of the report that supports it.

Rules:
- "source_span" must be copied verbatim from the report text. Do not paraphrase.
- If the report does not state something, do NOT invent it.
- "kind" is one of: trigger (a condition under which the problem occurs),
  actual (what happens now), expected (what should happen),
  mismatch (two statements in the report that are inconsistent).
- Output at most 4 facts. Fewer is better than invented ones.
- If nothing verifiable can be extracted, output an empty list.

Reply with JSON only:
{{"claims": [{{"kind": "...", "source_span": "...", "assertion": "<=25 words"}}]}}

REPORT:
---
{report}
---"""


def call_llm(cfg: dict, prompt: str, timeout: int = 120) -> tuple[int, dict | str, float]:
    url = cfg["LLM_BASE_URL"].rstrip("/") + cfg["LLM_API_PATH"]
    payload = {
        "model": cfg["LLM_MODEL"],
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 700,
        "temperature": 0,
        "enable_thinking": False,
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cfg['LLM_API_KEY']}"},
        method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8")), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300], time.time() - t0
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}", time.time() - t0


def parse_claims(content: str):
    if not content:
        return None
    s = content.strip()
    cands = [s]
    if "```" in s:
        for seg in s.split("```")[1::2]:
            seg = seg[4:] if seg.lower().startswith("json") else seg
            cands.append(seg.strip())
    i, j = s.find("{"), s.rfind("}")
    if i >= 0 and j > i:
        cands.append(s[i:j + 1])
    for c in cands:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict) and "claims" in obj:
                return obj["claims"]
            if isinstance(obj, list):
                return obj
        except Exception:
            continue
    return None


def main() -> None:
    cfg = load_env()
    sample = build_sample()
    print(f"sample={len(sample)} model={cfg['LLM_MODEL']}")

    out_dir = os.path.join("runs", "008-预研",
                           time.strftime("%Y%m%dT%H%M-constraint"))
    os.makedirs(out_dir, exist_ok=True)
    print(f"out={out_dir}\n")

    stats = collections.Counter()
    rows = []
    total_tok = 0

    for idx, r in enumerate(sample):
        ps = r["problem_statement"][:MAX_CHARS]
        prompt = PROMPT.format(report=ps)
        attempts = 0
        while True:
            st, body, dt = call_llm(cfg, prompt)
            attempts += 1
            if st == 200 or attempts >= 3:
                break
            if st == 429:
                stats["retry_429"] += 1
                time.sleep(20)
            else:
                break

        rec = {"instance_id": r["instance_id"], "repo": r["repo"],
               "http": st, "elapsed": round(dt, 2), "attempts": attempts}

        if st != 200 or not isinstance(body, dict):
            stats["call_fail"] += 1
            rec["error"] = str(body)[:200]
            print(f"[{idx+1:2d}/{len(sample)}] {r['instance_id'][:40]:42s} FAIL {st}")
            rows.append(rec)
            time.sleep(SLEEP)
            continue

        stats["call_ok"] += 1
        u = body.get("usage", {}) or {}
        tok = u.get("total_tokens") or 0
        total_tok += tok
        rec["tokens"] = tok
        rec["reasoning_tokens"] = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)

        content = body["choices"][0]["message"].get("content") or ""
        claims = parse_claims(content)
        if claims is None:
            stats["parse_fail"] += 1
            rec["claims"] = []
            rec["parse"] = "fail"
            print(f"[{idx+1:2d}/{len(sample)}] {r['instance_id'][:40]:42s} PARSE-FAIL")
        else:
            stats["parse_ok"] += 1
            rec["parse"] = "ok"
            kept, bad = [], []
            for c in claims:
                if not isinstance(c, dict):
                    continue
                span = str(c.get("source_span") or "")
                if span and span in ps:
                    kept.append(c)
                else:
                    bad.append(c)
                    stats["bad_span"] += 1
            rec["claims"] = kept
            rec["bad_spans"] = bad
            stats["claims_ok"] += len(kept)
            stats["claims_total"] += len(kept) + len(bad)
            print(f"[{idx+1:2d}/{len(sample)}] {r['instance_id'][:40]:42s} "
                  f"claims={len(kept)} bad={len(bad)} tok={tok} {dt:.1f}s")

        rows.append(rec)
        time.sleep(SLEEP)

    path = os.path.join(out_dir, "constraint_probe.jsonl")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")

    print("\n== 汇总 ==")
    n = len(sample)
    print(f"调用成功        {stats['call_ok']}/{n}")
    print(f"JSON 可解析      {stats['parse_ok']}/{n}")
    tot = stats["claims_total"]
    ok = stats["claims_ok"]
    print(f"source_span 命中  {ok}/{tot}" + (f" = {ok/tot:.1%}" if tot else " (无 claim)"))
    print(f"有效 claim 总数   {ok}")
    print(f"平均每题有效      {ok/n:.2f}")
    print(f"总 tokens        {total_tok}")
    print(f"429 重试         {stats['retry_429']}")
    print(f"\n产物: {path}")


if __name__ == "__main__":
    main()
