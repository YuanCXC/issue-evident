"""J4 independent retrieval, not text reconstruction. The trusted directory seal is out-of-band."""
from pathlib import Path
import gzip,os,sqlite3,struct
import zstandard as zstd
from reference import project,endpoint,sha

METHODS=('raw9','gzip9','zstd3','zstd9','zstd19','sqlite9','rowdict','trie','coldict','packed','shared')
DIRECT=('gzip9','zstd3','zstd9','zstd19','sqlite9')
CAP=64<<20
U32=struct.Struct('<I');U16=struct.Struct('<H')
REC=struct.Struct('<32sI32s32s')
def require(x):
    if not x:raise ValueError('archive integrity')
def frame(raw,ep):return U32.pack(len(raw))+raw+ep
def header(m):return b'J4a'+bytes([METHODS.index(m)])+U16.pack(177)
def variants(values):
    d={};idx=bytes(d.setdefault(v,len(d)) for v in values)
    return list(d),idx
def prefix(roles):
    cells={};nodes={};body=[];leaves=[]
    for h,seq in roles:
        prev=0
        for c in seq:
            idx=cells.setdefault(c,len(cells))
            k=(prev,idx)
            if k not in nodes:nodes[k]=len(nodes)+1;body.append(struct.pack('<HH',*k))
            prev=nodes[k]
        leaves.append(U16.pack(prev))
    return U16.pack(len(cells))+b''.join(cells)+U16.pack(len(nodes))+b''.join(body+leaves)
