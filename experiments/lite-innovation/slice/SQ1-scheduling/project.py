"""SQ1. Whitelisted timing metadata projection only; never decode answer fields."""
from pathlib import Path
import datetime as dt,hashlib,json,re,sys,decimal,collections
D=decimal.Decimal
def dig(b):return hashlib.sha256(b).hexdigest()
def take(f,s):
 b=f.read_bytes();assert dig(b)==s
 return b
def value(r,k):
 m=re.search(rb'(?:^\{|,)\s*"'+k.encode()+rb'"\s*:\s*("[a-zA-Z_0-9.\- :/+]{1,128}"|\d+(?:\.\d+)?|null|true|false)',r)
 assert m,k
 return json.loads(m[1],parse_float=D)
def micros(x):
 return 1000000*(86400*x.days+x.seconds)+x.microseconds
def main(root):
 assert __debug__
 cohort=json.loads(take(root/'terminal/origin/cohort.json','3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'))
 order=sorted([i for i,m in cohort.items()if m['split']=='discovery'],key=lambda i:dig(('b1rows/'+i).encode()))
 assert len(order)==177
 flags=take(root/'slice/RD1-public/observations.jl','9f5867f56e6da55fd50d6b34f6653d2fcc522b43517fcdc84e1a7b0e4912295d')
 selected={i:cohort[i]['repo']for i,r in zip(order,flags.splitlines(),strict=True) if value(r,'blocked')==0}
 assert len(selected)==171
 proj=sorted(set(selected.values()),key=lambda s:dig(('SQ1-group/'+s).encode()))
 assert len(proj)==12
 tree=json.loads((root/'retrieval/git-tree.json').read_bytes())
 assert tree['sha']=='e136f62d289b4b92af3a233667f77d8f6e83e987'and not tree['truncated']
 pins={x['path']:x['sha']for x in tree['tree']if x['type']=='blob'}
 assert dig(json.dumps(sorted(pins.items()),ensure_ascii=False,separators=(',',':')).encode())=='c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
 f='runs/s1-file-selection/045-curaloc-model-prompt/20261118-singlelist300/requests.jsonl'
 raw=(root/'retrieval/spool'/f).read_bytes()
 assert hashlib.sha1(b'blob %d\0'%len(raw)+raw).hexdigest()==pins[f]
 out=[];seen=set();last=None
 for line in raw.splitlines():
  # Read ID first. All other fields of blocked/non-dev rows are skipped.
  i=value(line,'iid')
  if i not in selected:continue
  begin=re.search(rb',\s*"text"\s*:',line)
  end=line.rfind(b'"finished_at"')
  assert begin and end>begin.start()
  a=line[:begin.start()];z=b'{'+line[end:]
  assert value(a,'status')=='ok' and value(a,'stage')=='files' and value(a,'attempt')==1
  assert i not in seen;seen.add(i)
  t=dt.datetime.fromisoformat(value(a,'sent_at'));v=dt.datetime.fromisoformat(value(z,'finished_at'))
  lag=micros(t-last)if last is not None else 0
  assert lag>=0 and v>t
  delta=micros(v-t);ms=D(1000)*value(z,'latency_s')
  assert ms==int(ms)and ms>0 and abs(int(ms)*1000-delta)<25000
  time=int(ms);tok=value(a,'input_estimate');assert type(tok)==int and tok>0
  out.append([proj.index(selected[i]),tok,time,lag,delta])
  last=v
 assert seen==set(selected)
 print(json.dumps(out,separators=(',',':')))
if __name__=='__main__':main(Path(sys.argv[1])if len(sys.argv)>1 else Path('../..'))
