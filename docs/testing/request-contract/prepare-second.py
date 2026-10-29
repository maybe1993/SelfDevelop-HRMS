"""补验场景前置：只在隔离地址用HTTP创建两单、上级通过一单并驳回一单。"""
import json,pathlib,urllib.request,http.cookiejar
from uuid import uuid4
root=pathlib.Path('/opt/hrms-test-work/request-contract-demo');env=dict(l.split('=',1) for l in (root/'demo.env').read_text().splitlines());base='http://127.0.0.1:18086'
jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,body=None):
 headers={'Origin':base};token=next((c.value for c in jar if c.name=='csrf_token'),None)
 if token:headers['X-CSRF-Token']=token
 if body is not None:headers['Content-Type']='application/json'
 req=urllib.request.Request(base+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
 with opener.open(req) as r:return json.load(r)
def login(name):
 jar.clear();call('/api/v1/auth/login',{'username':name,'password':env['REQUEST_DEMO_PASSWORD']})
login('E002');ids=[]
for day in ['2026-11-02','2026-11-03']:
 body={'request_type':'leave','title':'同名请假验证','request_id':str(uuid4()),'detail':{'leave_type':'personal','start_date':day,'end_date':day,'days':1}}
 ids.append(call('/api/v1/my/requests',body)['instance_id'])
login('emp01');todos=call('/api/v1/my/todo');assert len(todos)==2
for i,todo in enumerate(todos):call('/api/v1/my/todo/'+str(todo['node_id'])+'/act',{'action':'approve' if i==0 else 'reject','comment':'隔离补验前置'})
print(json.dumps({'status':'PASS','precondition_via_http':True,'instances_created':len(set(ids)),'manager_actions':['approve','reject']},indent=2))