def columns(m,roles):
    streams=[];seen={}
    for j,col in enumerate(zip(*(cells for h,cells in roles),strict=True)):
        distinct,pat=variants(col);n=len(distinct);assert n<128
        ref=False;v=b''
        if n>1:
            if m=='packed':
                depth=(n-1).bit_length()
                v=sum(x<<(depth*z) for z,x in enumerate(pat)).to_bytes((depth*len(pat)+7)//8,'little')
            elif m=='shared' and pat in seen:
                ref=True;v=bytes([seen[pat]])
            else:v=pat
            seen.setdefault(pat,j)
        streams.append(bytes([n+(128 if ref else 0)])+b''.join(distinct)+v)
    return b''.join(streams)
def compile_receipts(m,roles):
    header=bytes((len(roles),len(roles[0][1])))+b''.join(h for h,c in roles)
    if m=='trie':body=prefix(roles)
    elif m=='rowdict':
        rows,pat=variants(b''.join(c) for h,c in roles)
        body=bytes([len(rows)])+b''.join(rows)+pat
    else:body=columns(m,roles)
    return header+body
class Cursor:
    def __init__(self,data):
        self.data=data;self.i=0
    def take(self,n):
        i=self.i;self.i+=n;return self.data[i:i+n]
    def one(self):
        self.i+=1;return self.data[self.i-1]
    def two(self):
        self.i+=2;return U16.unpack_from(self.data,self.i-2)[0]
    def cell(self):
        return self.take(2+self.data[self.i+1]*4)

def replay(m,p):
    r=Cursor(p);n=r.one();k=r.one()
    heads=[r.take(38+p[r.i]) for _ in range(n)]
    if m=='trie':
        words=[r.cell() for _ in range(r.two())]
        nodes=[b'']
        for _ in range(r.two()):nodes.append(nodes[r.two()]+words[r.two()])
        rows=[nodes[r.two()] for _ in heads]
    elif m=='rowdict':
        table=[b''.join(r.cell() for _ in range(k)) for _ in range(r.one())]
        rows=[table[x] for x in r.take(n)]
    else:
        pats=[];cols=[]
        for j in range(k):
            code=r.one();a=code&127
            words=[r.cell() for _ in range(a)]
            if a==1:pat=bytes(n);col=words*n
            else:
                if code>127:pat=pats[r.one()]
                elif m=='packed':
                    depth=(a-1).bit_length();mask=(1<<depth)-1
                    stream=int.from_bytes(r.take((depth*n+7)//8),'little')
                    pat=bytes((stream>>(depth*z))&mask for z in range(n))
                else:pat=r.take(n)
                col=[words[q] for q in pat]
            pats.append(pat);cols.append(col)
        rows=[b''.join(parts) for parts in zip(*cols,strict=True)]
    require(r.i==len(p))
    return p[:2]+b''.join(h+line for h,line in zip(heads,rows,strict=True))
def compress(m,raw,roles,ep,z):
    if m=='raw9':return z.compress(raw)
    payload=frame(raw,ep if m in DIRECT else compile_receipts(m,roles))
    if m=='gzip9':return gzip.compress(payload,9,mtime=0)
    return z.compress(payload)
def restore(m,buf,z):
    plain=gzip.decompress(buf) if m=='gzip9' else z.decompress(buf,max_output_size=1<<20)
    if m=='raw9':return frame(plain,endpoint(project(plain)))
    if m in DIRECT:return plain
    a=4+U32.unpack_from(plain)[0]
    return plain[:a]+replay(m,plain[a:])

def build(m,data,d):
    assert m in METHODS
    z=zstd.ZstdCompressor(level={'zstd3':3,'zstd19':19}.get(m,9))
    db=None;meta=bytearray(header(m));f=d/'data'
    if m=='sqlite9':
        db=sqlite3.connect(f)
        db.executescript('PRAGMA page_size=1024; PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; CREATE TABLE q (k BLOB PRIMARY KEY, v BLOB NOT NULL) WITHOUT ROWID; BEGIN IMMEDIATE;')
    else:out=f.open('xb')
    for key,raw in data.items():
        roles=project(raw);ep=endpoint(roles)
        buf=compress(m,raw,roles,ep,z)
        meta.extend(REC.pack(key,len(buf),sha(key+buf),sha(key+frame(raw,ep))))
        if db:db.execute('INSERT INTO q VALUES(?,?)',(key,buf))
        else:out.write(buf)
    if db:
        db.commit();db.close()
        with f.open('rb') as stream:os.fsync(stream.fileno())
    else:out.flush();os.fsync(out.fileno());out.close()
    with (d/'index').open('xb') as g:g.write(meta);g.flush();os.fsync(g.fileno())
    fd=os.open(d,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)
    fs=[p.stat() for p in d.iterdir()]
    assert len(fs)==2
    size=sum(s.st_size for s in fs)+32;allocated=sum(s.st_blocks*512 for s in fs)+32
    assert size<=CAP and allocated<=CAP
    return dict(anchor=sha(meta).hex(),size=size,allocated=allocated,index=len(meta)+32)

class Reader:
    def __init__(self,d,m,anchor):
        meta=(d/'index').read_bytes();h=header(m)
        require(sha(meta).hex()==anchor and meta.startswith(h))
        self.z=zstd.ZstdDecompressor();self.m=m;self.idx={}
        offset=0
        for k,n,packed,logical in REC.iter_unpack(meta[len(h):]):
            self.idx[k]=(offset,n,packed,logical);offset+=n
        require(len(self.idx)==177)
        f=d/'data';self.db=None
        if m=='sqlite9':
            self.db=sqlite3.connect(f.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
            self.db.executescript('PRAGMA query_only=ON; PRAGMA mmap_size=0; PRAGMA cache_size=-1024;')
        else:
            require(f.stat().st_size==offset)
            self.fd=os.open(f,os.O_RDONLY)
    def get(self,k):
        return self.accept(k,self.fetch(k))
    def fetch(self,k):
        start,n,packed,logical=self.idx[k]
        return self.db.execute('SELECT v FROM q WHERE k=?',(k,)).fetchone()[0] if self.db else os.pread(self.fd,n,start)
    def accept(self,k,p):
        start,n,packed,logical=self.idx[k]
        require(len(p)==n and sha(k+p)==packed)
        out=restore(self.m,p,self.z)
        require(sha(k+out)==logical)
        return out
    def close(self):
        if self.db:self.db.close()
        else:os.close(self.fd)
