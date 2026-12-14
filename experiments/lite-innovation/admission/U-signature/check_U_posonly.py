"""Post-seal sensitivity: Python positional-only parameters cannot be satisfied by names accepted in **kwargs."""
from source_U import *
from bench import *
def main():
 h=Path('results/U.jsonl')
 assert filehash(h)=='593096673f1b77e540d3a397b7115f376e4c87b7b1874095492923c76b5be014'
 stats=Counter()
 for iid,r in sorted(readmap(h).items()):
  if not r['meta'].get('stats',{}).get('shapes'):continue
  p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
  shapes=call_shapes(json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'])
  assert len(shapes)==r['meta']['stats']['shapes']
  idx={tuple(k['key']):j for j,k in enumerate(p['library'][:len(p['bound'])])}
  wanted={j for arm in ('full','no_name') for j in r['meta']['pools'][arm]}
  stats['all_issues_with_shapes']+=1;stats['pool_identities']+=len(wanted)
  paths=defaultdict(set)
  for j in wanted:
   key=tuple(p['library'][j]['key']);assert idx[key]==j
   paths[key[0]].add(j)
  if not paths:continue
  assert filehash(CACHE/(iid+'.tgz'))==CHECK[iid]
  for path,source in files(iid,SPECS[iid][1],set(paths),CACHE):
   db=located(source)
   for j in paths[path]:
    card=p['library'][j]
    hits=[fn for fn in db[card['key'][1]] if any(fn.lineno<=a<=fn.end_lineno for a in card['source_lines'])]
    assert len(hits)==1;fn=hits[0];spec=contract(fn);stats['verified_identities']+=1
    if not fn.args.posonlyargs:continue
    stats['positional_only']+=1
    prefix={t.arg for t in fn.args.posonlyargs}&spec[2]
    if not prefix or not fn.args.kwarg:continue
    stats['required_and_var_kw']+=1
    for name,npos,keys in shapes:
     if compatible(spec,npos,set(keys)) and not prefix<=set(spec[0][:npos]):stats['false_bindings']+=1
 assert stats['all_issues_with_shapes']==75 and stats['verified_identities']==stats['pool_identities'] and not stats['false_bindings']
 print(json.dumps(stats,sort_keys=True),'false_bindings',stats['false_bindings'])
if __name__=='__main__':main()
