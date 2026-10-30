"""第二单仅用HTTP准备，撤回由Safari员工实际执行。"""
import json,pathlib,urllib.request,http.cookiejar
from uuid import uuid4
env=dict(line.split('=',1) for line in pathlib.Path('/opt/hrms-test-work/request-contract-demo/demo.env').read_text().splitlines())
base='http://127.0.0.1:18086';jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,data):
    h={'Origin':base,'Content-Type':'application/json'}
    token=next((c.value for c in jar if c.name=='csrf_token'),None)
    if token:h['X-CSRF-Token']=token
    with opener.open(urllib.request.Request(base+path,data=json.dumps(data).encode(),headers=h)) as r:return json.load(r)
call('/api/v1/auth/login',{'username':'E002','password':env['REQUEST_DEMO_PASSWORD']})
r=call('/api/v1/my/requests',{'request_type':'leave','title':'预占撤回验证','request_id':str(uuid4()),'detail':{'leave_type':'annual','start_date':'2026-11-03','end_date':'2026-11-03'}})
assert r['status']=='pending'
print('PASS：仅隔离环境HTTP准备第二张年假申请，等待Safari员工撤回。')
