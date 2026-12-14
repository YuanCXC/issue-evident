"""Checked disk generation. One complete ordered index plus low-priority LRU history."""
from collections import Counter
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
from time import process_time_ns as cpu,perf_counter_ns as wall
from engine import ARMS,LOCAL,MEMO,Index,split
from reference import digest,pack,sources

GEN=32*1024*1024
VERSION='J3:I1:1:'+sys.implementation.cache_tag+':'+sys.version.split()[0]
def physical(p):
    return p.stat().st_blocks*512 if p.exists() else 0

def read_cache(blob,expected,arm,repo):
    assert 32<len(blob)<=GEN and len(expected)==64
    data=memoryview(blob)[:-32]
    assert blob[-32:].hex()==expected and sha256(data).digest()==blob[-32:]
    pos=blob.index(b'\n')
    header=json.loads(blob[:pos])
    version,variant,source,length,checksum=header
    assert version==VERSION and variant==arm and source[0]==repo
    pos+=1
    assert 0<length<len(data)-pos
    core=data[pos:pos+length]
    assert digest(core)==checksum
    return source,core,checksum,pos+length

def restore(blob,core,offset):
    end=blob.index(b'\n',offset)
    location,slots=json.loads(blob[offset:end])
    start=end+1
    state={}
    for h,n,fail,dups,at,length,auxlen in slots:
        assert h not in state and length>0 and auxlen>=0
        if at==-1:
            block=blob[start:start+length]
            start+=length
        else:
            assert 0<=at<=len(core)-length
            block=bytes(core[at:at+length])
        extra=blob[start:start+auxlen]
        start+=auxlen
        state[h]=(block,n,fail,dups,extra)
    assert start==len(blob)-32 and set(location.values())<=state.keys()
    return state,location

def encode(arm,source,index,checksum,active,inactive,paths,m):
    prefix=pack([VERSION,arm,source,len(index),checksum])+b'\n'
    while True:
        slots=[]
        trailing=io.BytesIO()
        for h,entry in inactive.items():
            data,n,fail,dups,aux=entry
            slots.append([h,n,fail,dups,-1,len(data),len(aux)])
            trailing.write(data)
            trailing.write(aux)
        for h,(entry,at) in active.items():
            data,n,fail,dups,aux=entry
            slots.append([h,n,fail,dups,at,len(data),len(aux)])
            trailing.write(aux)
        table=pack([paths,slots])+b'\n'
        excess=len(prefix)+len(index)+len(table)+trailing.tell()+32-GEN
        if excess<=0:
            break
        # Dicts keep insertion order: discard history, never current indexed data.
        assert inactive,'active index exceeds budget'
        for key in list(inactive):
            block,_,_,_,aux=inactive.pop(key)
            m['evicted_old_files']+=1
            excess-=len(block)+len(aux)
            if excess<=0:
                break
    m['retained_history_entries']=len(inactive)
    m['active_sha_slots']=len(active)
    m['auxiliary_bytes']=sum(x[-1] for x in slots)
    m['directory_bytes']=len(table)+len(prefix)+32
    payload=b''.join((prefix,index,table,trailing.getvalue()))
    h=sha256(payload).digest()
    return payload+h,h.hex()

def persist(p,blob,m):
    assert len(blob)<=GEN
    stage=p.with_suffix('.pending')
    prior=physical(p)
    with stage.open('xb') as f:
        assert f.write(blob)==len(blob)
        f.flush()
        os.fsync(f.fileno())
    new=physical(stage)
    assert prior<=GEN and new<=GEN
    m['cache_write_bytes']=len(blob)
    m['disk_overlap_bytes']=prior+new
    m['disk_generation_bytes']=new
    m['file_fsync']=1
    os.replace(stage,p)
    m['renames']=1
    fd=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
        m['dir_fsync']=1
    finally:
        os.close(fd)

