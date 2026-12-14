"""Static cue projection. Input: pre-change function-keyed lines, public issue, frozen roles and exact original response. No gold."""
from collections import Counter,defaultdict
import re,keyword,hashlib,math
nons=set(keyword.kwlist)|set('set tuple dict list common error raise true false none object str int float repr bool isinstance args kwargs print class def file example python code current return method variable issue string number use main name has variable self cls for not does will and have the from there than that when this can if else but want see here now with also because are would you test tests new next old new here something all existing any after should add default check instead need use its get why what how using these which etc example input data result source function type item index before try version module line value same part some run output first more way find argument original system'.split())
ident=re.compile(r'[a-zA-Z_]\w*',re.ASCII)
camel=re.compile(r'[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+')
def terms(s):
 a={w.lower().strip('_')for w in ident.findall(s)};return {t for t in a if len(t)>=3 and t not in nons}
def split(s):
 return {t.lower()for w in ident.findall(s)for t in camel.findall(w)if len(t)>=3 and t.lower()not in nons}
def scale(k):return k/(k+1)
def unit(x):return max(0,min(100,round(x*100)))
