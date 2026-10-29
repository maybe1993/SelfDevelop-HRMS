"""仅服务器隔离演示：准备需要额度核对的第二张单，管理员最终动作由Safari执行。"""
import json, pathlib, urllib.request, http.cookiejar
from uuid import uuid4
env=dict(line.split('=',1) for line in pathlib.Path('/opt/hrms-test-work/request-contract-demo/demo.env').read_text().splitlines())
jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
base='http://127.0.0.1:18086'
def call(path,data=None):
    headers={'Origin':base,'Content-Type':'application/json'}
    token=next((c.value for c in jar if c.name=='csrf_token'),None)
    if token:headers['X-CSRF-Token']=token
    req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers=headers)
    with opener.open(req) as response:return json.load(response)
call('/api/v1/auth/login',{'username':'E002','password':env['REQUEST_DEMO_PASSWORD']})
result=call('/api/v1/my/requests',{'request_type':'leave','title':'额度核对拦截验证','request_id':str(uuid4()),'detail':{'leave_type':'personal','start_date':'2026-11-05','end_date':'2026-11-05','days':'1'}})
assert result['status']=='pending'
jar.clear();call('/api/v1/auth/login',{'username':'emp01','password':env['REQUEST_DEMO_PASSWORD']})
node=next(n for n in call('/api/v1/my/todo') if n['instance_id']==result['instance_id'])
result=call('/api/v1/my/todo/'+str(node['node_id'])+'/act',{'action':'approve'})
assert result['status']=='pending'
print('PASS：HTTP准备额度核对申请，直属上级已处理；等待Safari执行管理员最终批准。')
