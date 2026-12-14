"""Reopen pre-fix production source and check all selected directional offers at matched visible AST expressions."""
from extract import *
from verify_AI import load
def main():
 R,C=load();d=Reader();cnt=Counter()
 for i in sorted(d.ref):
  r=R[kh(i)]
  if not r['draw']:continue
  p=d.packet(i);j=r['draw']['full']['j'];anchors={idx:n for n,idx in enumerate(p['table'][:len(p['fallback'])])}
  groups=defaultdict(set)
  for idx in [*anchors,j]:
   path=p['keys'][idx][0]
   if safe(path):groups[path].add(idx)
  ref={};pro={}
  for path,b in files(i,p,set(groups)):
   try:
    text=b.decode('utf-8');source=text.splitlines()
    if any(c in text for c in ("\v","\f","\x1c","\x1d","\x1e","\x85","\u2028","\u2029")):continue
    db=all_functions(text)
   except (SyntaxError,UnicodeError,ValueError,RecursionError):continue
   for idx in groups[path]:
    c=p['lib'][idx];nums={a for a,v in lines(c)};qname=c['key'][1]
    if not nums or not all(0<ln<=len(source) and source[ln-1]==v for ln,v in lines(c)):continue
    found=[fn for fn in db.get(qname,[]) if any(fn.lineno<=n<=fn.end_lineno for n in nums)]
    if len(found)!=1:continue
    sites=signatures(found[0],nums)
    if idx==j:pro[idx]=sites
    else:ref[anchors[idx]]=sites
  result=pair_data(ref,pro,p['issue'])[j]
  projected=next(c[-1] for c in C[r['id']]['candidates'] if c[0]==j)
  assert sorted(result)==sorted(map(tuple,projected))
  positive=[e for e in result if e[4]>0 and e[5]==0]
  assert positive
  cnt['confirmed_active']+=1;cnt['confirmed_pairs']+=len(positive)
 assert cnt['confirmed_active']==82
 Path('results/sourcecheck.json').write_text(json.dumps(dict(cnt),sort_keys=True,indent=1)+'\n')
 print(dict(cnt))
if __name__=='__main__':main()
