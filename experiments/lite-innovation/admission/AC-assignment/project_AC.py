"""Projection of frozen AA action indices only, not outcomes."""
from bench import *
BASE_ARMS=('near','interval','two_near','two_interval','Q','prior_top','full')
def extract(r):return {i:{n:a['arms'][n]['swaps'] for n in BASE_ARMS} for i,a in sorted(r.items())}
def seal(r):
 return digest(compact([[i,*[a['arms'][n] for n in BASE_ARMS]] for i,a in sorted(r.items())]))
if __name__=='__main__':
 path=Path(sys.argv[1])/'results/AA.jsonl'
 assert filehash(path)=='c81e88b766819ce1570f129dea6a81c6a75231129e8b4c93daebac09e085818f'
 r=readmap(path)
 assert len(r)==263 and all(i not in SKIP and not is_prior(i) for i in r)
 Path('actions_AC.json').write_text(compact(extract(r))+'\n')
 Path('parent_AC.sha256').write_text(seal(r)+'\n')
