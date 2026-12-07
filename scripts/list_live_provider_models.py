import json, urllib.request, importlib.util
p=r'__PROXY_HOME__\proxy.py'
s=importlib.util.spec_from_file_location('p',p); m=importlib.util.module_from_spec(s); s.loader.exec_module(m)
def get(url, auth):
 r=urllib.request.Request(url,headers={'Authorization':auth,'Accept':'application/json','User-Agent':'route-audit'})
 with urllib.request.urlopen(r,timeout=20) as x: return [i['id'] for i in json.load(x).get('data',[]) if isinstance(i,dict) and isinstance(i.get('id'),str)]
ol=get(m.OPENLIMITS_BASE+'/models','Bearer '+m.openlimits_key())
oc=get(m.OPENCODE_BASE+'/models','Bearer '+open(r'__PROXY_HOME__\agnes_client_key.txt',encoding='utf-8').read().strip())
print('OPENLIMITS MODELS')
for x in sorted(ol): print(x)
print('OPENLIMITS MODELS SHARING BASENAME WITH OPENCODE')
for x in sorted(ol):
 bare=x.split('/',1)[-1]
 if bare in oc: print(x,'<->',bare)

