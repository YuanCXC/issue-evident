"""Static grammar examples, never evaluated or imported as Python programs."""
import ast,hashlib,re,sys,types
from pathlib import Path
root=Path(__file__).resolve().parent
eh=Path(sys.argv[1]).resolve()
assert hashlib.sha256((eh/'scan.py').read_bytes()).hexdigest()=='420acdd70ff64fa91355219e2fd0b2fbcaf8e2bcda1470de8cf1b61978e558b2'
sys.path[:0]=[str(root),str(eh)]
import collect,scan
collect.s=scan
collect.b=types.SimpleNamespace(RX=re.compile(r'[A-Za-z_]\w*',re.ASCII))
def inspect(content,shown=(1,)):
 text='def func(query, other):\n'+content
 f=ast.parse(text).body[0]
 return collect.features(f,text.splitlines(),set(shown),{'query'})
a=inspect('    return query[0]')
assert a=={'formal','pending','text','read','anyarg','full'}
assert inspect('    return query[0]',(1,2))=={'formal'}
assert inspect('    return query')=={'formal','pending','text','read'}
assert inspect('    return helper(query)')=={'formal','pending','text','read'}
assert inspect('    return other[0]')=={'formal','pending','anyarg'}
assert inspect('    # query\n    return 0')=={'formal','pending','text'}
assert 'full'not in inspect('    query = other\n    return query[0]')
assert 'full'not in inspect('    def local(query):\n        return query[0]\n    return local')
assert 'full'not in inspect('    return [query[0] for query in other]')
assert 'full'in inspect('    if query:\n        return 1')
assert 'full'in inspect('    return other[query]')
assert 'full'in inspect('    return query + 3')
print('pass: omission, held-out body, visible use, lexical decoys, shadows, direct operations')
