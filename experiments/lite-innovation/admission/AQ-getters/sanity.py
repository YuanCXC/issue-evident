from aq_source import *
def types(text):
 x=ast.parse(text);m=bindings(x.body);e=imports(x.body);c=next(k for k in x.body if isinstance(k,ast.ClassDef));b=bindings(c.body)
 return [kind(f,m,b,e,False) for f in c.body if isinstance(f,ast.FunctionDef)]
assert types('class C:\n @property\n def x(self):return 1')==['property']
assert types('property=other\nclass C:\n @property\n def x(self):return 1')==[None]
assert types('from elsewhere import property\nclass C:\n @property\n def x(self):return 1')==[None]
assert types('from functools import cached_property as cp\nclass C:\n @cp\n def x(self):return 1')==['functools']
assert types('from functools import cached_property as cp\ncp=x\nclass C:\n @cp\n def x(self):return 1')==[None]
assert types('class C:\n @x.setter\n def x(self):return 1')==[None]
assert types('class C:\n def x(self):\n  self = other\n  return self.value')==[None]
f=ast.parse('def x(self):\n self.z=1\n self.y()\n f=lambda:self.w\n return self.p or self.q.x').body[0]
assert events(f,{5})==({'p','q'},{'y'},{'z'},{'p','q'})
print('AQ synthetic source checks passed.')
