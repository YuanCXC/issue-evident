from policy import *
def predict(x):
 profile,scores=geometry(x)
 S={'pool':sorted(x.rank[k] for k in profile)}
 if len(profile)>=2:S.update(x.arms(profile,scores))
 return {'S':S}
def fingerprint(p,label,arm):
 vals=[]
 for r in readmap(Path(p)).values():
  if r['excluded']:continue
  a=r.get('methods',{}).get(label,{}).get('arms',{}).get(arm)
  vals.append([r['iid'],r['seat'] if a else None,a['index'] if a else None,a['hash'] if a else None])
 return digest(compact(vals))
if __name__=='__main__':
 run('S',predict)
 h=fingerprint('results/S.jsonl','S','full');print('original H decisions',h)
 assert h==Path('prior_H.sha256').read_text().strip()
