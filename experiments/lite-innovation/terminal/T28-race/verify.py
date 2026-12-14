"""Offline re-ranking and paired scoring, with optional fit or line-incidence reconstruction."""
from score import *
from execute import predict
import argparse
if __name__=='__main__':
 p=argparse.ArgumentParser()
 p.add_argument('--refit',action='store_true')
 p.add_argument('--rebuild',nargs=2,metavar=('PACKETS','SNAPSHOTS'));a=p.parse_args()
 for s in Path('SHA256SUMS').read_text().splitlines():
  x,f=s.split('  ');assert sha(f)==x
 if a.rebuild:
  from binding import main
  main(Path('anchored.z64'),*map(Path,a.rebuild))
 if a.refit:
  from learn import train
  train()
 predict();score()
 print('verified',sha('results.json'))
