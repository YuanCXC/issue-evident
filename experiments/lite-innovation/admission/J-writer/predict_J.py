from policy import *
import zlib,base64
A=('full','no_unique','no_visibility','no_binding')
def predict(x):
 prof,sc=geometry(x);J={'pool':sorted(x.rank[k] for k in prof)}
 if len(prof)>=2:
  if not is_prior(x.iid):obs=TABLE[x.iid]['features']
  else:obs={}
  forms={k:(*obs.get(str(x.rank[k]),[0]*4+[10**7]*4),v[0],v[3],v[-1]) for k,v in prof.items()}
  near=lambda v:(-v[8],v[10])
  arms={name:(lambda v,j=j:(v[j],near(v))) for j,name in enumerate(A)}
  arms['near']=near
  for n,j in [('true_start',4),('true_center',5),('true_gap',6),('true_order',7),('interval',9)]:
   arms[n]=(lambda v,j=j:(-v[j],v[10]))
  arms['lex']=lambda v:v[10]
  if is_prior(x.iid):arms={name:near for name in arms}
  J['supported']={name:sorted(x.rank[k] for k,v in forms.items() if v[j]) for j,name in enumerate(A)}
  J.update(x.arms(forms,arms))
 return {'J':J}
if __name__=='__main__':
 TABLE=json.loads(zlib.decompress(base64.b64decode(Path('features_J.txt').read_text())))
 run('J',predict)
