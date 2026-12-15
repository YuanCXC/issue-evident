"""Syntactic regressions. Examples are parsed as inert strings, never executed."""
from pathlib import Path
import ast,sys
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
import dt1 as d
d.init(Path(sys.argv[1]).resolve())
def check(body='    return table["blue"]()',front='',decl='table = {"blue": paint}',extra='',shown=None,keys={'blue'}):
 source='def paint():\n    return 0\n'+front+decl+'\ndef choose():\n'+body+'\n'+extra
 tree=ast.parse(source);f=next(n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name=='choose')
 flags=set();ct=Counter()
 d.probe(tree,f,shown if shown is not None else set(range(1,32)),keys,d.bindings(tree),ct,lambda stage,*_:flags.add(stage))
 return flags,ct
def ok(**kw):return 'call_same_visible'in check(**kw)[0]
assert d.literals('a "blue" key, --blue, unquoted and '+chr(96)+'g-r.x'+chr(96))=={'blue','--blue','g-r.x'}
assert ok()
assert ok(body='    return table.get("blue")()')
assert ok(body='    fn = table["blue"]\n    return fn()')
assert ok(body='    fn = table["blue"]; return fn()')
assert ok(body='    k = "blue"\n    return table[k]()')
assert ok(body='    name_map = {"blue": paint}\n    return name_map["blue"]()')
assert not ok(body='    return table["green"]()')
assert not ok(body='    return alternate["blue"]()')
assert not ok(body='    return table["blue"]')
assert not ok(body='    return table[k]()')
assert not ok(body='    return table["blue"]()',shown={1,2,3})
assert not ok(body='    f = table["blue"]\n    return f()',shown={6})
assert not ok(body='    k = "blue"\n    return table[k]()',shown={6})
assert not ok(body='    k = "blue"\n    k = "blue"\n    return table[k]()')
assert not ok(body='    f = table["blue"]\n    f = paint\n    return f()')
assert not ok(body='    def nested():\n        return table["blue"]()\n    return 0')
assert not ok(decl='table = {"blue": paint, "blue": paint}')
assert not ok(decl='table = {"blue": paint, **another}')
assert not ok(decl='table = {"blue": ref.paint}')
assert not ok(extra='alias = table')
assert not ok(extra='table["blue"] = paint')
assert not ok(extra='table.update({})')
assert not ok(extra='paint = other')
assert not ok(extra='def paint():\n    return 1')
assert not ok(keys={'green'})
assert 'read_same_visible'in check(body='    return table["blue"]')[0]
assert 'call_any_table'in check(body='    return other["blue"]()')[0]
print('pass: anchored keys, table identity, scope, binding, visibility and call consumption')
