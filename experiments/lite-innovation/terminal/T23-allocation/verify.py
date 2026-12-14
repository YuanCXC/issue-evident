from score import *
from sensitivity import report
import sys
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  h,p=line.split('  ');assert sha(p)==h,p
 if '--refit' in sys.argv:
  from fit import fit
  fit(Path(sys.argv[sys.argv.index('--refit')+1]))
 score();report()
 if '--paired'in sys.argv:
  for v in unpack('paired.z64'):print(dump(v))
 print('verified',sha('results.json'))
