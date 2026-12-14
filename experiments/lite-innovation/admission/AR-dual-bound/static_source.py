from common import *
import ast,tarfile,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
warnings.filterwarnings('ignore',category=DeprecationWarning)
PRE=Path(os.environ.get('PREFX_CACHE','snapshots'))
M=json.loads(Path('snapshots.json').read_text());assert M.keys()==SCOPE
F=(ast.FunctionDef,ast.AsyncFunctionDef)
def safe(p):
 return p.endswith('.py') and not re.search(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)',p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def files(i,p,required):
 commit,snap,H=M[kh(i)];assert snap==p['snapshot_id']
 q=PRE/(i+'.tgz');assert filehash(q)==H
 done=set()
 with tarfile.open(q,'r:gz') as z:
  for member in z:
   root,_,path=member.name.partition('/')
   if path not in required or not member.isfile() or member.size>3000000:continue
   assert safe(path) and root.endswith('-'+commit) and path not in done and not path.startswith('/') and '..' not in path.split('/')
   done.add(path);yield path,z.extractfile(member).read()
   if done==required:break
def all_functions(src):
 db=defaultdict(list)
 def visit(node,key=()):
  if isinstance(node,(*F,ast.ClassDef)):
   key=(*key,node.name)
   if isinstance(node,F):db['.'.join(key)].append(node)
  for sub in ast.iter_child_nodes(node):visit(sub,key)
 visit(ast.parse(src));return db
