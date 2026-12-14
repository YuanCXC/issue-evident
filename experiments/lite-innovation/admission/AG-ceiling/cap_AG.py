"""Aggregate-only post-hoc upper bound. Never import this script into a selector."""
from predict_AE import *
def key(k):return hashlib.sha256(json.dumps(k,separators=(',',':')).encode()).digest()[:16]
def safe_path(p):
 return p.endswith('.py') and not re.search(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)',p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def check_upstream(p,u):
 lib=p['library'][:u['cards']];keys=list(map(tuple,p['bound']));B=set(keys)
 assert len(lib)==u['cards'] and len(B)==len(keys)==u['bound'] and {tuple(a['key']) for a in lib}==B
 by=Counter(tuple(a['key']) for a in lib)
 blocked=set(p['fallback']);roots=set()
 for o in p['options']:
  roots.update(map(tuple,o['roots']))
  for g in o['arms'].values():
   for slots in g.values():blocked.update(slots)
 for plan in p['plans']:
  for v in plan['arms'].values():
   if v:blocked.update(v['cards'])
 roots.update(tuple(lib[j]['key']) for j in blocked)
 avail=[]
 for j,c in enumerate(lib[:len(B)]):
  k=tuple(c['key'])
  if k in roots or not safe_path(k[0]) or ('::'.join(k)+' ') in p['plan_prompt']:continue
  if not c['source_lines'] or len(c['ranges'])!=1 or len(c['source_lines'])>8:continue
  assert by[k]==1;avail.append(j)
 assert len(avail)==u['donors']
 donor=u['donor']
 if not avail:assert donor is None;return
 slot=max(avail,key=lambda j:(len(lib[j]['source_lines']),lib[j]['tokens'],j));c=lib[slot]
 assert donor['slot']==slot and donor['id']==c['id']=='F'+str(donor['bound_slot']+1)
 assert tuple(donor['key'])==tuple(c['key'])==keys[donor['bound_slot']]
 assert len(c['source_lines'])==donor['lines'] and digest(c['text'])==donor['text_digest'] and c['tokens']==donor['tokens']
def newcard(k,src,donor):
 path,qname=k;lineset,defs=src[path];assert len(defs[qname])==1
 lo,hi=defs[qname][0];end=min(lo+7,hi)
 nums=[n for n in range(lo,end+1) if lineset[n-1].strip()]
 text=donor['id']+' '+path+'::'+qname+'\n'+''.join(str(n)+': '+lineset[n-1]+'\n' for n in nums)+'\n'
 return dict(key=list(k),id=donor['id'],ranges=[[lo,end]],source_lines=nums,text=text)
