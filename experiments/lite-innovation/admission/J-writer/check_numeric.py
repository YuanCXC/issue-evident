"""No deserialization of code; plain JSON, numeric vectors, fixed keys and SHA-256."""
import base64,json,zlib,re,math
from pathlib import Path
def main():
 data=base64.b64decode(''.join(Path('features_J.txt').read_text().split()),validate=True)
 decoder=zlib.decompressobj()
 b=decoder.decompress(data,2000000)
 assert decoder.eof and not decoder.unconsumed_tail and not decoder.unused_data
 body=json.loads(b)
 expected=json.loads(Path('static_manifest.json').read_text())
 assert len(body)==len(expected)==189 and set(body)==set(expected)
 n=0
 for iid,row in body.items():
  assert re.fullmatch(r'[A-Za-z0-9_-]+',iid)
  assert set(row)=={'hash','counts','features'} and re.fullmatch(r'[0-9a-f]{64}',row['hash'])
  assert set(row['counts'])<={'files','options','resolved_options','parse_error'}
  assert all(type(v) is int and 0<=v<100000 for v in row['counts'].values())
  for k,vals in row['features'].items():
   assert k.isdecimal() and len(vals)==8
   assert all(type(v) is int and 0<=v<100000 for v in vals[:4])
   assert all(type(v) in [int,float] and math.isfinite(v) and 0<=v<=10**7 for v in vals[4:])
   n+=1
 assert n==15199
 if Path('features_J.json').exists():assert json.loads(Path('features_J.json').read_text())==body
 print('Verified 189 numeric records, 15199 method vectors; optional local re-extraction matched if present.')
if __name__=='__main__':main()
