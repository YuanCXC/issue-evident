"""Unit tests for the quantity parser; no benchmark examples or target-runtime calls."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from scan import quantities,channel
def one(s):
 a=quantities(s);assert len(a)==1,(s,a);return a[0]
for a,b in [('1000 ms','1 s'),('24 hours','1 day'),('2 * u.m','200 cm'),('0.01 m','1 cm'),('2500 µs','2.5 ms'),('1 inch','25.4 mm'),('2.54cm','1 in'),('1 mile','1760 yards'),('1 L','1000 mL'),('2048 B','2 KiB'),('2 GHz','2000000 kHz'),('0.5 degree','30 arcmin'),('7200 arcsec','2°'),('2 * units.kg','2000000 mg'),('n_ms = 1500','1.5, unit="s"'),('minutes=2','120 seconds'),('5.2e-3 km','5.2 m'),('-10 mm','-1cm')]:
 x,y=one(a),one(b)
 assert x[3]==y[3] and x[1]!=y[1]and x[2]!=y[2]
for a,b in [('1 MB','1 MiB'),('1 kg','1 m'),('1.1 km','1000 m'),('2 h','120 s')]:
 assert one(a)[3]!=one(b)[3]
for a in ['9', '2.3.1s','1E-30s','500 MBps','2 Kg','1 eV','2.54 rad','1 msus','1.000000000000000001s']:
 assert not quantities(a),a
assert one('0 kg')[2]==0
assert channel('2 s','>>> f()')=='seen'
assert channel('Out[2]: 2 s','In [1]: f()')=='mention'
assert channel('expected: 2 s','')=='need'
assert channel('Actual: 2 s; expected: 3 s','')=='mixed'
assert channel('>>> f(1 * u.s)','')=='mention'
assert channel('2s','')=='mention'
print('UQ1 parser checks OK')
