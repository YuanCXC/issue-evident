from sensitivity import *
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 assert sha('input.jsonl')=='f5064202646c08cf43a6b7961678eba6c915c51bf12bb06c91f55ea5d60ddae8'
 check();runcheck()
