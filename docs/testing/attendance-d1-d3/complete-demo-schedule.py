"""仅隔离演示：回读缺排班失败后结果，再通过管理接口补齐休息班。"""
import json,pathlib,urllib.request,http.cookiejar
v=dict(l.split('=',1) for l in pathlib.Path('/opt/hrms-test-work/attendance-d1-d3-demo/demo.env').read_text().splitlines())
base='http://127.0.0.1:18085';jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,body=None):
 headers={'Origin':base}
 if body is not None:
  headers['Content-Type']='application/json'
  token=next((c.value for c in jar if c.name=='csrf_token'),None)
  if token:headers['X-CSRF-Token']=token
 req=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
 with opener.open(req) as r:return json.load(r)
call('/api/v1/auth/login',{'username':'admin','password':v['ATTENDANCE_DEMO_PASSWORD']})
qs='/api/v1/attendance/records?start_date=2026-10-01&end_date=2026-10-31'
old=call(qs)['items'];assert len(old)==1 and old[0]['actual_minutes']==123 and old[0]['leave_minutes']==1440
people=call('/api/v1/employees')['items'];eid=next(e['id'] for e in people if e['employee_no']=='DEMO_B')
sid=next(s['id'] for s in call('/api/v1/attendance/shifts') if s['code']=='R')
result=call('/api/v1/attendance/schedule/assign',{'items':[{'employee_id':eid,'work_date':'2026-10-25','shift_id':sid}]})
after=call(qs)['items'];assert old==after
print(json.dumps({'status':'PASS','failed_recalculation_preserved_old_rows':len(old),'old_actual_minutes':123,'old_leave_minutes':1440,'schedule_completed_via_api':result,'old_rows_still_unchanged':True},ensure_ascii=False,indent=2))
