"""Independent line provenance and token budget recheck."""
from policy import *
import tokenize,io,tarfile
def main():
 rd=Path('results/M.jsonl');assert filehash(rd)==Path('results/M.sha256').read_text().split()[0]
 src=json.loads(Path('static_manifest.json').read_text())
 pred=readmap(rd);assert len(pred)==189 and set(src)==set(pred)
 d=Data();stats=Counter();root=Path(os.environ.get('PREFX_CACHE','snapshots'))
 for iid,r in pred.items():
  assert iid not in SKIP and not is_prior(iid)
  p=d.packet(iid);table=p['table'];lib=p['lib'];before=set(p['keys'])|set(map(tuple,p['bound']))
  assert p['estimate']==r['cost'] and p['sha']==r['hash']
  stats['baseline']+=1
  i=r['seat'];old=table[i];oldcard=render(lib[old],i)
  assert old not in p['fallback'] and str(old) not in p['facts'] and i>=len(p['fallback'])
  assert p['keys'][old][0] not in {k[0] for k in p['base'][:10]}
  assert not re.search(r'(?<!\w)'+re.escape(p['keys'][old][1].split('.')[-1])+r'(?!\w)',p['issue'])
  need={a['key'][0] for a in r['arms'].values() if a['expanded']};blobs={}
  if need:
   with tarfile.open(root/(iid+'.tgz'),'r:gz') as tf:
    for member in tf:
     top,_,path=member.name.partition('/')
     if member.isfile() and path in need:
      assert top.endswith('-'+src[iid][1]) and path.endswith('.py') and not path.startswith('/') and '..' not in path.split('/')
      blobs[path]=tf.extractfile(member).read()
      if set(blobs)==need:break
   assert need==set(blobs)
  checked=set()
  for arm,a in r['arms'].items():
   stats['arm_swaps']+=1;k=tuple(a['key']);assert k not in p['base']
   if a['hash'] in checked:continue
   checked.add(a['hash']);stats['distinct_prompts']+=1
   if a['expanded']:
    assert k not in before and k[0] in {z[0] for z in p['base']}
    blob=blobs[k[0]];assert hashlib.sha256(blob).hexdigest()==a['sha']
    text=blob.decode(tokenize.detect_encoding(io.BytesIO(blob).readline)[0]).splitlines()
    lineids=a['ln'];assert sorted(set(lineids))==lineids and min(lineids)>0
    incoming={'key':list(k),'text':'\n'.join(str(j)+': '+text[j-1] for j in lineids)}
    stats['distinct_expanded_prompts']+=1
   else:incoming=lib[a['index']];assert tuple(incoming['key'])==k
   c=render(incoming,i)
   assert d.m.count(compact(c))==a['card']<=d.m.count(compact(oldcard))
   assert len(c['lines'])==a['lines']<=len(oldcard['lines']) and d.m.count(c['source'])==a['srctokens']<=d.m.count(oldcard['source'])
   new=table.copy();new[i]=len(lib)
   assert len(set(p['base'])-{p['base'][i]}|{k})==r['width']
   assert d.m.meter(iid,p['issue'],lib+[incoming],new)==(a['hash'],a['tokens']) and a['tokens']<=r['cost']
 print('verified',dict(stats))
if __name__=='__main__':main()
