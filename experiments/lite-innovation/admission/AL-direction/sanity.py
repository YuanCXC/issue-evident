from al import *
assert split_name('getFileID')==('get','file','id')
assert split_name('_set_file_id')==('set','file','id')
assert roles('Decoding fails.')=={'decode'}
assert roles('client.decode(item) fails; code did not work.')==set()
assert roles('error in the \x60write\x60 operation')==set()
assert roles('The read_cache function fails.')==set()
assert roles('Cannot read or write material.')=={'read','write'}
assert roles('We read a report. Something else failed.')==set()
p=dict(keys=[('p','A.get_file'),('p','A.set_file'),('q','A.set_file'),('p','B.set_file'),('p','A.forget_file'),('p','A.other_loads'),('p','A.other_dumps')],bound=range(7))
assert sorted(x[0] for x in sibling(p))==[(0,1),(5,6)]
print('AL synthetic checks passed.')
