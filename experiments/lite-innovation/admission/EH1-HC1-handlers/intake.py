"""EH1: offline feasibility on a previously pinned Lite cache; never loads project modules."""
import ast, concurrent.futures, gzip, hashlib, io, json, re, sys, tarfile
from collections import Counter,defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parent
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
SCOPE='7a7c7a6cdc1cc4553f2963d84e4c1f1cdf503d021c77f9e9d39c10302790f03e'
IOHASH='d36c265a834a6ebbacef5e92d50f278687334497e039a70ce85cd2824c5dce96'
RDHASH='9f5867f56e6da55fd50d6b34f6653d2fcc522b43517fcdc84e1a7b0e4912295d'
NAMES=set('ValueError TypeError IndexError KeyError LookupError AttributeError RuntimeError NotImplementedError ArithmeticError ZeroDivisionError AssertionError StopIteration UnboundLocalError NameError RecursionError'.split())
TYPES=re.compile(r'\b(?:'+'|'.join(sorted(NAMES))+r')\b')
PROTECT=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?|rce|xxe|xss|unsafe|privilege|spoofing|directory.traversal|sandbox.escape|arbitrary.code|malware|headers?.smuggling|secret|ssh|tamper\w*|cors|captcha|ransomware|unauthori\w+|permission[s]?|hijack\w*|penetration|forgery|insecure|spoof\w*)\b')
BANNED=re.compile(r'(?i)^(?:__|.*(?:authenticat|password|vulnerab|credential|security|injection|crypto|secret|signing|sqli|xss|session|token|backdoor|malicious|exploit|encrypt|decrypt|hack|bypass))')
BEHAVIOR={
 'catch':r'catch(?:es|ing)?|caught|handl(?:es|ed|ing|e)|trap(?:s|ped|ping)?|intercept(?:s|ed|ing)?',
 'swallow':r'ignor(?:e|es|ed|ing)|swallow(?:s|ed|ing)?|suppress(?:es|ed|ing)?|silenc(?:e|es|ed|ing)|mask(?:s|ed|ing)?',
 'reraise':r're-?rais(?:e|es|ed|ing)|re-?thr(?:ow|ows|own|owing|ew)|propagat(?:e|es|ed|ing)',
 'wrap':r'(?:re-?)?wrap(?:s|ping|ped)?|translat(?:e|es|ed|ing)|convert(?:s|ing|ed)?',
 'fallback':r'fall(?:s|ing)?[ -]?back|fell back|continu(?:es|ed|ing|e)|returns?|returned',
 'uncaught':r'uncaught|unhandled|escap(?:e|es|ed|ing)|leak(?:s|ed|ing)?',
 'code':r'except|except\*'
}
PAT={k:re.compile(r'\b(?:'+v+r')\b',re.I) for k,v in BEHAVIOR.items()}
FILTER=re.compile(r"\b(?:would|could|should|must|might|maybe|consider|propos\w*|expected|expect|fix|suggest\w*|prefer\w*|want|instead|desired|need|please|if|when|how|why|not|never|no|cannot|don't|doesn't|didn't|isn't|wasn't|can't|may|avoid|example|try|testing|example|supposed)\b|[?]|n['’]t\b",re.I)
CHAIN=re.compile(r'(?:During handling of the above exception, another exception occurred:|The above exception was the direct cause of the following exception:)',re.I)
TAIL=re.compile(r'^\s*([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*):(?:[ \t]|$)',re.M)
VERB=re.compile(r'\b(?:is|are|was|were|gets?|has|had|got|being|currently|actually|now|observed|unexpectedly|always|sometimes|already|also|it|this|that|will|silently|but|the|we|i)\b',re.I)
def signals(text):
 # Lower layer intentionally overinclusive. Even expectations and code are allowed there.
 names=set(TYPES.findall(text))
 broad=set(k for k,v in PAT.items()if v.search(text))
 if CHAIN.search(text):broad.add('chain')
 if not names:return names,set(),set(),[]
 near=set();ev=set()
 for ln in re.split(r'(?:\r?\n|;|\.\s+)',text):
  if not TYPES.search(ln):continue
  for m in TYPES.finditer(ln):
   n=m[0]
   for role,rx in PAT.items():
    for v in rx.finditer(ln):
     start,end=sorted((m.start(),v.start()))
     if len(re.findall(r'\b\w+\b',ln[start:end]))>6:continue
     near.add((n,role))
     if role=='code' or FILTER.search(ln) or len(ln)>320 or not VERB.search(ln):continue
     if len([q for q in TYPES.findall(ln)])!=1:continue
     if re.search(r'(^\s*(?:>>>|\.\.\.|In ?\[|#|E\s+|File |\w*Error:)|[=(){}]|:\s*$|\b(?:raise[sd]?|except|traceback|def)\b)',ln,re.I):continue
     if re.search(r'\b(?:a|an|the)?\s*(?:error|exception|failure)\s+message\b',ln,re.I):continue
     # Only a grammatical handling predicate, not infinitive or imperative.
     verb=v[0].lower()
     if verb in ('catch','handle','trap','ignore','swallow','suppress','mask','wrap','convert','translate','continue','return','propagate','raise','fall back','fallback','handling','intercept'):continue
     if role=='fallback' and verb in ('returns','returned'):continue
     if role=='wrap':continue  # a named destination is required via the chain below
     if role=='reraise' and verb.startswith('propagat'):continue
     if role in ('swallow','catch','uncaught','reraise','fallback'):ev.add((n,role,''))
 for link in CHAIN.finditer(text):
  before,after=text[:link.start()].rstrip(),text[link.end():].lstrip()
  src=TAIL.match(before.splitlines()[-1]if before else'')
  if src and src[1]in NAMES and after.startswith('Traceback (most recent call last):'):
   dst=next((v[1] for v in TAIL.finditer(after)if v[1] in NAMES),None)
   if dst and dst!=src[1]:
    near.add((src[1],'chain'))
    if link[0].lower().startswith('the above'):ev.add((src[1],'wrap',dst))
    else:ev.add((src[1],'catch','')) # no causal rethrow inferred
 # Intrinsically ambiguous or incompatible statements cannot count as directional evidence.
 solid=[]
 for n in sorted(names):
  aa={(r,t)for z,r,t in ev if z==n}
  if len(aa)==1:
   r,t=next(iter(aa));solid.append((n,r,t))
 return names,broad,near,solid
