from score import *
from overlap import overlap
if __name__=='__main__':
 import sys
 for line in Path('SHA256SUMS').read_text().splitlines():
  digest,path=line.split('  ');assert h(Path(path).read_bytes())==digest
 intake=Path(sys.argv[1])if len(sys.argv)>1 else Path('../T10-intake')
 t22b=Path(sys.argv[2])if len(sys.argv)>2 else Path('../T22b-intake')
 run();score(intake/'score_only.jsonl');overlap(intake,t22b)
 print('verified',h(Path('results.json').read_bytes()))
