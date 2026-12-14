"""Frozen post-hoc adverse controls: bare quotes, standard tokenize, disabled metadata."""
from pathlib import Path
import sys,io,json,gzip,tokenize
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
import evaluate
from project_partial import *
IGN={tokenize.NL,tokenize.NEWLINE,tokenize.INDENT,tokenize.DEDENT,tokenize.COMMENT,tokenize.ENDMARKER}
def standard(seq,n):
 # Standard incremental lexical stream; conservative if any ambiguous lexical error.
 flags=[];unsafe=False;eof_string=False;complete=False
 try:
  for token in tokenize.generate_tokens(io.StringIO('\n'.join(seq)+'\n').readline):
   if token.end[0]<=n or token.type in IGN:continue
   if token.type==tokenize.ERRORTOKEN or tokenize.tok_name[token.type].startswith('FSTRING'):unsafe=True
   if token.type==tokenize.STRING:complete=True
   flags.append(token.type)
 except tokenize.TokenError as e:
  msg=e.args[0]
  if msg=='EOF in multi-line string':eof_string=True
  elif 'EOF in multi-line statement' not in msg:unsafe=True
 except (IndentationError,SyntaxError,ValueError):unsafe=True
 return not unsafe and not complete,not unsafe and eof_string and not flags
def add(c,fs,meta,preds):
 ty,lo,hi,mask=decode(meta)
 use=ty==b'P'
 if use:
  known=displayed(c);seq=[known.get(j,'') for j in range(lo,max(known)+1)]
  n,attrs,head=prefix(c,lo,seq,mask)
  allbare=not any('"' in x or "'" in x for x in seq)
  empty_string,empty_all=standard(seq,n)
 ans=[]
 for f,p in zip(fs,preds):
  doc=p[3];tok=p[2]
  literal=f[0] in ('message','diagnostic','literal')
  if use and doc<0 and literal and allbare:doc=0
  if use and tok<0 and (empty_all or (empty_string and literal)):tok=0
  ans.append(p+[doc,tok])
 return ans
def run(runs,atoms,root,out):
 base=atoms.read_bytes();before=(root/'partial.jsonl').read_bytes()
 assert sha(base)=='c5fddcfa7d8718fe4a73b1ac35fe878a74f452e86fc242af0f41b0c29b3aa812'
 assert sha(before)=='f7f52e230dbc26948a01594c7092066a2d8bd36bd563df553ff592b36137dca4'
 refs={x['id']:x for x in map(json.loads,base.splitlines())}
 masks={x['id']:x for x in map(json.loads,before.splitlines())}
 assert refs.keys()==masks.keys() and len(refs)==263
 for k,h in BLOBS.items():assert gid(runs/k)==h
 iids={r['iid'] for r in map(json.loads,open(runs/P214)) if sha(r['iid'].encode())[:16] in refs}
 assert len(iids)==263
 ix=load(runs/P200,('extra',),iids);a=load(runs/P214,('facts',),iids);adm=load(runs/P213,('reference','with_evidence'),iids)
 arms=VIEW+['doc_bare','tokenize']
 matrix=[]
 for i in sorted(iids):
  assert re.fullmatch('[a-zA-Z0-9_.-]+',i)
  key=sha(i.encode())[:16];m=masks[key];facts=a[i]['facts'];states=[];typ=[];mi=0
  packet=json.loads(gzip.decompress((runs/P194/(i+'.json.gz')).read_bytes()))
  assert packet['iid']==i
  lib=packet['library']+ix[i]['extra']
  for j in adm[i]['reference']+adm[i]['with_evidence']:
   if str(j) not in facts:continue
   fs=[tuple(f['fact']) for f in facts[str(j)]]
   bs=bytes.fromhex(m['meta'][mi]);mi+=1
   preds=m['pre'][len(states):len(states)+len(fs)]
   states.extend(add(lib[j],fs,bs,preds));typ.extend([bs[0:1].decode()]*len(fs))
  assert len(states)==len(m['pre']) and mi==len(m['meta'])
  matrix.append(dict(id=key,extra=[s[-2:] for s in states],ty=''.join(typ)))
 out.mkdir(parents=True,exist_ok=True)
 raw=''.join(map(line,matrix)).encode();(out/'extras.jsonl').write_bytes(raw)
 print('sealed',sha(raw),flush=True)
 compare(atoms,root,out)
def compare(atoms,root,out):
 refs={x['id']:x for x in map(json.loads,atoms.open())}
 masks={x['id']:x for x in map(json.loads,(root/'partial.jsonl').open())}
 matrix=list(map(json.loads,(out/'extras.jsonl').open()))
 arms=VIEW+['doc_bare','tokenize']
 assert len(matrix)==len(masks)==len(refs)==263
 log={}
 for drop in ('','X','XB'):
  trials=[]
  for z in matrix:
   r=refs[z['id']];m=masks[z['id']]
   assert len(m['pre'])==len(z['extra'])==len(z['ty'])==len(r['bits'])
   states=[v+w if t not in drop else [-1]*len(arms) for v,w,t in zip(m['pre'],z['extra'],z['ty'])]
   for idx,(p,b) in enumerate(zip(states,r['bits'])):
    assert all(v in (-1,b) for v in p),(r['id'],idx,p,b)
   trials.append(evaluate.trial(r,dict(m,pre=states),arms))
  o=log[drop or 'as_is']={}
  for scope in ('vector','queue'):
   o[scope]={}
   for g in ('discovery','audit','all'):
    sel=[t for t in trials if g=='all' or t['split']==g];tab=evaluate.report(sel,scope)
    print('drop',drop or '-',scope,g,'best:',tab['best'],[(m,tab['table'][m]['bytes'],tab['table'][m]['opened']) for m in ('dual','doc_bare','tokenize','negative')])
    for m,r in tab['table'].items():
     excess=[v['arms'][m][scope]['bytes']-sum(refs[v['id']]['bytes']) for v in sel]
     r.update(over_full=sum(v>0 for v in excess),excess_bytes=sum(max(v,0) for v in excess))
    o[scope][g]=tab
 (out/'pressure.json').write_text(json.dumps(log,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':
 if sys.argv[1]=='score':compare(*map(Path,sys.argv[2:]))
 else:run(*map(Path,sys.argv[1:]))
