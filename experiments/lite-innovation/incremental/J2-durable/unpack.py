"""Restore only the fixed observations from this release; refuses to overwrite nonidentical data."""
import base64,hashlib,sys,zlib
from pathlib import Path
here=Path(__file__).resolve().parent
def unpack(directory):
    target=Path(directory)
    target.mkdir(parents=True,exist_ok=True)
    names=('structure.json','summary.json','timings.json')
    expected={x.split()[1]:x.split()[0] for x in (here/'sealed.sha256').read_text().splitlines()}
    assert set(expected)==set(names)
    chunks=sorted(here.glob('timing-??.b64'))
    assert chunks and len(chunks)<16
    body=zlib.decompress(base64.b64decode(b''.join(p.read_bytes().strip() for p in chunks),validate=True))
    for name in names:
        raw=body if name=='timings.json' else (here/name).read_bytes()
        assert hashlib.sha256(raw).hexdigest()==expected[name]
        dest=target/name
        if dest.exists():
            assert dest.read_bytes()==raw
        else:
            with dest.open('xb') as output:
                output.write(raw)
        print(name,expected[name])
if __name__=='__main__':
    assert __debug__
    unpack(sys.argv[1])

