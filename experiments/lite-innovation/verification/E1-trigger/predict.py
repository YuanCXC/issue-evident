"""Selection from anonymous spans; coordinates 1-based lines, 0-based UTF-8 columns."""
import json,hashlib,sys
from pathlib import Path as P
ARMS=('E1','independent','AST','untyped','text')
def j(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'),sort_keys=True)
def encode(rows):return ''.join(j(r)+'\n' for r in rows).encode()
def rank(v,hint):
 return (abs(v[0]-hint) if hint>0 else 0,max(v[2],v[6])-min(v[0],v[4]),tuple(v))
def choose(q):
 p,n=q['p'],q['n'];key=lambda v:rank(v,q['a'])
 pair=(min(p,key=key,default=[]),min(n,key=key,default=[]))
 joint=[(a,b) for a in p for b in n if a[:4]==b[:4] and a[4:]!=b[4:]]
 if joint:full=min(joint,key=lambda z:(key(z[0]),key(z[1])))
 else:full=(pair[0],[] if pair[0] else pair[1])
 assert len(joint)==q['h'][5]
 return [list(full),list(pair),[pair[0],[]],q['u'],q['l']]
def project(row):
 return {'id':row['id'],'out':[choose(q) for q in row['q']]}
def main(inp,out):
 data=encode(project(x) for x in map(json.loads,P(inp).read_bytes().splitlines()))
 P(out).write_bytes(data);print('predictions',hashlib.sha256(data).hexdigest())
if __name__=='__main__':main(*sys.argv[1:])
