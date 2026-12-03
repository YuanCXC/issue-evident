"""Run the gated paired Qwen comparison inside the confirmed token allowance."""
from __future__ import annotations

import argparse
import importlib.util
import json
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("s165p", ROOT / "scripts/2026-12-03-s3-impact-scope-preflight.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
S163, S162, S125, S140, S153, S155 = P.S163, P.S162, P.S125, P.S140, P.S153, P.S155
ARMS = ("name", "scenario")
WORKERS = 3
TOKENS_PER_MINUTE = 62000


def decode(text, packet, arm):
    try:
        raw = json.loads(text)
    except (ValueError, TypeError):
        return [], {"invalid_json":1}
    entries = raw.get("locations") if isinstance(raw,dict) else None
    if not isinstance(entries,list):
        return [], {"invalid_list":1}
    table = {c["id"]:[c["path"],c["qname"]] for c in packet["candidates"]}
    seen = set()
    kept, rejected = [], Counter()
    if len(entries)>10:
        rejected["above_limit"] = len(entries)-10
    for entry in entries[:10]:
        if type(entry) is int:
            key=table.get(entry)
        elif arm=="scenario" and isinstance(entry,str):
            key=table.get(packet["group_routes"].get(entry))
        else:
            key=None
        if key is None:
            rejected["invalid_reference"]+=1
        elif tuple(key) in seen:
            rejected["duplicate"]+=1
        else:
            kept.append({"key":key,"entry":entry})
            seen.add(tuple(key))
    return kept, dict(rejected)


class Gate:
    def __init__(self):
        self.changed = threading.Condition()
        self.tokens = deque()
        self.until = 0.0

    def reserve(self, tokens):
        with self.changed:
            while True:
                now = time.monotonic()
                while self.tokens and now-self.tokens[0][0]>=60:
                    self.tokens.popleft()
                if now < self.until:
                    self.changed.wait(min(60,self.until-now))
                elif self.tokens and sum(cost for _,cost in self.tokens)+tokens>TOKENS_PER_MINUTE:
                    self.changed.wait(max(0.2,self.tokens[0][0]+60-now))
                else:
                    self.tokens.append((now,tokens))
                    return

    def reject(self):
        with self.changed:
            self.until=max(self.until,time.monotonic()+60)
            self.changed.notify_all()


def charge(event):
    if event["status"]=="ok" and event["prompt_tokens"] is not None and event["completion_tokens"] is not None:
        return event["prompt_tokens"]+event["completion_tokens"]
    return event["reserved_tokens"]


class Client(S125.Client):
    def __init__(self,out):
        super().__init__(out)
        self.mutex=threading.Lock()
        self.gate=Gate()
        self.by_pair={(e["iid"],e["stage"]):e for e in self.events}
        assert len(self.by_pair)==len(self.events)
        self.spent=Counter()
        for event in self.events:
            self.spent[event["stage"]]+=charge(event)

    def once(self,iid,arm,prompt,estimate):
        digest=S162.S146.sha(prompt)
        pair=(iid,arm)
        with self.mutex:
            if pair in self.by_pair:
                event=self.by_pair[pair]
                assert event["prompt_sha256"]==digest
                return event
        reservation=estimate+P.MAX_OUTPUT
        self.gate.reserve(reservation)
        event={"iid":iid,"stage":arm,"request_id":f"{iid}:{arm}:1","prompt_sha256":digest,
               "reserved_tokens":reservation,"estimated_prompt_tokens":estimate,
               "sent_at":datetime.now(timezone.utc).isoformat()}
        with self.mutex:
            if self.spent[arm]+reservation>P.CAP:
                raise RuntimeError(f"{arm} cannot reserve the next call within the {P.CAP} token limit")
            self.spent[arm]+=reservation
            S140.append(self.out/"started.jsonl",event)
        started=time.monotonic()
        try:
            response=self.client.chat.completions.create(
                model=S125.MODEL,messages=[{"role":"system","content":P.SYSTEM},{"role":"user","content":prompt}],
                temperature=0.3,max_tokens=P.MAX_OUTPUT,response_format={"type":"json_object"},
                extra_body={"enable_thinking":False})
            choice=response.choices[0]
            event.update(status="ok",text=choice.message.content or "",finish_reason=choice.finish_reason,
                         prompt_tokens=getattr(response.usage,"prompt_tokens",None),
                         completion_tokens=getattr(response.usage,"completion_tokens",None))
        except S125.openai.APIStatusError as exc:
            event.update(status="http_error",http=exc.status_code)
        except S125.openai.APIError:
            event.update(status="outcome_unknown")
        event["latency_s"]=round(time.monotonic()-started,3)
        event["finished_at"]=datetime.now(timezone.utc).isoformat()
        with self.mutex:
            self.spent[arm]+=charge(event)-reservation
            S140.append(self.out/"requests.jsonl",event)
            self.by_pair[pair]=event
        if event.get("http")==429:
            print("HTTP 429. Rate gate pauses new calls for 60 seconds.",flush=True)
            self.gate.reject()
        if event.get("http") in {400,401,402,403,404}:
            raise RuntimeError(f"Qwen configuration or budget rejected with HTTP {event['http']}")
        return event


def run(preflight,out):
    ids=S162.jload(preflight/"sample.json")["ids"]
    prompts, f=S162.frozen_stage(preflight,"prompts",ids)
    gate=S162.jload(preflight/"score/freeze.json")
    assert gate["prompt_rows_sha256"]==f["rows_sha256"] and gate["passed"]
    assert gate["ceiling"]>195 and max(f["reserved_total"].values())<=P.CAP
    out.mkdir(parents=True,exist_ok=True)
    S153.freeze_file(out/"sample.json",{"ids":ids,"model":S125.MODEL,"output_cap":P.MAX_OUTPUT,
                     "temperature":0.3,"arms":list(ARMS),"prompt_rows_sha256":f["rows_sha256"],
                     "preflight_score_sha256":gate["score_rows_sha256"],"token_cap":P.CAP,
                     "max_workers":WORKERS,"tokens_per_minute":TOKENS_PER_MINUTE,
                     "runner_sha256":S153.text_hash(Path(__file__))})
    path=out/"responses/rows.jsonl"
    path.parent.mkdir(exist_ok=True)
    done=S153.clean_stage(path,ids)
    client=Client(out)
    started=time.monotonic()

    def pair(index,iid):
        file=S163.artifact(preflight,"prompts",iid)
        assert S155.digest(file)==prompts[iid]["packet_sha256"],iid
        p=S163.load_packet(file)
        assert p["estimates"]==prompts[iid]["estimates"]
        order=ARMS if index%2 else ARMS[::-1]
        row={"iid":iid,"groups":p["groups_shown"],"order":order,"arms":{}}
        for arm in order:
            event=client.once(iid,arm,p["prompts"][arm],p["estimates"][arm])
            kept,rejected=decode(event.get("text",""),p,arm)
            row["arms"][arm]={"kept":kept,"rejected":rejected,"status":event["status"],
                              "finish_reason":event.get("finish_reason"),"request_id":event["request_id"],
                              "prompt_tokens":event.get("prompt_tokens"),"completion_tokens":event.get("completion_tokens")}
        return row

    pool=ThreadPoolExecutor(max_workers=WORKERS)
    try:
        jobs=[pool.submit(pair,n,iid) for n,iid in enumerate(ids,1) if iid not in done]
        for n,future in enumerate(as_completed(jobs),len(done)+1):
            row=future.result()
            S140.append(path,row)
            S153.progress("pairs",n,len(ids),row["iid"],started)
    finally:
        pool.shutdown(wait=True,cancel_futures=True)
        client.close()
    assert set(S153.indexed(path))==set(ids) and set(client.by_pair)=={(i,a) for i in ids for a in ARMS}
    S153.freeze_file(path.with_name("freeze.json"),{"tasks":len(ids),"rows_sha256":S153.text_hash(path),
                       "requests":len(client.by_pair),"requests_sha256":S153.text_hash(out/"requests.jsonl")})


def score(preflight,out):
    ids=S162.jload(out/"sample.json")["ids"]
    replies, f=S162.frozen_stage(out,"responses",ids)
    assert S153.text_hash(out/"requests.jsonl")==f["requests_sha256"]
    gate=S162.jload(preflight/"score/freeze.json")
    baseline_path=preflight/"score/rows.jsonl"
    assert S153.text_hash(baseline_path)==gate["score_rows_sha256"]
    baseline=S153.indexed(baseline_path)
    path=out/"rows.jsonl"
    done=S153.clean_stage(path,ids)
    for iid in ids:
        if iid in done:
            continue
        ref=baseline[iid]
        targets=set(map(tuple,ref["target_window"]))
        old=set(map(tuple,ref["125_hits"]))
        raw=replies[iid]
        hits={}
        row={"iid":iid,"groups":raw["groups"],"target_window":len(targets),"arms":{}}
        for arm in ARMS:
            a=raw["arms"][arm]
            hits[arm]={tuple(k["key"]) for k in a["kept"]}&targets
            hints=set(map(tuple,ref["reachable_targets"]))
            assert hits[arm]<=hints
            row["arms"][arm]={**a,"hits":sorted(hits[arm]),"gains_vs_125":sorted(hits[arm]-old),
                              "losses_vs_125":sorted(old-hits[arm])}
        row["scenario_gains"]=sorted(hits["scenario"]-hits["name"])
        row["scenario_losses"]=sorted(hits["name"]-hits["scenario"])
        S140.append(path,row)
    rows=S153.indexed(path)
    variants={}
    for arm in ARMS:
        records=[r["arms"][arm] for r in rows.values()]
        total=sum((r["prompt_tokens"] or 0)+(r["completion_tokens"] or 0) for r in records)
        variants[arm]={metric:sum(len(r[metric]) for r in records) for metric in ("hits","gains_vs_125","losses_vs_125","kept")}
        with_groups=[r["arms"][arm] for r in rows.values() if r["groups"]]
        variants[arm].update(prompt_tokens=sum(r["prompt_tokens"] or 0 for r in records),
                             completion_tokens=sum(r["completion_tokens"] or 0 for r in records),
                             total_tokens=total,within_cap=total<=P.CAP,
                             status=dict(Counter(r["status"] for r in records)),
                             truncated=sum(r["finish_reason"]=="length" for r in records),
                             group_case_hits=sum(len(r["hits"]) for r in with_groups),
                             group_outputs=sum(isinstance(k["entry"],str) for r in records for k in r["kept"]),
                             group_hits=sum(isinstance(k["entry"],str) and k["key"] in r["hits"] for r in records for k in r["kept"]))
    gains=sum(len(r["scenario_gains"]) for r in rows.values())
    losses=sum(len(r["scenario_losses"]) for r in rows.values())
    summary={"tasks":len(rows),"targets":gate["target_window"],"125_hits":gate["125_hits"],"token_cap":P.CAP,
             "requests":f["requests"],"issue_executions":0,"arms":variants,"gains":gains,"losses":losses,
             "cases_with_groups":sum(bool(r["groups"]) for r in rows.values()),
             "group_case_gains":sum(len(r["scenario_gains"]) for r in rows.values() if r["groups"]),
             "group_case_losses":sum(len(r["scenario_losses"]) for r in rows.values() if r["groups"]),
             "passed":gains>losses and variants["scenario"]["hits"]>195 and all(v["within_cap"] for v in variants.values()),
             "rows_sha256":S153.text_hash(path)}
    S153.freeze_file(out/"summary.json",summary)
    print(json.dumps(summary,indent=2),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=("run","score","all"))
    p.add_argument("--preflight",required=True,type=Path)
    p.add_argument("--outdir",required=True,type=Path)
    args=p.parse_args()
    S162.memguard.watch()
    if args.stage in {"run","all"}:
        run(args.preflight,args.outdir)
    if args.stage in {"score","all"}:
        score(args.preflight,args.outdir)


if __name__=="__main__":
    main()
