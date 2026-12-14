from ar import *
def probe(s,plain=True):
 x=ast.parse(s,mode='eval').body
 return dual(x,{('field','a'):3,('call','b'):4,('field','same'):3},{'x','y'},plain)
assert probe('self.a <= x <= self.b()')==(3,4)
assert probe('self.b() >= x > self.a')==(3,4)
assert probe('x >= self.a and x < self.b()')==(3,4)
assert probe('x < self.a or self.b() < x')==(3,4)
assert probe('max(self.a,min(x,self.b()))')==(3,4)
assert probe('min(max(x,self.a),self.b())')==(3,4)
assert not probe('min(max(x,self.a),self.b())',False)
assert not probe('self.a < x > self.b()')
assert not probe('other.a < x < self.b()')
assert not probe('x < self.a and y > self.b()')
assert not probe('self.a < x < self.same')
assert not probe('self.a < x < self.b')
assert not probe('self.a < x < self.b(arg)')
assert TRIG.search('clipped data') and not TRIG.search('lower bound_x or _clip_ now')
print('AR synthetic direction checks passed.')
