"""No scoring or fitting. Inspect only feature support, group counts and unlabelled rank disagreements."""
from source import *
def material(rows):
 def top(x,arm):
  return max(range(x['n']),key=lambda p:x['vote'][arm][p])
 c=Counter()
 for v in rows:
  c['tasks']+=1;c['events']+=v['events'];c['with_matched']+=bool(v['matched']);c['with_events']+=bool(v['events']);c['inspected']+=v['matched'];c['files']+=v['files']
  if not v['active']:continue
  c['active']+=1
  for a in v['vote']:
   if a!='full':c['diff_'+a]+=top(v,'full')!=top(v,a)
 return dict(c,eligible=c['active']>=8 and c['diff_direct']>=4)
def main(phase):
 d={}
 for p in sorted(Path('../private').glob('fixture-'+phase+'-*.local')):
  x=json.loads(p.read_text());assert not d.keys()&x.keys();d.update(x)
 rows=[d[i] for i in sorted(d)]
 assert len(rows)==(177 if phase=='discovery' else 86)
 out=dict(profile=material(rows),feature_sha256=sha(compact(rows).encode()))
 p=phase+'.opportunity.json'
 if Path(p).exists():assert json.loads(Path(p).read_text())==out
 else:write(p,out)
 print(out)
if __name__=='__main__':main(sys.argv[1])
