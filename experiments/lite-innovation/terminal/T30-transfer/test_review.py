from schedule import *
P={'a':[[0,3]],'b':[[0,2]],'c':[[0,1]],'d':[[0,1]],'e':[[0,3]]}
def row(i,r,keys):return dict(iid=i,repo=r,groups=[dict(key=h,mask=1,hi=1)for h in keys])
R=[row('x','A','ab'),row('y','A','c'),row('z','B','de')]
# A:x:a sibling for b, unrelated to A:y:c. Nothing from A may train the position prior of c.
state=Review(R,P);assert np.all(state.expected('full')==.5)
state.pay(0,[1]);p=state.expected('full')
assert p[2]==.5 and p[3]>.5 and state.expected('naive')[1]==2/3 and state.expected('naive')[2]==.5
state.pay(1,[0]);assert state.expected('full')[2]==.5
assert state.count[-1,19+7*4+2,0]==1 and state.count[-1,19+2*4+3,1]==1
state.pay(3,[1]);state.pay(4,[1])
assert np.all(state.count[:-1].sum(axis=0)==state.count[-1])
# Every history in a single repository is ignored for learned cross-repository transitions.
x=Review(R[:2],P);x.pay(0,[1]);x.pay(1,[1]);assert all(x.expected(k)[2]==.5 for k in KINDS if k!='t29')
print('cross-repository isolation, sibling memory, bidirectional pairs: OK')