def worker(a,folder):
    """The fresh process has one request, one allowed archive and at most one prior state."""
    before=cpu()
    request=(folder/'request.json').read_bytes()
    row,arm,expected=json.loads(request)
    assert arm in ARMS and split.cache_info().currsize==0
    assert '/' not in row['iid'] and '..' not in row['iid']
    source=[row['repo'],row['commit'],row['snapshot'],row['sha']]
    m,t=Counter(),Counter()
    m['request_bytes']=len(request)
    f=folder/'index.bin'
    start=cpu()
    raw=(a/(row['iid']+'.tgz')).read_bytes()
    m['archive_bytes']=len(raw)
    t['read_archive']=cpu()-start
    start=cpu()
    assert digest(raw)==row['sha']
    t['hash_archive']=cpu()-start
    write_wall=0
    def finish(index_hash,seal):
        t['rest_in_worker']=cpu()-before-sum(t.values())
        assert min(t.values())>=0
        print(json.dumps(dict(sha=index_hash,seal=seal,counts=m,timers=t,write_wall_ns=write_wall),separators=(',',':')),flush=True)
    state,locations={},{}
    assert f.exists()==bool(expected)
    if expected and arm!='rebuild':
        start=cpu()
        assert f.stat().st_size<=GEN
        blob=f.read_bytes()
        m['cache_read_bytes']=len(blob)
        t['cache_read']=cpu()-start
        start=cpu()
        old,core,checksum,where=read_cache(blob,expected,arm,row['repo'])
        m['state_checks']+=1
        t['cache_verify']=cpu()-start
        if source==old:
            m['exact_repeat']=1
            m['serialized_bytes']=len(core)
            m['state_bytes']=len(blob)
            m['disk_overlap_bytes']=m['disk_generation_bytes']=physical(f)
            finish(checksum,expected)
            return
        start=cpu()
        state,locations=restore(blob,core,where)
        del blob,core
        m['prior_slots']=len(state)
        t['cache_restore']=cpu()-start
    start=cpu()
    files,m['source_bytes']=sources(raw,row)
    del raw
    m['files']=len(files)
    t['unpack']=cpu()-start
    start=cpu()
    members=[(p,b,digest(b)) for p,b in files]
    del files
    t['source_hash']=cpu()-start
    start=cpu()
    engine=Index(arm,state,locations,m,t)
    t['memo_setup']=cpu()-start
    active,paths={},{}
    index=io.BytesIO()
    index.write(pack(source[:3])+b'\n')
    start=cpu()
    for p,b,h in members:
        item=state.get(h)
        if item is not None:
            m['history_file_hits']+=1
            m['history_file_bytes']+=len(b)
        elif h in active:
            item=active[h][0]
            m['within_snapshot_file_hits']+=1
        else:
            item=engine.compute(p,b)
        data,n,fail,dups,aux=item
        m['functions']+=n
        m['failures']+=fail
        m['duplicate_names']+=dups
        index.write(b'['+pack(p)+b',"'+h.encode()+b'",')
        if arm!='rebuild':
            active[h]=(item,index.tell())
            if arm in LOCAL or arm in MEMO:
                paths[p]=h
        index.write(data)
        index.write(b']\n')
    del members,engine
    for h in active:
        state.pop(h,None)
    m['word_hits'],m['word_misses'],_,m['word_slots']=split.cache_info()
    split.cache_clear()
    result=index.getvalue()
    m['serialized_bytes']=len(result)
    t['build_other']=cpu()-start-t['parse']-t['old_decode']
    start=cpu()
    checksum=digest(result)
    blob,seal=encode(arm,source,result,checksum,active,state,paths,m)
    m['state_bytes']=len(blob)
    t['pack_checksums']=cpu()-start
    start=cpu()
    w=wall()
    persist(f,blob,m)
    write_wall=wall()-w
    t['atomic_write_fsync']=cpu()-start
    finish(checksum,seal)

