"""Only selected metadata equality counts. No request content is parsed or exported."""
from collections import Counter,defaultdict
from pathlib import Path
import sys,re,hashlib,json
HERE=Path(__file__).resolve().parent
PIN='183191648c6b0c91a1767c533bac1eecf51ca07d'
SCOPE='60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7'
FIELDS=('request_id','status','prompt_sha256','tokens','request_config','model','temperature','max_tokens','response_id','request_sha256','prompt_hash')
def sha(x):return hashlib.sha256(x).hexdigest()
def run(p):
 scope=(HERE/'scope_ah.json').read_bytes()
 assert sha(scope)==SCOPE
 allowed=set(json.loads(scope));assert len(allowed)==177
 f=Path(p);n=f.stat().st_size
 assert n==284035
 h=hashlib.sha1(b'blob '+str(n).encode('ascii')+b'\0')
 with f.open('rb') as fp:
  while chunk:=fp.read(65536):h.update(chunk)
 assert h.hexdigest()==PIN
 counts=Counter();success=Counter();keys=defaultdict(set);fields=Counter()
 with f.open('rb') as fp:
  for line in fp:
   # Only the leading identifier is projected until the 177-item allowlist matches.
   m=re.match(br'^\s*\{\s*"iid"\s*:\s*"([A-Za-z0-9_\-]+)"',line)
   assert m is not None
   k=sha(b'AH|'+m[1])
   if k not in allowed:continue
   counts[k]+=1
   for key in FIELDS:
    fields[key]+=int(bool(re.search(br'"'+key.encode()+br'"\s*:',line)))
   if not re.search(br'"status"\s*:\s*"ok"',line):continue
   success[k]+=1
   m=re.findall(br'"request_id"\s*:\s*"([^"]+)"',line)
   assert len(m)==1
   keys[k].add(sha(m[0]))
 assert counts.keys()==allowed
 repeats=sum(len(keys[k])>=2 for k in allowed)
 assert max(counts.values())==1 and repeats==0
 out=dict(n=len(allowed),rows=sum(counts.values()),max_rows_per_question=max(counts.values()),
          successes=sum(success.values()),unique_archive_ids=len(set().union(*keys.values())),
          field_presence_count=dict(fields),possible_repeats_in_plan_archive=repeats,
          min_required_cases=8,eligible_to_compare=False)
 return out
if __name__=='__main__':
 if not __debug__ or len(sys.argv)<2:raise SystemExit('Use python -B inspect_AK.py <local-frozen-plan-file> [alias ...]')
 runs=[run(f) for f in sys.argv[1:]]
 assert all(r==runs[0] for r in runs)
 print(json.dumps(runs[0],sort_keys=True,indent=1))
