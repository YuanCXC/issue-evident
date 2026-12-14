from cleancheck import *
import sys
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 if '--refit'in sys.argv:
  import replay
  replay.run()
 check();aux()
 print('Verified.')
