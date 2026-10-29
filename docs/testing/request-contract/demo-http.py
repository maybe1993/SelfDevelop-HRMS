"""隔离网络请求：同单重试、内容冲突与重提伪造；口令只读私有环境。"""
import json,pathlib,urllib.request,urllib.error,http.cookiejar
root=pathlib.Path('/opt/hrms-test-work/request-contract-demo');env=dict(l.split('=',1) for l in (root/'demo.env').read_text().splitlines())
rows=json.loads((root/'baseline.json').read_text());base='http://127.0.0.1:18086';jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,body):
 headers={'Origin':base,'Content-Type':'application/json'};token=next((c.value for c in jar if c.name=='csrf_token'),None)
 if token:headers['X-CSRF-Token']=token
 req=urllib.request.Request(base+path,data=json.dumps(body).encode(),headers=headers)
 try:
  with opener.open(req) as r:return r.status,json.load(r)
 except urllib.error.HTTPError as e:return e.code,json.load(e)
assert call('/api/v1/auth/login',{'username':'E002','password':env['REQUEST_DEMO_PASSWORD']})[0]==200
f=rows[0]['form'];details={k:v for k,v in f.items() if k in ['leave_type','start_date','end_date','days','start_time','end_time','note']}
body={'request_type':'leave','title':f['title'],'request_id':f['_request']['client_request_id'],'detail':details}
r=call('/api/v1/my/requests',body);assert r[0]==201 and r[1]['idempotent'] and r[1]['instance_id']==rows[0]['id']
body['detail']['days']='2';conflict=call('/api/v1/my/requests',body);assert conflict[0]==409
rejected=next(r for r in rows if r['status']=='rejected')
forged=call('/api/v1/my/requests/'+str(rejected['id'])+'/resubmit',{'detail':{'applicant_employee_id':99999}});assert forged[0]==422
print(json.dumps({'status':'PASS','network_retry':r[0],'same_instance':True,'changed_content':conflict[0],'resubmit_identity_forgery':forged[0]},indent=2))
