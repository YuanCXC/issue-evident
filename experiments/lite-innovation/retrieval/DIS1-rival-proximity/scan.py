"""DIS1: project only term IDs, counts and proximity. No target imports or execution."""
from pathlib import Path
import concurrent.futures,keyword,warnings,math,re,sys,io,tokenize,itertools
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify import solve
from inputs import cases,tree,lineok,GUARD,BAD,HIDE,js
warnings.filterwarnings('ignore',category=SyntaxWarning)
STOP=set(keyword.kwlist)|set('the and that this now more than before not you are for our then new was have should had such same after like would will does but with out can from contains all into most let here use get set got find occurs may code import print def class true false raise self none return pass try while except elif else when which has isinstance any method type name index value values other example only object python line example data one file'.split())
IDENT=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]{2,80}')

def usable(t):return t not in STOP and not BAD.match(t) and not GUARD.search(t) and not HIDE.search(t)
def qterms(text):
 index={};pairs=set();truncated=False
 for line in text.splitlines():
  if not lineok(line):continue
  found=set()
  for k in re.findall(r'(?<!\w)[a-z_][a-z_0-9]{2,}(?!\w)',line.lower(),re.ASCII):
   if not usable(k):continue
   if k not in index and len(index)>=80:truncated=True;continue
   found.add(index.setdefault(k,len(index)))
  pairs.update(x*80+y for x,y in itertools.combinations(sorted(found),2))
 return index,sorted(pairs),truncated
def project(source,index):
 # Strip unsafe lines from the projection, not from the tokenizer input.
 hidden={i for i,line in enumerate(source.split('\n'),1)if not lineok(line)}
 tf=Counter();local=set();length=0;byline={}
 for o,t,(i,_),_,_ in tokenize.generate_tokens(io.StringIO(source).readline):
  if o!=tokenize.NAME or i in hidden or len(t)<3 or not t.isascii()or keyword.iskeyword(t):continue
  k=t.lower()
  if k in STOP:continue
  length+=1
  if k in index:
   w=index[k];tf[w]+=1;byline.setdefault(i,set()).add(w)
 for i,g in byline.items():
  for d in (0,1,2):
   if i+d not in byline:continue
   for a in g:
    for b in byline[i+d]:
     if a!=b:local.add(80*min(a,b)+max(a,b))
 return [length,sorted(tf.items()),sorted(local)]
def run(arg):
 row,text,files,meta,path=arg
 if row['guard']:return row
 index,pairs,cut=qterms(text)
 stats=Counter();fs=[[0,[],[]]for p in files]
 for f,src in tree(files,meta,path,stats):
  try:fs[f]=project(src,index)
  except (ValueError,RecursionError,tokenize.TokenError,SyntaxError,UnicodeError,OverflowError):
   stats['token_skips']+=1;continue
  stats['tokenized']+=1
 row.update(qsize=len(index),pairs=pairs,cut=int(cut),files=fs,stats=dict(sorted(stats.items())))
 row['decisions']=solve(row)[0]
 return row
if __name__=='__main__':
 assert __debug__ and sys.version_info[:2]==(3,12)
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for row in pool.map(run,cases(Path(sys.argv[1]).resolve())):print(js(row),flush=True)
