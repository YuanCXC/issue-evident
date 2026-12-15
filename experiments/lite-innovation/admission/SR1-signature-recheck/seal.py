"""SR1 identity lock. Recreate a source-independent order without loading any targets."""
from pathlib import Path
import hashlib,json,re,sys
from collections import defaultdict
HERE=Path(__file__).resolve().parent
def checklock(path):
 for line in (HERE/path).read_text().splitlines():
  h,f=line.split()
  assert hashlib.sha256((HERE/f).read_bytes()).hexdigest()==h
checklock('forecast.sha256')
sys.path.insert(0,str(HERE))
import collect as mod
def project(work):
 report=json.loads((HERE/'summary.json').read_bytes())
 assert report['gate_pass'] and report['labels_opened'] is False and report['new_model_calls']==0
 data=(HERE/'rows.jl').read_bytes()
 assert hashlib.sha256(data).hexdigest()==report['sha256']
 b=mod.b
 for (i,old),r in zip(work,map(json.loads,data.splitlines()),strict=True):
  assert (r['k'],r['g'],r['guard'])==(old['k'],old['g'],old['guard'])
  out={k:r[k] for k in ('k','g','guard')}
  if r['guard']:yield out;continue
  p=mod.ix.load(i);text=mod.ix.issue(p);lib=p['library']+b.EXTRA[i];q=b.words(text)
  keys,lids,by,_,_=b.batches(lib,len(p['bound']),q);base=b.ORIG[i];table=base['table']
  anon=b.hide_order(i,len(keys));seen={lids[j]for j in table}
  assert b.meter(i,text,lib,table)==(base['sha256'],base['estimate'])
  assert len(seen)==len(table)==r['width']
  out.update(base=[anon[lids[j]]for j in table],edits={},seat=None,local_full=[])
  if not r['pick']:yield out;continue
  # Rebuild donor from scratch; names and ordering never enter the released projection.
  seats=[]
  for pos,j in enumerate(table):
   key=keys[lids[j]]
   if (pos<max(10,len(p['fallback'])) or j in p['fallback']or str(j)in mod.facts[i] or not mod.safe(key)
       or re.search(r'(?<!\w)'+re.escape(key[1].split('.')[-1])+r'(?!\w)',text)):continue
   fee=b.costs(b.render(lib[j],pos))
   seats.append((fee[0],fee[2],pos))
  seat=max(seats)[2];out['seat']=seat
  caps=b.costs(b.render(lib[table[seat]],seat))+[base['estimate']]
  assert r['bounds']==caps
  assert r['stats']['local_fit']==r['stats']['verified']
  ordered=[];anchors=defaultdict(list)
  for j in table[:10]:anchors[lib[j]['key'][0]].append(min(lib[j]['source_lines']))
  for j,key in enumerate(keys):
   if j in seen or not mod.safe(key)or len(lib[j]['source_lines'])>caps[0]:continue
   card=b.render(lib[j],seat);cost=b.costs(card)
   if any(a>z for a,z in zip(cost,caps)):continue
   lex=len((b.words(card['source'])|b.words(key[1]))&q)
   dist=min([abs(min(card['lines'])-z)for z in anchors[card['path']]]or[10**8])
   ordered.append((-lex,j,cost,dist))
  ordered.sort()
  assert len(ordered)==len(r['pool'])
  ranks={k:z for z,k in enumerate(sorted(range(len(ordered)),key=lambda t:(ordered[t][3],t)))}
  for rank,((ns,j,cost,d),item)in enumerate(zip(ordered,r['pool'],strict=True)):
   assert -ns==item[1]and ranks[rank]==item[3]and cost==item[4]
   if 'full'in item[0]:out['local_full'].append(anon[j])
  for arm,rank in r['pick'].items():
   j=ordered[rank][1];t=table.copy();t[seat]=j
   assert j not in seen and t[:10]==table[:10]and len({lids[a]for a in t})==len(t)
   h,pt=b.meter(i,text,lib,t)
   assert h!=base['sha256'] and pt==r['pool'][rank][5]<=caps[3]
   out['edits'][arm]=anon[j]
  assert len(set(out['edits'].values()))==len(set(r['pick'].values()))
  assert out['edits']['full']in out['local_full']
  yield out
if __name__=='__main__':
 work=mod.init(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
 for r in project(work):print(mod.b.js(r),flush=True)
