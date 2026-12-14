"""Small arbitrary receipts, no benchmark data, no real requests."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from codec import *
def test():
    for k in (1,8,26):
        for n in (1,2,7,81,126):
            controls=[]
            for j in range(n):
                h=bytes([2])+b'ab'+bytes([j%2])+U32.pack(100+j)+sha(bytes([j//3]))
                cells=tuple(bytes([p,2])+struct.pack('<II',p+1,200+(j%(1+p%5))) for p in range(k))
                controls.append((h,cells))
            ep=endpoint(controls)
            for m in METHODS:
                if m=='raw9' or m in DIRECT:continue
                result=compile_receipts(m,controls)
                assert replay(m,result)==ep
                try:replay(m,result+b'\0')
                except ValueError:pass
                else:raise AssertionError('extra content ignored')
    print('OK')
if __name__=='__main__':test()
