from ao import *
def run():
 t,o=issue(">>> if a.flag != 'yes':\nExpected: 'new'\nActual: 'old'")
 assert role(single("if a.flag == 'yes':",True),t,o)==-1
 assert role(single("if not a.flag == 'yes':",True),t,o)==1
 assert role(single("while a.flag == 'yes':",True),t,o) is None
 assert role(single("if b.flag == 'yes':",True),t,o) is None
 assert role(single("return 'new'",True),t,o)==-1
 assert role(single("return 'old'",True),t,o)==1
 assert single('if a and not b:',True) is None and single("if f():",True) is None
 t,o=issue("assert a\nassert not a\nExpected: False\nGot: 0")
 assert role(single('assert a',True),t,o) is None and o is None
 fn=all_functions('def foo():\n if not a:\n  return 5\n def other():\n  return 6')['foo'][0]
 assert {n for n,k,_ in certified_statements(fn)}=={2,3}
 print('AO synthetic polarity tests passed.')
if __name__=='__main__':run()