def cap(d,i,u,s,g,inventory):
 path=inventory/(i+'.bin');b=path.read_bytes()
 assert digest_b(b)==u['inventory'] and len(b)==17*u['outside']
 p=d.packet(i);assert p['snapshot_id']==g['snapshot_id']==u['snapshot_id']==MAN[i][2]
 check_upstream(p,u);gold=set(map(tuple,g['targets']));B=set(map(tuple,p['bound']));missing=gold-B
 hashed={key(k):k for k in missing};assert len(hashed)==len(missing)
 present={}
 if hashed:
  for j in range(0,len(b),17):
   q=b[j:j+16]
   if q not in hashed:continue
   assert hashed[q] not in present and b[j+16] in range(6)
   present[hashed[q]]=b[j+16]
 arms=s.get('methods',{}).get('S',{}).get('arms',{})
 old_keys=set(p['base']);skeys=set(old_keys);seat=None
 if arms:
  seat=s['seat'];old_key=tuple(arms['full']['key'])
  skeys.remove(p['base'][seat]);skeys.add(old_key)
  assert len(skeys)==len(old_keys)
 counts=Counter(cases=1,targets=len(gold),missing=len(missing),wide_base=len(gold&B),D_base=len(gold&old_keys),S_base=len(gold&skeys),
  universe=len(present),S_eligible=int(bool(arms)),wide_lines=0,wide_tokens=0,has_slot=0,compatible=0,lines=0,source=0,card=0,prompt=0,
  wide_possible_cases=0,wide_retiring_gold_cases=0,wide_net_ceiling=0,slot_possible_cases=0,S_retiring_gold_cases=0,S_net_ceiling=0,
  joint_no_loss_cases=0,slot_retiring_wide_gold_cases=0)
 if not present:return counts
 donor=u['donor']
 if not donor:
  assert not any(v%2 for v in present.values());counts['no_donor']=len(present);return counts
 donor_key=tuple(donor['key']);assert d.m.count(p['library'][donor['slot']]['text'])==donor['tokens']
 assert all(safe_path(k[0]) for k in present)
 src=get_source(i,{k[0] for k in present})
 conflict=donor_key in old_keys or donor_key in {tuple(arms[n]['key']) for n in ('full','interval','lex') if n in arms}
 old=render(p['lib'][p['table'][seat]],seat) if arms else None
 cost=d.m.count
 for k,val in present.items():
  c=newcard(k,src,donor)
  fit_lines=0<len(c['source_lines'])<=donor['lines']
  assert fit_lines==bool(val%2)
  if not fit_lines:continue
  counts['wide_lines']+=1
  if cost(c['text'])>donor['tokens']:continue
  counts['wide_tokens']+=1
  if not arms:continue
  counts['has_slot']+=1
  if conflict:counts['donor_conflict']+=1;continue
  if k in set(p['keys']):counts['known_identity']+=1;continue
  counts['compatible']+=1
  cc=render(c,seat)
  if not 0<len(cc['lines'])<=len(old['lines']):continue
  counts['lines']+=1
  if cost(cc['source'])>cost(old['source']):continue
  counts['source']+=1
  if cost(compact(cc))>cost(compact(old)):continue
  counts['card']+=1
  t=p['table'].copy();t[seat]=len(p['lib'])
  h,estimate=d.m.meter(i,p['issue'],p['lib']+[c],t)
  if estimate>p['estimate']:continue
  assert k not in skeys and k not in B and k in gold
  assert ((skeys-{old_key})|{k})==((old_keys-{p['base'][seat]})|{k})
  assert len(((skeys-{old_key})|{k})&gold)-len(skeys&gold)==int(old_key not in gold)
  counts['prompt']+=1
 if counts['wide_tokens']:
  counts['wide_possible_cases']=1;counts['wide_retiring_gold_cases']=int(donor_key in gold)
  counts['wide_net_ceiling']=int(donor_key not in gold)
 if counts['prompt']:
  counts['slot_possible_cases']=1;counts['S_retiring_gold_cases']=int(old_key in gold)
  counts['S_net_ceiling']=int(old_key not in gold)
  counts['slot_retiring_wide_gold_cases']=int(donor_key in gold)
  counts['joint_no_loss_cases']=int(old_key not in gold and donor_key not in gold)
 return counts
def digest_b(b):return hashlib.sha256(b).hexdigest()
def aggregate(rows):
 c=Counter()
 for x in rows:c.update(x)
 return dict(c,wide_unrestricted_oracle=c['wide_base']+c['wide_net_ceiling'],S_unrestricted_oracle=c['S_base']+c['S_net_ceiling'],S_joint_unharmed_oracle=c['S_base']+c['joint_no_loss_cases'])
def main():
 verify('freeze_AG.sha256');u=Path(os.environ.get('AG_UPSTREAM','decisions.jl'))
 assert filehash(u)==Path('upstream_AG.sha256').read_text().strip()
 assert filehash(DATA)==PREV
 lab=BASE/'159-s3-gold-audit/20261202T111112-offline/gold/rows.jsonl';assert filehash(lab)==json.loads(Path('digests.json').read_text())[str(lab)]
 S=readmap(DATA);U=readmap(u);G=readmap(lab);d=Data();inventory=Path(os.environ.get('AG_INVENTORY',u.parent/'inventory'))
 assert U.keys()==SCOPE.keys() and all(i not in SKIP and not is_prior(i) for i in U)
 rows={i:cap(d,i,U[i],S[i],G[i],inventory) for i in sorted(U)}
 out={}
 for group in ('all','discovery','audit'):
  out[group]=aggregate(c for i,c in rows.items() if group=='all' or SCOPE[i]==group)
 z=out['all'];assert (z['cases'],z['targets'],z['missing'],z['S_base'],z['D_base'],z['S_eligible'])==(263,276,23,199,195,189)
 assert z['missing']>=z['universe']>=z['wide_lines']>=z['wide_tokens']>=z['has_slot']>=z['compatible']>=z['lines']>=z['source']>=z['card']>=z['prompt']>=z['S_net_ceiling']>=z['joint_no_loss_cases']
 repos={i.split('__')[0] for i in rows}
 cuts=[aggregate(c for i,c in rows.items() if i.split('__')[0]!=repo) for repo in repos]
 out['delete_one_min_max']={k:[min(v[k] for v in cuts),max(v[k] for v in cuts)] for k in ('wide_net_ceiling','S_net_ceiling','joint_no_loss_cases')}
 Path('results/AG.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print(json.dumps(z,sort_keys=True))
if __name__=='__main__':main()
