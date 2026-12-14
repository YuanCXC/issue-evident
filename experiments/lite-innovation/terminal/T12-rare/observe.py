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
def project(i,issue,L,K,D,order,roles):
 # L contains [path, qname, first/last line, visible text]. K indexes original table in L.
 # All candidate fields are recomputed without looking at target identities.
 n=len(L);q=terms(issue);qt=split(issue);title=split(issue.splitlines()[0])
 names=[];owners=[];ff=[];whole=[];parts=[];lines=[];stem=[]
 for f,j,a,b,v in L:
  names.append(j.rpartition('.')[-1].lower().strip('_'));owners.append((f,j.rpartition('.')[0]))
  ff.append(f);whole.append(terms(j+' '+v));parts.append(split(j+' '+v));stem.append(split(j))
  lines.append((a,b))
 df=Counter(w for a in whole for w in a)
 w={k:math.log((n+1)/(v+1))for k,v in df.items()}
 freq=lambda v:sum(w[u]for u in sorted(v))
 rare=[{u for u in v-q if df[u]<=max(3,n//12)}for v in whole]
 active=set(K);seq=[j for j in range(n)if j not in active]
 groups=[K[:10],[K[j]for j in D],[K[j]for j in sorted(range(len(K)),key=lambda h:hashlib.sha256((i+':T12:'+str(h)).encode()).hexdigest())[:10]]]
 cols=[];top=[];ivals=[]
 for j in seq:
  f=ff[j];a,b=lines[j];xx=whole[j]&q;nn=stem[j]&qt;tt=parts[j]&title
  data=[1/(1+order.index(f))if f in order else 0,scale(freq(xx)/4),scale(len(parts[j]&qt)/4),scale(len(nn)),scale(len(tt)),
   bool(nn and tt),names[j] in q,scale(len(terms(owners[j][1])&q)),scale(len(split(f)&qt)),scale(len(whole[j])/20),
   scale(len(L[j][4])/500),scale(len(stem[j])/2),1/(1+roles[j])if j in roles else 0,int(roles.get(j,1000)<10)]
  for group in groups:
   same=[t for t in group if ff[t]==f];own=[t for t in same if owners[t]==owners[j]and owners[j][1]]
   dst=min((abs(a-lines[t][0])for t in same),default=10**8)
   gap=min((max(0,a-lines[t][1],lines[t][0]-b)for t in same),default=10**8)
   inv=lambda x:1/(1+math.log1p(x)) if x<10**8 else 0
   ng=[inv(dst),inv(gap),int(bool(own)),scale(len(same)),int(any(names[j] in whole[t]for t in group)),int(any(names[t]in whole[j]for t in group))]
   rarecommon=[rare[j]&rare[t] for t in group]
   anchors=set().union(*(whole[t]for t in group))
   supp=[freq(v)for v in rarecommon]
   # Number of distinct anchors that add at least one private feature vs all other anchors.
   mention=Counter(u for v in rarecommon for u in v)
   independent=sum(any(mention[u]==1 for u in v) for v in rarecommon)
   share=[scale(max(supp)/4),scale(sorted(supp)[-2]/4),scale(len(mention)/2),scale(independent),int(independent>=2),
          scale(freq(xx-anchors)/4),scale(freq(xx&anchors)/4),int(bool(xx-anchors and independent>=2))]
   data.extend(ng+share)
   if group is groups[0]or group is groups[1]:top.append((-dst,freq(xx),-j));ivals.append((-gap,freq(xx),-j))
  cols.append([unit(x)for x in data])
 def take(x):return max(range(len(seq)),key=lambda j:x[j])
 nearest=[take(top[k::2])for k in range(2)];ints=[take(ivals[k::2])for k in range(2)]
 return seq,cols,dict(rank_near=nearest[0],D_near=nearest[1],rank_gap=ints[0],D_gap=ints[1],idf=max(range(len(seq)),key=lambda j:freq(whole[seq[j]]&q)))
