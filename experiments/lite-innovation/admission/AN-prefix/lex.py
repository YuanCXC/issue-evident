import keyword,re
STOP=set(keyword.kwlist)|set('self cls args kwargs true false none data object set dict list raise main python import file line files from into test tests any other code name module model method error iss use does not when how running with class return print show try need key default can the then than you what issue have this one only that some will all input else match for would function called like also version out now which but first current new and type except call to str bool value string int private using your type are date was get has where here use see two test these getattr path isinstance result class new value start end all other __init__ init index __call__ update __new__ length float len run example expected actual same its else before after check following'.split())
RX=re.compile(r'[A-Za-z_]\w*',re.ASCII)
CALL=re.compile(r'(?<!\w)([a-zA-Z_]\w*)\s*\(')
def words(s):
 return {a for w in RX.findall(s.lower().replace('-','_')) if len(a:=w.strip('_'))>=3 and a not in STOP}
