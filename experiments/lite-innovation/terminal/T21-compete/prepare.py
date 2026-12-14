from project import *
assert sha('../t20/pred.jsonl')=='8cd6fa4d4cd1f6cee4ab4c25299618ea3146851f4bf733630d4957aeb59e9b8a'
Q=rows('../t20/pred.jsonl');R=rows('../t15/input.jsonl');B=rows('../t14/input.jsonl');A=rows('../t14/offer.jsonl');O=rows('../t12/prediction.jsonl')
M=json.loads(Path('metadata.json').read_bytes());root=Path(sys.argv[1]);X=[];Z=[]
for x,a,r,b,q,o in zip(R,A,R,B,Q,O):
 i=r['iid'];assert i==a['iid']==q['iid']==b['iid']==o['iid']
 assert a['arms']['full']is None or a['arms']['full']in r['T14']
 p=(root/(i+'.json.gz')).read_bytes();assert digest(p)==M[i][0]
 F,s=project(r,json.loads(gzip.decompress(p)),M[i]);X.extend(F)
 z={k:r[k]for k in ('iid','repo','audit','transfer','D','T14','n')};z.update(simple=s,count=len(F),old=victim(b),prior=a['arms']['full']is not None,alarms={k:q['T14'][k]for k in ('full','minus','max_low')})
 outside=(set(o['picks']['full'])-set(b['T7']));assert len(outside)==1
 z['simple']['T12']=next(iter(outside));Z.append(z)
seal('inputs.jsonl',''.join(dump(z)+'\n'for z in Z))
v=b''.join(bytes(y)for y in X);seal('matrix.z64',base64.b64encode(zlib.compress(v,9)).decode()+'\n')
print(len(X),sha('matrix.z64'),sha('inputs.jsonl'))
