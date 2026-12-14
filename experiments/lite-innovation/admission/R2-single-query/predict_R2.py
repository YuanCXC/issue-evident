from predict_Q import *
P125=json.loads(Path('ranks_R2.json').read_text())
ARMS=('full','two_near','two_interval','no_file_first','no_p5','no_eclipse','single_A','p5_only','Q','prior_top')
def decide(x,iid,first):
 ref,meta=choose(x,iid,first)
 if not ref:return {},meta
 fallback=ref['two_near'];u=P125[iid]
 B={j for j,h in u['B'] if j>=0};files=extra_files(x,iid)['P5']
 names={'two_near':fallback,'two_interval':ref['two_interval'],'Q':ref['full'],'prior_top':ref['no_missing']}
 stats={};opts=[]
 for pos,(j,leader) in enumerate(u['A']):
  if j<0:continue
  key=x.keys[j]
  if key==first['full'] or key in x.seen or x.feasible(key) is None:continue
  opts.append((key,j not in B,bool(leader),key[0] in files))
 for arm,gates in [('full',(1,2,3)),('no_file_first',(1,3)),('no_p5',(1,2)),('no_eclipse',(2,3)),('single_A',()),('p5_only',(3,))]:
  valid=[v[0] for v in opts if all(v[q] for q in gates)]
  names[arm]=valid[0] if valid else fallback
  stats[arm]=int(bool(valid))
  if arm=='full':pool=sorted(x.rank[k] for k in valid)
 return names,{'pool':pool,'active':stats,'A_count':len(opts),'A_pool':sorted(x.rank[v[0]] for v in opts)}
if __name__=='__main__':run_label('R2',decide,ARMS)