def load(i):
 path=b.P+i+'.json.gz';data=json.loads(gzip.decompress(b.blob(b.ROOT/path,b.PINS[path])))
 assert data['iid']==i and data['snapshot_id']==b.CASES[i]['snapshot_id']and b.CASES[i]['split']=='discovery'
 return data
def issue(x):return json.loads(x['terminal_prefix'].split('\n',1)[1])['issue']
def setup(home):
 global b
 assert __debug__ and sys.version_info[:2]==(3,12) and digest(HERE/'PLAN.md')==SCOPE
 rcdir=home/'static-contracts/RC1-public'
 assert digest(rcdir/'io_ds.py')==IOHASH
 sys.path.insert(0,str(rcdir))
 import io_ds as b
 p=home/'admission-ai/cache'
 b.ROOT=p;b.ARCH=home/'retrieval/downstream'
 cases,b.PINS=b.provenance(home/'terminal/origin/cohort.json',home/'retrieval/git-tree.json')
 b.CASES={i:v for i,v in cases.items()if v['split']=='discovery'}
 order=b.cohort_order(b.CASES)
 old=[json.loads(ln)for ln in b.check(home/'slice/RD1-public/observations.jl',RDHASH).splitlines()]
 assert len(order)==len(old)==177 and sum(t['blocked']for t in old)==6
 assert all(t['g']==b.root_group(b.CASES,i)for i,t in zip(order,old))
 work=[];valid={}
 for j,(i,x)in enumerate(zip(order,old)):
  row=dict(k=j,g=x['g'],guard='rd1' if x['blocked']else'')
  if not row['guard']:
   text=issue(load(i))
   if PROTECT.search(text):row['guard']='extra'
   else:
    valid[i]=b.CASES[i]
    names,wide,near,solid=signals(text)
    row.update(types=len(names),wide=sorted(wide),near=sorted(r for n,r in near),strict=[r for n,r,d in solid])
  work.append((i,row))
 b.Q=b.table(b.check(home/'admission-next2/results/Q.jsonl',b.QHASH),valid,lambda x:x['arms']['no_missing'])
 b.ORIG=b.table(b.blob(p/b.D,b.PINS[b.D]),valid,lambda x:{k:x['arms']['D'][k]for k in ('table','estimate','sha256')})
 b.EXTRA=b.table(b.blob(p/b.E,b.PINS[b.E]),valid,lambda x:x['extra'])
 b.IFACE=json.loads(b.blob(p/b.INT,b.PINS[b.INT]))
 b.HEADER='<|im_start|>system\n'+b.IFACE['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
 b.END='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
 sys.path.insert(0,str((p/'deps').resolve()))
 import tokenizers
 assert tokenizers.__version__=='0.22.1'
 b.check(p/'tokenizer.json',b.THASH);b.TOK=tokenizers.Tokenizer.from_file(str(p/'tokenizer.json'))
 for i,row in work:
  if not row['guard']:row['slots']=len(b.Q[i]['swaps'])
 return work
def counts(work):
 rows=[r for i,r in work if not r['guard']]
 def metric(key):
  z=[r for r in rows if r[key]]
  return [len(z),len(set(x['g']for x in z)),sum(r['slots']==2 for r in z)]
 return dict(hist=Counter(r['guard'] for i,r in work),n=len(rows),double=sum(r['slots']==2 for r in rows),gates={k:metric(k)for k in ('types','wide','near','strict')},wide=Counter(x for r in rows for x in r['wide']),near=Counter(x for r in rows for x in r['near']),strict=Counter(x for r in rows for x in r['strict']))
if __name__=='__main__':
 print(json.dumps(counts(setup(Path(sys.argv[1]).resolve())),sort_keys=True))
