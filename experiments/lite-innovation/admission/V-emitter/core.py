"""Local artifact reader; no code from target repositories is executed."""
import os,sys,hashlib,json,random,gzip,re,itertools
from pathlib import Path
sys.path.insert(0,'cache/deps')
from tokenizers import Tokenizer
BASE=Path('cache/runs/s3-function-locator')
P214=BASE/'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
P200=BASE/'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
P194=BASE/'194-s3-behavior-evidence-planning/20261206-bound-verified/packets'
P220=BASE/'220-branch-exchange/20261213-corrected/rows.jsonl'
PIN='7674e774490021bcc6aea71b467d92a869484ae2'
def compact(v):return json.dumps(v,ensure_ascii=False,separators=(',',':'))
def digest(v):return hashlib.sha256(v.encode()).hexdigest()
def lines(card):
 return [(int(m[1]),m[2]) for line in card['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',line))]
def readmap(f):
 r={};
 for line in f.open('r',encoding='utf8'):
  p=json.loads(line);assert p['iid'] not in r;r[p['iid']]=p
 return r
def render(card,pos):
 k=card['key'];rows=lines(card)
 return dict(id='LOC_'+chr(ord('A')+pos),path=k[0],qname=k[1],lines=[a for a,b in rows],source='\n'.join(b for a,b in rows))
class Budget:
 def __init__(self):
  interface=json.loads((BASE/'168-s3-string-ids/20261203T143256-pilot/interface.json').read_text(encoding='utf8'))
  self.instruction=interface['instruction']
  p=Path('cache/tokenizer.json')
  assert hashlib.sha256(p.read_bytes()).hexdigest()=='aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4'
  self.tok=Tokenizer.from_file(str(p))
  self.header='<|im_start|>system\n'+interface['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
  self.end='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
 def count(self,v):return len(self.tok.encode(v,add_special_tokens=False).ids)
 def meter(self,iid,issue,lib,table):
  cards=[render(lib[i],pos) for pos,i in enumerate(table)]
  random.Random('198-source-final-'+iid).shuffle(cards)
  s=self.instruction+compact(dict(issue=issue,candidates=cards))
  return digest(s),self.count(self.header+s+self.end)
class Data:
 def __init__(self):
  self.m=Budget();self.ref=readmap(P214);self.add=readmap(P200);self.check=readmap(P220)
  assert len(self.ref)==299 and self.ref.keys()==self.add.keys()==self.check.keys()
 def packet(self,iid):
  p=json.loads(gzip.decompress((P194/(iid+'.json.gz')).read_bytes()))
  assert p['iid']==iid
  p['issue']=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
  p['library'].extend(self.add[iid]['extra'])
  a=self.ref[iid]['arms']['D']
  p['table']=a['table'];p['estimate']=a['estimate'];p['sha']=a['sha256'];p['facts']=self.ref[iid]['facts']
  p['lib']=p['library'];p['keys']=[tuple(k['key']) for k in p['lib']]
  p['base']=[p['keys'][i] for i in p['table']]
  assert [list(k) for k in p['base']]==self.check[iid]['keys']
  assert len(set(p['base']))==len(p['base']) in (25,26)
  m=self.m.meter(iid,p['issue'],p['lib'],p['table'])
  assert m==(p['sha'],p['estimate']),(iid,m,p['sha'],p['estimate'])
  return p
if __name__=='__main__':
 D=Data()
 n=0
 for iid in D.ref:
  if (P194/(iid+'.json.gz')).exists():
   D.packet(iid);n+=1
 print('Verified',n)
