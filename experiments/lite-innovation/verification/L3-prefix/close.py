"""Post-hoc independent reimplementation of the ordinary auto-closing pressure check."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from project_partial import *
import evaluate
def close(c,buf,fs,states):
 ty,lo,hi,mask=decode(buf)
 if ty!=b'P':return [[v[2]]*3 for v in states],False
 rows=displayed(c);seq=[rows.get(j,'') for j in range(lo,max(rows)+1)]
 cut,_,_=prefix(c,lo,seq,mask)
 s='\n'.join(seq)+'\n';tail='\n'.join(seq[cut:])
 now=None
 try:
  list(tokenize.generate_tokens(io.StringIO(s).readline))
 except tokenize.TokenError as e:
  if e.args[0]=='EOF in multi-line string':
   j,k=e.args[1];before=seq[j-1][:k-1];op=seq[j-1][k-1:]
   if op[0:1] in ('r','R','u','U'):op=op[1:]
   if not before.strip() and j>cut and not ''.join(seq[cut:j-1]).strip() and op[:3] in ('"'*3,"'"*3):
    wrap=bool(s[0].isspace())
    try:
     t=ast.parse(('if 1:\n' if wrap else '')+s+op[:3]+'\n')
     v=t.body[0].body if wrap else t.body
     if len(v)==1 and isinstance(v[0],func):
      fn=ast.increment_lineno(v[0],lo-1-int(wrap))
      now=scan({c['key'][1].replace('.<locals>.','.'): [fn]},c)
    except (SyntaxError,ValueError,RecursionError,AttributeError):pass
 except (SyntaxError,IndentationError,ValueError):pass
 out=[]
 for f,v in zip(fs,states):
  p=v[2]
  if now and p<0:p=int(bool(verify(now,tuple(f))))
  def val(txt):
   return 0 if p<0 and f[0] in ('literal','diagnostic','message') and "'" not in txt and '"' not in txt else p
  out.append([p,val(s),val(tail)])
 return out,now is not None
def main(runs,src,out):
 masks={x['id']:x for x in map(json.loads,(src/'partial.jsonl').open())}
 refs={x['id']:x for x in map(json.loads,(src/'atoms.jsonl').open())}
 assert len(masks)==263 and set(refs)==set(masks)
 for p,h in BLOBS.items():assert gid(runs/p)==h
 ids={x['iid'] for x in map(json.loads,(runs/P214).open()) if sha(x['iid'].encode())[:16] in refs}
 ix=load(runs/P200,('extra',),ids);a=load(runs/P214,('facts',),ids);adm=load(runs/P213,('reference','with_evidence'),ids)
 controls=[];count=0
 for iid in sorted(ids):
  assert re.fullmatch('[a-zA-Z0-9_.-]+',iid)
  key=sha(iid.encode())[:16];m=masks[key];states=[];idx=0
  lib=json.loads(gzip.decompress((runs/P194/(iid+'.json.gz')).read_bytes()))['library']+ix[iid]['extra']
  for j in adm[iid]['reference']+adm[iid]['with_evidence']:
   if str(j) not in a[iid]['facts']:continue
   fs=[r['fact'] for r in a[iid]['facts'][str(j)]]
   meta=bytes.fromhex(m['meta'][idx]);idx+=1
   L,n=close(lib[j],meta,fs,m['pre'][len(states):len(states)+len(fs)])
   count+=n;states.extend(L)
  controls.append(dict(id=key,meta=m['meta'],pre=states))
 traces=[evaluate.trial(refs[c['id']],c,['auto','with_bare','with_tail']) for c in controls]
 d={'closed':count}
 for g in ('discovery','audit','all'):
  d[g]={}
  for mode in ('vector','queue'):
   sel=[t for t in traces if g=='all' or t['split']==g]
   d[g][mode]={m:{k:sum((len(t['arms'][m][mode]['files']) if k=='files' else t['arms'][m][mode]['bytes'] if k=='bytes' else t['arms'][m]['resolved']) for t in sel) for k in ('bytes','files','resolved')} for m in ['auto','with_bare','with_tail']}
 print(d);out.write_text(json.dumps(d,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
