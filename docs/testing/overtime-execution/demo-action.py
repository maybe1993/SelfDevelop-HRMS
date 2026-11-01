"""仅隔离HTTP准备原始日报，后续启用和重算由Safari实际操作。"""
import json,pathlib,urllib.request,http.cookiejar
p=pathlib.Path('/opt/hrms-test-work/request-contract-demo/demo.env');assert p.is_file()
env=dict(x.split('=',1) for x in p.read_text().splitlines())
base='http://127.0.0.1:18086';jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,data):
 h={'Origin':base,'Content-Type':'application/json'}
 token=next((c.value for c in jar if c.name=='csrf_token'),None)
 if token:h['X-CSRF-Token']=token
 with opener.open(urllib.request.Request(base+path,data=json.dumps(data).encode(),headers=h)) as r:return json.load(r)
call('/api/v1/auth/login',{'username':'admin','password':env['REQUEST_DEMO_PASSWORD']})
r=call('/api/v1/attendance/calculate',{'start_date':'2026-11-01','end_date':'2026-11-30'});assert r['computed_days']==30
print('PASS：仅隔离HTTP准备30条旧口径日报，等待Safari保存版本、启用和重算。')
