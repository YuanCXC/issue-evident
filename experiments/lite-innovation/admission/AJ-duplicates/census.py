from structures import *
def run():
 verify_files();check_file('census.sha256');d=Reader();rows=[];tot=Counter();cases=Counter();start=time.time()
 for i in sorted(d.ref):
  p=d.packet(i);db=projection(i,p,p['table']);peers,meta=slots(p,db);tot.update(meta);cases.update([k for k,v in meta.items() if v])
  rows.append(dict(id=kh(i),pairs=sorted((a,v) for a,v in peers.items()),n=len(p['table']),steps=dict(meta)))
  if len(rows)%25==0:print(len(rows),round(time.time()-start,1),dict(cases),flush=True)
 f=Path('results/census.jl');f.write_text(''.join(json.dumps(x,separators=(',',':'),sort_keys=True)+'\n' for x in rows))
 out=dict(n=len(rows),digest=filehash(f),slots=dict(tot),cases=dict(cases),paired_links=sum(len(p[1]) for r in rows for p in r['pairs']))
 Path('results/census.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(out)
if __name__=='__main__':run()
