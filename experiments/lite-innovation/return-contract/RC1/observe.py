"""Bounded passive parsing of text. No subject evaluation. Diagnostic channels cannot disqualify."""
import ast,re
from contracts import literal,BAD
GUARD=re.compile(r'(?i)\b(?:exploits?|vulnerab(?:le|ilit(?:y|ies))|xss|csrf|security|hacking|attacker|CVE|password|credentials|unauthori[zs]ed|authentication|sqli|injection|malicious|overflow|denial.of.service|code.execution|backdoor|payload|bypass|cryptograph\w*|leak(?:age|ed|s)?|rce|xxe|xss|unsafe|privilege|spoofing|directory.traversal|sandbox.escape|arbitrary.code|malware)\b')
FORBID=re.compile(r'(?i)\b(?:open|import|exec|eval|compile|globals|locals|input|getattr|setattr|system|subprocess|shell|os|requests|socket|urlopen|pickle|bash|chmod|popen|curl|sql|delete|update|kill|login|token|secret|password|crypto|auth|authenticate|dumps|loads|ssh|http|https)\b|__\w+__|;|://|[\\\x00]')
CALLWORD=re.compile(r'(?<![\w])([a-zA-Z_]\w*)\s*\(')
PROMPT=re.compile(r'^(>>>|In\s*\[(\d+)\]\s*:)\s*(.*)$')
LABEL=re.compile(r'^(.*?\))\s*[\x60]?\s*(?:#\s*)?(?:returns?|returned|actual(?:\s+(?:output|result))?\s*[:=]|observed(?:\s+(?:output|result))?\s*[:=])\s+(.+?)\s*$',re.I)
TYPES=('int','float','complex','bool','str','bytes','list','tuple','set','dict','NoneType')
WRAPPER={'len','print','repr','str','type','list','tuple','bool','float','dict','set','int','bytes','isinstance','sorted','sum','abs','round','min','max','any','all','next','dir','help','range'}
def clean(line):
 x=line.strip(' \t\r\n\x60')
 return x if 0<len(x)<=500 and x.isprintable()and not FORBID.search(x)else''
def parse(line):
 t=clean(line)
 if not t or len(t)>440:return
 try:
  x=ast.parse(t)
  if len(x.body)==1 and sum(1 for z in ast.walk(x))<=160:return x.body[0]
 except (ValueError,OverflowError,SyntaxError,RecursionError):pass
def display(text):
 t=parse(text)
 if not isinstance(t,ast.Expr):return
 x=t.value
 if any(not isinstance(n,(ast.Constant,ast.List,ast.Tuple,ast.Dict,ast.Set,ast.Load,ast.UnaryOp,ast.USub,ast.UAdd))for n in ast.walk(x)):return
 a=literal(x)
 if a and len(a)==1:return next(iter(a))
def direct(x):
 if not isinstance(x,ast.Call) or any(isinstance(t,ast.Starred) for t in x.args)or any(t.arg is None for t in x.keywords):return
 parts=[];y=x.func
 while isinstance(y,ast.Attribute):parts.append(y.attr);y=y.value
 if not isinstance(y,ast.Name):return
 c=(y.id,*reversed(parts))
 if any(BAD.match(n)for n in c)or len(c)==1 and c[0] in WRAPPER:return
 return c
def simplecall(x):
 if isinstance(x,ast.Call)and isinstance(x.func,ast.Name)and len(x.args)==1 and not x.keywords:return x.func.id,x.args[0]
 return '',None
def project(x):
 if x=='type':
  def typ(s):
   t=re.fullmatch(r"<(?:class|type) ['\x22](\w+)['\x22]>",s)
   if t and t[1] in TYPES:return t[1],None
  return typ
 if x=='len':return lambda s:('len',int(s))if re.fullmatch(r'0|[1-9][0-9]{0,6}',s)else None
 return lambda s:v if (v:=display(s)) and v[0]!='NoneType' else None
def names(x):
 if not isinstance(x,(ast.List,ast.Tuple))or not 2<=len(x.elts)<=10:return
 if not all(isinstance(v,ast.Name) for v in x.elts):return
 a=tuple(v.id for v in x.elts)
 if len(set(a))==len(a):return a
def marks(txt):
 seq=txt.replace('\r','').splitlines();out=[]
 def add(i,ch,call,o=None):
  if not call:return
  # Every admitted name must occur literally as a call-shaped token.
  if call[-1]not in CALLWORD.findall(seq[i]):return
  if (i,ch,call,o)not in out:out.append((i,ch,call,o))
 def line(i):return clean(seq[i]) if i<len(seq)else''
 def reply(i,k):
  x=line(i+1)
  if not x or PROMPT.fullmatch(x)or x.startswith(('Traceback','...','During handling','File ')):return ''
  if k is None:return x
  t=re.fullmatch(r'Out\s*\[(\d+)\]\s*:\s*(.+)',x)
  return t[2].strip()if t and t[1]==k else''
 for i in range(len(seq)):
  s=line(i)
  if not s or '('not in s or ')'not in s:continue
  prompt=PROMPT.fullmatch(s)
  x=prompt[3].strip()if prompt else s
  t=parse(x);label=LABEL.fullmatch(x)
  if label:
   r=parse(label[1].strip(' \x60'));o=display(label[2].strip(' \x60').removesuffix('.'))
   if isinstance(r,ast.Expr)and o is not None:add(i,'actual',direct(r.value),o)
  if isinstance(t,ast.Expr):
   call=direct(t.value);op,arg=simplecall(t.value)
   if '#'in x:
    comment=x.partition('#')[2].strip()
    if display(comment):add(i,'comment',call)
   if op=='print':add(i,'print',direct(arg))
   if not prompt:continue
   z=reply(i,prompt[2])
   if not z:continue
   if call:
    o=project('plain')(z)
    add(i,'direct'if o else'nonliteral',call,o)
   elif op in ('type','len'):
    o=project(op)(z)
    add(i,op if o else'nonliteral',direct(arg),o)
  if isinstance(t,ast.Assign)and len(t.targets)==1:
   target=t.targets[0];call=direct(t.value)
   if not call:continue
   left=names(target)
   if left:add(i,'demand',call)
   if not prompt:continue
   y=PROMPT.fullmatch(line(i+1))
   if not y or (prompt[2]is None)!=(y[2]is None):continue
   if y[2] and int(y[2])!=int(prompt[2])+1:continue
   r=parse(y[3]);z=reply(i+1,y[2])
   if not z or not isinstance(r,ast.Expr):continue
   if left and names(r.value)==left:
    o=display(z)
    if o in (('tuple',len(left)),('list',len(left))):add(i,'unpack',call,('unpack',len(left)))
   if isinstance(target,ast.Name):
    op,arg=simplecall(r.value)
    if isinstance(r.value,ast.Name)and r.value.id==target.id:op='plain'
    elif not(op in ('type','len')and isinstance(arg,ast.Name)and arg.id==target.id):continue
    o=project(op)(z)
    add(i,'assigned_'+op if o else'nonliteral',call,o)
 return out
STRICT={'direct','type','len','assigned_plain','assigned_type','assigned_len','unpack','actual'}

