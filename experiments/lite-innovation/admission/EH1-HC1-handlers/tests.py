"""All examples are inert strings. No imported subject or invocation of a test project."""
from pathlib import Path
import ast,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import scan as s
from intake import signals
def walk(code):
 tree=ast.parse(code)
 f=tree.body[0]
 return [(x,fs,ps,s.bound(tree)) for x,fs,ps in s.routes(f,s.bound(tree))[1]if isinstance(x,ast.Subscript)]
def check(code,t,ln,action):
 paths=walk(code)
 assert len(paths)==1
 x,frames,ps,b=paths[0]
 if not ln:
  assert not ps.get(t)
 else:
  assert ps[t][1].lineno==ln
  assert s.role(ps[t][1],b)==action
t='''def sample(x):
    try:
        try:
            return x[3]
        except IndexError:
            pass
    except (KeyError, TypeError):
        return None'''
check(t,'KeyError',7,('fallback',''))
check(t,'IndexError',5,('swallow',''))
check(t.replace('except IndexError:', 'except LookupError:'),'KeyError',5,('swallow',''))
check(t.replace('except IndexError:', 'except Unknown:'),'KeyError',0,None)
check(t.replace('def sample(x):','def sample(x, KeyError):'),'KeyError',0,None)
check(t.replace('pass','raise'),'IndexError',5,('reraise',''))
check(t.replace('pass','raise TypeError()'),'IndexError',5,('wrap','TypeError'))
check(t.replace('pass','return make()'),'IndexError',5,None)
check(t.replace('pass','if ready: pass'),'IndexError',5,None)
check(t+'\n    finally:\n        pass','IndexError',0,None)
assert not walk('''def sample(x):
    try:
        pass
    except KeyError:
        return x[2]''')
assert not walk('''def sample(x):
    try:
        def local():
            return x[2]
    except KeyError:
        pass''')
assert signals('It currently catches KeyError.')[3]==[('KeyError','catch','')]
assert signals('The ValueError is ignored.')[3]==[('ValueError','swallow','')]
assert signals('It should catch TypeError.')[3]==[]
assert signals('A TypeError is not ignored.')[3]==[]
assert signals('except ValueError: pass')[3]==[]
assert signals('It catches ValueError but it also ignores ValueError.')[3]==[]
assert signals('Traceback (most recent call last):\nValueError: test')[3]==[]
assert not signals('ValueError: A\nDuring handling of the above exception, another exception occurred:\nTraceback (most recent call last):\nToyError: B')[3]
print('pass: inert AST dispatch, masking, nested scopes, unknown handling and intake guards')
