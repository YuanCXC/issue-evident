"""Anonymous masked information and segregated historical oracle. Never execute any upstream code."""
from pathlib import Path
from collections import defaultdict,Counter
import json,hashlib,re,argparse
METHODS=('199','200','205','208','214D')
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(v):return json.dumps(v,separators=(',',':'),ensure_ascii=False,sort_keys=True)
def seal(f,b):
 p=Path(f)
 if p.exists():assert p.read_bytes()==b,p
 else:p.write_bytes(b)
def safe(f,h,allowed=None):
 b=Path(f).read_bytes();assert sha(b)==h;out={}
 for s in b.splitlines():
  m=re.search(br'"iid"\s*:\s*"([a-zA-Z0-9._-]+)"',s)
  if not m or allowed is not None and m[1].decode()not in allowed:continue
  z=json.loads(s);i=z['iid'];assert i==m[1].decode()and i not in out;out[i]=z
 assert len(out)==263
 return out
def project(intake,raw,cache):
 meta=json.loads((raw/'inputs.json').read_bytes());assert meta['commit']=='e136f62d289b4b92af3a233667f77d8f6e83e987'
 R=safe(intake/'reference.jsonl','2bc0e910813ca835160e89cf9aa8849f82ee7c0c2dd80d852ca8cda6d928ce23')
 H=safe(intake/'history.jsonl','42bf2406ada445de7309361a2a0004c68feb0906b473e6ef6a49991f665eb992')
 G=safe(intake/'score_only.jsonl','5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c')
 A=safe(raw/'archive.jsonl','8b09a9bb430f61d78a47f674e571e7070b7811a8aad373b14bae1f11a2ff901a',R)
 req=defaultdict(list);blobs={}
 for f,(_,h)in meta['blobs'].items():
  if not f.endswith('_requests.jsonl')or f.startswith('125'):continue
  assert re.fullmatch(r'[0-9A-Za-z_.-]+',f)
  b=(cache/f).read_bytes();assert hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()==h
  blobs[f]=h
  for no,s in enumerate(b.splitlines()):
   m=re.search(br'"iid"\s*:\s*"([a-zA-Z0-9._-]+)"',s)
   if not m or m[1].decode()not in R:continue
   y=json.loads(s);i=y['iid'];assert i==m[1].decode()
   if y['stage']!='final'or y['status']!='ok':continue
   q=y['prompt_sha256'];idx=[ord(t[-1])-65 for t in json.loads(y['text'])['locations']]
   req[i,q].append((f,no,y['request_id'],y['sent_at'],sha(y['text'].encode()),idx,y['prompt_tokens']+y['completion_tokens']))
 mask=[];hidden={};manifest=[];ids=set();stamps=set()
 for i,r in sorted(R.items()):
  g=set(G[i]['targets']);group={};base={a:(q,kh,idx)for a,q,kh,idx in H[i]['known']}
  for j,k in enumerate(METHODS):
   v=A[i]['arms'][k];q=v['h'];ordered=[sha(dump([i,*u]).encode())for u in v['keys']];sel=v['sel']
   assert len(sel)==len(set(sel))==10 and min(sel)>=0 and max(sel)<len(ordered)==len(set(ordered))
   assert (q,sha(dump(ordered).encode()),sel)==base[k]
   assert len(req[i,q])==1
   f,no,rid,sent,text,seq,token=req[i,q][0];assert seq==sel and token==v['t']
   ids.add(rid);stamps.add((f,no,rid,sent,text))
   sig=sha(('T29-mask:'+i+':'+q).encode())
   if sig not in group:
    visible=len(g&set(ordered));lo=max(0,10-len(ordered)+visible);hi=min(10,visible)
    group[sig]=dict(key=sig,mask=0,lo=lo,hi=hi)
    assert sig not in hidden
    hidden[sig]=[len(g&{ordered[x]for x in sel}),token]
    manifest.append(sha(dump([f,no,rid,sent,text,i,q]).encode()))
   group[sig]['mask']|=1<<j
  assert sum(v['mask']for v in group.values())==31
  mask.append(dict(iid=i,repo=i.split('__')[0],audit=r['split']=='audit',transfer=r['secondary']=='transfer',groups=sorted(group.values(),key=lambda w:w['key'])))
 assert len(hidden)==len(stamps)==len(set(manifest))==706
 stat=dict(task_slots=5*263,units=len(hidden),actual_rows=len(stamps),distinct_request_id=len(ids),witness=sha(dump(manifest).encode()),raw=blobs)
 seal('mask.json',(dump(mask)+'\n').encode());seal('answers.json',(dump(hidden)+'\n').encode());seal('provenance.json',(dump(stat)+'\n').encode())
 print(len(mask),len(hidden),len(stamps),len(ids))
if __name__=='__main__':
 import sys
 project(*map(Path,sys.argv[1:4]))
