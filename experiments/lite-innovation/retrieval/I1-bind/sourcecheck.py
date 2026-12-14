"""Verify source spans, canonical card bytes and tokenizer counts separately, without labels."""
from pathlib import Path
import sys,json,hashlib,ast,tarfile,warnings
from tokenizers import Tokenizer
from collections import Counter
warnings.filterwarnings('ignore',category=SyntaxWarning)
def sha(b):return hashlib.sha256(b).hexdigest()
def check(A,T):
 assert sha(T.read_bytes())=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
 meter=Tokenizer.from_file(str(T));counts=Counter()
 assert json.load(open('sealed.json'))['digest']==sha(Path('decisions.jl').read_bytes())
 for r in map(json.loads,open('decisions.jl')):
  lookup={}
  for m in ('I1','I2'):
   for c in r[m]['arms'].values():
    if c:lookup[tuple(c['key'])]=c;counts[m]+=1
  if not lookup:continue
  counts['issues']+=1;ps={k[0] for k in lookup}
  with tarfile.open(A/(r['iid']+'.tgz'),'r:gz') as z:
   for o in z:
    p=o.name.partition('/')[2]
    if p not in ps or not o.isfile():continue
    b=z.extractfile(o).read().decode('utf-8','replace');lines=b.splitlines()
    tree=ast.parse(b);nodes={(x.name,x.lineno,x.end_lineno) for x in ast.walk(tree) if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef))}
    for a,q in list(lookup):
     if a!=p:continue
     c=lookup.pop((a,q));l,h=c['span'];assert (q.rsplit('.',1)[-1],l,h) in nodes
     ns=[j for j in range(l,min(l+7,h)+1) if lines[j-1].strip()];assert ns==c['source_lines']
     txt=c['id']+' '+p+'::'+q+'\n'+'\n'.join(str(n)+': '+lines[n-1] for n in ns)+'\n\n'
     assert sha(txt.encode())==c['text_digest'] and len(meter.encode(txt,add_special_tokens=False).ids)==c['tokens']
     counts['unique_cards']+=1
    if not lookup:break
  assert not lookup
 return dict(counts)
if __name__=='__main__':print(json.dumps(check(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
