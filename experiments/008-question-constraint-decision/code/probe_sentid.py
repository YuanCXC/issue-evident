"""验证替代方案：不要求模型抄原文，而是给 issue 句子编号，让模型输出编号。

这样 source_span 由编号机械还原，命中率按构造为 100%，消除「抄不准」这一失效来源。
"""
from __future__ import annotations

import collections
import json
import re
import time
import urllib.error
import urllib.request

LITE = "data/处理数据/公开基准/swebenchlitevalidated.json"
TEST = "data/原始数据/SWE-bench/jsonl/test.jsonl"
N = 14
SLEEP = 15.0
MAX_SENT = 40


def load_env(path=".env"):
    cfg = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def split_sentences(text: str, limit: int = MAX_SENT):
    """粗粒度分句：按换行与句号切，保留原文本片段。"""
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    out, seen = [], set()
    for p in parts:
        p = p.strip()
        if len(p) < 8:
            continue
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
        if len(out) >= limit:
            break
    return out


def build_sample(n=N):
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
    by_repo = collections.defaultdict(list)
    for iid in sorted(rows):
        by_repo[rows[iid]["repo"]].append(iid)
    picked, i = [], 0
    while len(picked) < n:
        progressed = False
        for repo in sorted(by_repo, key=lambda r: -len(by_repo[r])):
            if i < len(by_repo[repo]) and len(picked) < n:
                picked.append(by_repo[repo][i])
                progressed = True
        if not progressed:
            break
        i += 1
    return [rows[x] for x in picked[:n]]


PROMPT = """The report below is split into numbered sentences.

Identify the sentences that state VERIFIABLE FACTS about the bug. Cite them by their
number only. Do not quote the text.

"kind" is one of:
  trigger  - a condition under which the problem occurs
  actual   - what the code does now
  expected - what it should do instead
  mismatch - two sentences that contradict each other

Rules:
- Only cite sentence numbers that actually exist in the list.
- At most 4 facts. Fewer is better than invented ones.
- If nothing is verifiable, return an empty list.

Reply JSON only:
{{"claims": [{{"kind": "...", "sent_ids": [1, 2], "assertion": "<=25 words"}}]}}

SENTENCES:
{sents}"""


def call(cfg, prompt, timeout=150):
    url = cfg["LLM_BASE_URL"].rstrip("/") + cfg["LLM_API_PATH"]
    payload = {"model": cfg["LLM_MODEL"],
               "messages": [{"role": "user", "content": prompt}],
               "max_tokens": 600, "temperature": 0, "enable_thinking": False}
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cfg['LLM_API_KEY']}"}, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8")), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200], time.time() - t0
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}", time.time() - t0


def parse_claims(content):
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
            o = json.loads(c)
            if isinstance(o, dict) and "claims" in o:
                return o["claims"]
        except Exception:
            pass
    return None


def main():
    cfg = load_env()
    sample = build_sample()
    print(f"sample={len(sample)} model={cfg['LLM_MODEL']}\n")

    stats = collections.Counter()
    rows = []
    total_tok = 0

    for idx, r in enumerate(sample):
        sents = split_sentences(r["problem_statement"])
        listing = "\n".join(f"[{i}] {s}" for i, s in enumerate(sents, 1))
        prompt = PROMPT.format(sents=listing)

        st, body, dt = call(cfg, prompt)
        tries = 1
        while st == 429 and tries < 4:
            time.sleep(25)
            st, body, dt = call(cfg, prompt)
            tries += 1

        rec = {"instance_id": r["instance_id"], "http": st,
               "n_sent": len(sents), "attempts": tries}

        if st != 200 or not isinstance(body, dict):
            stats["call_fail"] += 1
            rec["error"] = str(body)[:150]
            print(f"[{idx+1:2d}] {r['instance_id'][:38]:40s} FAIL {st}")
            rows.append(rec)
            time.sleep(SLEEP)
            continue

        stats["call_ok"] += 1
        u = body.get("usage", {}) or {}
        tok = u.get("total_tokens") or 0
        total_tok += tok
        rec["tokens"] = tok

        content = body["choices"][0]["message"].get("content") or ""
        claims = parse_claims(content)
        if claims is None:
            stats["parse_fail"] += 1
            rec["claims"] = []
            print(f"[{idx+1:2d}] {r['instance_id'][:38]:40s} PARSE-FAIL tok={tok}")
            rows.append(rec)
            time.sleep(SLEEP)
            continue

        stats["parse_ok"] += 1
        kept, bad = [], []
        for c in claims:
            if not isinstance(c, dict):
                continue
            ids_ = c.get("sent_ids") or []
            valid = [x for x in ids_ if isinstance(x, int) and 1 <= x <= len(sents)]
            if valid and len(valid) == len(ids_):
                span = " ".join(sents[x - 1] for x in valid)
                kept.append({**c, "source_span": span})
                stats["claims_ok"] += 1
            else:
                bad.append(c)
                stats["bad_ids"] += 1
                stats["claims_total"] += 1
        stats["claims_total"] += len(kept)
        rec["claims"] = kept
        rec["bad"] = bad
        print(f"[{idx+1:2d}] {r['instance_id'][:38]:40s} claims={len(kept)} "
              f"bad_ids={len(bad)} tok={tok} {dt:.1f}s")
        rows.append(rec)
        time.sleep(SLEEP)

    print("\n== 汇总 ==")
    n = len(sample)
    print(f"调用成功       {stats['call_ok']}/{n}")
    print(f"JSON 可解析     {stats['parse_ok']}/{stats['call_ok']}")
    print(f"编号合法 claim  {stats['claims_ok']}")
    print(f"非法编号 claim  {stats['bad_ids']}")
    tot = stats["claims_total"]
    if tot:
        print(f"编号合法率      {stats['claims_ok']/tot:.1%}")
    print(f"平均每题有效    {stats['claims_ok']/max(stats['call_ok'],1):.2f}")
    print(f"总 tokens      {total_tok}")

    import os
    d = os.path.join("runs", "008-预研", time.strftime("%Y%m%dT%H%M-sentid"))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "sentid_probe.jsonl")
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")
    print(f"\n产物: {p}")


if __name__ == "__main__":
    main()
