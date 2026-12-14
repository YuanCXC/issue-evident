from score import *
import sys
if __name__=='__main__':
 root=Path(sys.argv[1])if len(sys.argv)>1 else Path('../T10-intake')
 for line in Path('SHA256SUMS').read_text().splitlines():
  h,f=line.split('  ');assert sha(Path(f).read_bytes())==h
 run();assess(root/'score_only.jsonl')
 print('verified',sha(Path('results.json').read_bytes()))
