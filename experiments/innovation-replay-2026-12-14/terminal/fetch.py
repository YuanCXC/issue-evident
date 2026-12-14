"""Download only pinned, plain-data replay inputs. No code is taken from the remote."""
import urllib.request as ur
import time,pathlib,sys, concurrent.futures,hashlib, json
ROOT=pathlib.Path(__file__).resolve().parent
SHA="7674e774490021bcc6aea71b467d92a869484ae2"
BASE=f"https://raw.githubusercontent.com/YuanCXC/issue-evident/{SHA}/runs/s3-function-locator/"
URLS={"rows.jsonl":"219-joint-selection/20261213-replay/rows.jsonl",
      "gold.jsonl":"159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl",
      "plan.jsonl":"200-s3-evidence-queries/20261207-executable-checks/plan.jsonl",
      "cards.jsonl":"221-definition-lines/20261213-corrected/rows.jsonl",
      
      "term.jsonl":"214-s3-issue-fact-priority/20261208-frozen-exchange/terminal/scored.jsonl",
      "pre.jsonl":"125-multiquery-rerank/20261126-candidates/candidates.jsonl"}
def get(k):
 f=ROOT/'data'/k
 f.parent.mkdir(parents=True,exist_ok=True)
 if not f.exists():
  for z in range(3):
   try:
    b=ur.urlopen(BASE+URLS[k],timeout=40).read()
    assert len(b.splitlines())==299
    for line in b.splitlines(): json.loads(line)
    f.write_bytes(b)
    break
   except Exception as e: print(k,e,flush=True);time.sleep(z+1)
 b=f.read_bytes()
 print('ok', k,len(b),flush=True)
 return (k,{"sha256":hashlib.sha256(b).hexdigest(),"url":BASE+URLS[k]})
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(4) as p:
  out=dict(p.map(get,URLS))
 expected=ROOT/'inputs.json'
 if expected.exists(): assert out==json.loads(expected.read_bytes()),'input sha mismatch'
 else: expected.write_text(json.dumps(out,indent=2))
