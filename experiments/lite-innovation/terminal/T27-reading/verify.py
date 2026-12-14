"""Offline paired replay; anchored run reuses the same scripts and frozen key lists."""
import os,sys,argparse,shutil,tempfile
from pathlib import Path
from score import *
HERE=Path(__file__).resolve().parent
def verify(a):
 reload=[Path(p).resolve()for p in a.rebuild]if a.rebuild else []
 os.chdir(HERE)
 for ln in Path('SHA256SUMS').read_text().splitlines():
  v,f=ln.split('  ');assert sha(f)==v,f
 if reload:
  from project import build
  build(*reload)
 if a.refit:
  from fit import train
  train()
 run();score()
 print('primary verified',sha('results.json'))
 with tempfile.TemporaryDirectory(prefix='readcost-')as t:
  for p in HERE.iterdir():
   if p.is_file():shutil.copyfile(p,Path(t)/p.name)
  for p in (HERE/'anchor').iterdir():
   if p.is_file():shutil.copyfile(p,Path(t)/p.name)
  os.chdir(t)
  if reload:
   from anchor.bind import main
   main(HERE/'numeric.z64',*reload[:2])
  if a.refit:train()
  run();score()
  print('anchor verified',sha('results.json'))
  os.chdir(HERE)
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--refit',action='store_true');p.add_argument('--rebuild',nargs=3,metavar=('PACKETS','ARCHIVES','T23_NUMERIC'));verify(p.parse_args())
