import json,pathlib,urllib.request,http.cookiejar,sys
assert pathlib.Path('/opt/hrms-test-work/request-contract-demo/demo.env').is_file()
env=dict(line.split('=',1) for line in pathlib.Path('/opt/hrms-test-work/request-contract-demo/demo.env').read_text().splitlines())
base='http://127.0.0.1:18086';jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,data):
 h={'Origin':base,'Content-Type':'application/json'}
 token=next((c.value for c in jar if c.name=='csrf_token'),None)
 if token:h['X-CSRF-Token']=token
 with opener.open(urllib.request.Request(base+path,data=json.dumps(data).encode(),headers=h)) as r:return json.load(r)
call('/api/v1/auth/login',{'username':'admin','password':env['REQUEST_DEMO_PASSWORD']})
if sys.argv[1]=='init':
 r=call('/api/v1/attendance/calculate',{'start_date':'2026-10-01','end_date':'2026-10-31'});assert r['computed_days']==62
 print('PASS：隔离HTTP准备62条日报，等待Safari创建跨夜班。')
elif sys.argv[1]=='prepare-night':
 call('/api/v1/attendance/schedule/assign',{'items':[{'employee_id':2,'work_date':'2026-10-31','shift_id':3}]})
 r=call('/api/v1/attendance/import/punches',{'source_system':'SHIFT-DEMO','client_batch_no':'SHIFT-NIGHT-1','mapping_version':'v1','records':[{'external_id':'shift-in','employee_no':'E002','work_date':'2026-10-31','punch_minute':1320,'punch_type':'punch_in'},{'external_id':'shift-out','employee_no':'E002','work_date':'2026-10-31','punch_minute':1860,'punch_type':'punch_out'}]});assert r['success_rows']==2,r
 print('PASS：隔离HTTP指定E002当日班次并准备两条跨夜打卡，等待Safari重算。')
elif sys.argv[1]=='prepare-multi':
 r=call('/api/v1/attendance/shifts',{'code':'SHIFT-MULTI','name':'多班段保留演示','start_minute':540,'end_minute':1080,'segments':[{'start':'09:00','end':'12:00','kind':'work'},{'start':'13:00','end':'18:00','kind':'work'}]})
 assert r['id']==4 and r['standard_minutes']==480,r
 print('PASS：仅隔离HTTP准备未分配的多班段班次，等待Safari编辑名称。')
else:raise ValueError('unsupported stage')
