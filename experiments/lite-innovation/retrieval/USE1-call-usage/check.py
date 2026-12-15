"""Offline consistency checks for public aggregates only; no private records opened."""
import json,hashlib,sys,string
from pathlib import Path
root=Path(__file__).resolve().parent
assert __debug__
for rule in ('prelock.sha256','method.sha256'):
 for line in (root/rule).read_text().splitlines():
  h,p=line.split()
  assert hashlib.sha256((root/p).read_bytes()).hexdigest()==h
h=(root/'projection.digest').read_text().strip()
assert len(h)==64 and all(x in string.hexdigits for x in h)
a=json.loads((root/'summary.json').read_text())
b=json.loads((root/'bound.json').read_text())
s=a['stages'];t=a['totals'];c=a['controls']
assert s['prior'][0]+s['additional'][0]+s['eligible'][0]==a['positions']==177
chain=['eligible','examples','paired_slot','competing','competing_top10','any_joint','unique','active']
for k,l in zip(chain,chain[1:]):assert all(x>=y for x,y in zip(s[k],s[l]))
assert t['patterns']>=t['paired_slot']>=t['competing']>=t['competing_top10']>=t['any_joint']>=t['unique']
assert t['window_files']>=t['eligible_files']>=t['loaded_files']==t['parsed']+t.get('no_name',0)+t.get('parse_skips',0)
assert t['archive']==s['examples'][0]
for k,m in [('matched','any_joint'),('eligible','unique'),('any_moved','beyond_original'),*[(f'{x}_more_files',f'additional_{x}')for x in ['no_input','no_consumer','no_same_call','same_func']]]:
 assert [b[k]['questions'],b[k]['groups']]==s[m] and b[k]['question_patterns']==t[m]
assert b['eligible']['question_patterns']==sum(b[x]['question_patterns']for x in ('standalone','explicit_consumer'))
for k,v in c.items():
 assert v['true_fork'][0]<=v['supported'][0]<=s['active'][0]
 assert v['real_member_fork'][0]<=v['true_fork'][0]<=v['different'][0]
 assert v['changed_members'][0]<=v['moved'][0]<=s['active'][0]
 if k in ('no_input','no_consumer','no_same_call','same_func'):
  assert v['supported']==s['active']
  assert v['true_fork'][0]<=v['extra_files'][0]<=b[k+'_more_files']['questions']
  assert v['true_fork'][0]<=b[k+'_fork']['questions']
assert b['first_pattern_fork']['questions']==c['no_same_call']['true_fork'][0]
assert c['full']['moved']==c['original']['true_fork']
assert c['full']['changed_members']==c['original']['real_member_fork']
passed=c['full']['moved'][0]>=8 and all(c[k]['true_fork'][0]>=6 and c[k]['true_fork'][1]>=2 for k in ('no_input','no_consumer','no_same_call'))and all(c[k]['true_fork'][0]>0 for k in ('arity','old_slot','decl','bm','original'))
assert a['gate']==passed
print('Aggregate checks passed. Label-free opportunity gate:',passed)
