"""仅隔离HTTP准备初始工资草稿，或准备锁定后的请假撤销；后续操作用Safari。"""
import json,pathlib,urllib.request,http.cookiejar
from uuid import uuid4
env=dict(line.split('=',1) for line in pathlib.Path('/opt/hrms-test-work/request-contract-demo/demo.env').read_text().splitlines())
base='http://127.0.0.1:18086';jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,data):
    h={'Origin':base,'Content-Type':'application/json'}
    token=next((c.value for c in jar if c.name=='csrf_token'),None)
    if token:h['X-CSRF-Token']=token
    with opener.open(urllib.request.Request(base+path,data=json.dumps(data).encode(),headers=h)) as r:return json.load(r)

import sys
from decimal import Decimal
call('/api/v1/auth/login',{'username':'admin','password':env['REQUEST_DEMO_PASSWORD']})
assert sys.argv[1]=='init'
r=call('/api/v1/attendance/calculate',{'start_date':'2026-10-01','end_date':'2026-10-31'})
assert r['computed_days']==62
r=call('/api/v1/payroll/calculate',{'scheme_id':1,'period':'2026-10'})
assert r['employee_count']==2 and Decimal(r['total_net'])==2000
r=call('/api/v1/attendance/monthly-report/generate?period=2026-10',{})
assert r['count']==2,r
print('PASS：隔离基线62条日报、工资草稿2000、两人月报；待Safari打卡导入。')
