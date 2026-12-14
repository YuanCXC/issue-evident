"""Byte-level relay from the immutable upstream card metadata and pre-fix source. No score, target import or patch access."""
from bench import *
import ast,tarfile,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
A=Path(os.environ.get('PREFX_CACHE','snapshots'))
SCOPE=json.loads(Path('scope_AE.json').read_text())
MAN=json.loads(Path('manifest_AE.json').read_text());SHA=json.loads(Path('source_hashes_AE.json').read_text())
assert SCOPE.keys()==MAN.keys()==SHA.keys()
CAT={'I1':('full','minus','bm25','rank'),'I2':('full','minus','bm25','rank','local')}
def sid(i,k):return digest(compact([i,*k]))
def get_source(i,need):
 if not need:return {}
 assert i in SCOPE and i not in SKIP and not is_prior(i)
 p=A/(i+'.tgz');assert filehash(p)==SHA[i]
 out={}
 with tarfile.open(p,'r:gz') as tf:
  for m in tf:
   if not m.isfile():continue
   folder,_,path=m.name.partition('/')
   if path not in need:continue
   assert folder.endswith('-'+MAN[i][1]) and not path.startswith('/') and '..' not in path.split('/') and path.endswith('.py')
   assert path not in out and m.size<=3000000
   text=tf.extractfile(m).read().decode('utf-8','replace')
   definitions=defaultdict(list)
   def visit(node,prefix=()):
    if isinstance(node,(ast.AsyncFunctionDef,ast.FunctionDef,ast.ClassDef)):
     prefix=(*prefix,node.name)
     if not isinstance(node,ast.ClassDef):definitions['.'.join(prefix)].append([node.lineno,node.end_lineno])
    for item in ast.iter_child_nodes(node):visit(item,prefix)
   visit(ast.parse(text));out[path]=(text.splitlines(),definitions)
   if out.keys()==need:break
 assert out.keys()==need
 return out
def gate(i,p,r,d):
 n=len(p['bound']);b=set(map(tuple,p['bound']));lib=p['library'][:r['cards']]
 assert n==r['bound']==len(b) and len(lib)==r['cards'] and len(p['library'])==r['cards']+len(d.add[i]['extra'])
 assert p['snapshot_id']==r['snapshot_id']==MAN[i][2] and p['iid']==r['iid']==i
 assert [list(x) for x in sorted(b)]==p['bound'] and b=={tuple(c['key']) for c in lib}
 donor=r['donor'];cards={(family,nm):c for family,names in CAT.items() for nm,c in r[family]['arms'].items() if c}
 for family,names in CAT.items():
  assert set(r[family]['arms'])==set(names)
  assert sum(bool(v) for v in r[family]['arms'].values()) in (0,len(names))
 if donor is None:
  assert not cards;return {},None
 slot=donor['slot'];k=tuple(donor['key']);card=lib[slot];idx=donor['bound_slot']
 assert 0<=slot<n and p['bound'][idx]==card['key']==donor['key'] and card['id']==donor['id']=='F'+str(idx+1)
 assert digest(card['text'])==donor['text_digest'] and d.m.count(card['text'])==card['tokens']==donor['tokens']
 assert 0<len(card['source_lines'])==donor['lines']<=8 and len(card['ranges'])==1
 assert sum(c['key']==card['key'] for c in lib)==1 and slot not in p['fallback'] and ('::'.join(k)+' ') not in p['plan_prompt']
 for o in p['options']:
  assert k not in set(map(tuple,o['roots']))
  for group in o['arms'].values():
   assert all(slot not in a for a in group.values())
 for plan in p['plans']:
  assert all(c is None or slot not in c['cards'] for c in plan['arms'].values())
 src=get_source(i,{c['key'][0] for c in cards.values()})
 ready={}
 for q,c in cards.items():
  new=tuple(c['key']);assert new not in b and c['id']==donor['id']
  path,name=new;lineset,definitions=src[path];assert definitions[name]==[c['span']]
  start,end=c['span'];last=min(start+7,end);assert c['ranges']==[[start,last]]
  indices=[t for t in range(start,last+1) if lineset[t-1].strip()]
  assert indices==c['source_lines'] and 0<len(indices)<=donor['lines']
  body='\n'.join(str(t)+': '+lineset[t-1] for t in indices)
  payload=c['id']+' '+path+'::'+name+'\n'+body+'\n\n'
  assert digest(payload)==c['text_digest'] and d.m.count(payload)==c['tokens']<=donor['tokens']
  restored={**c,'text':payload}
  revised=lib.copy();revised[slot]=restored
  assert len(revised)==len(lib) and {tuple(v['key']) for v in revised}==(b-{k})|{new}
  ready[q]=restored
 return ready,k
