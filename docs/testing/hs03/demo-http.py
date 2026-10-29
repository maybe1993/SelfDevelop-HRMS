"""服务器演示专用：独立客户端签名并通过真实HTTP报送，再经管理接口回读。"""
import json,pathlib,time,hashlib,hmac,urllib.request,urllib.error,http.cookies
root=pathlib.Path('/opt/hrms-test-work/hs03-demo')
env=dict(line.split('=',1) for line in (root/'demo.env').read_text().splitlines())
keys=json.loads(env['ATTENDANCE_IMPORT_CLIENT_KEYS']);base='http://127.0.0.1:18083';path='/api/v1/external/v1/attendance/import/punches'
def call(path,method='GET',body=None,headers=None):
    raw=None if body is None else (body if isinstance(body,bytes) else json.dumps(body,separators=(',',':')).encode())
    h=dict(headers or {})
    if raw is not None:h['Content-Type']='application/json'
    req=urllib.request.Request(base+path,data=raw,method=method,headers=h)
    try:
        with urllib.request.urlopen(req) as r:return r.status,json.load(r),r.headers
    except urllib.error.HTTPError as e:return e.code,json.load(e),e.headers
body={'source_system':'device_a','client_batch_no':'DEMO-001','records':[
    {'external_id':'DEMO-IN','employee_no':'HS03_A','work_date':'2026-10-20','punch_minute':'09:00','punch_type':'punch_in'},
    {'external_id':'DEMO-OUT','employee_no':'HS03_A','work_date':'2026-10-20','punch_minute':'18:00','punch_type':'punch_out'}]}
def send(payload,source='device_a',secret=None):
    raw=json.dumps(payload,separators=(',',':')).encode();ts=str(int(time.time()))
    signed='\n'.join(['HRMS-HMAC-SHA256-V1','POST',path,source,'k1',ts,hashlib.sha256(raw).hexdigest()])
    headers={'X-HRMS-Source':source,'X-HRMS-Key-Id':'k1','X-HRMS-Timestamp':ts,
             'X-HRMS-Signature':hmac.new((secret or keys[source]['k1']).encode(),signed.encode(),hashlib.sha256).hexdigest()}
    return call(path,'POST',raw,headers)
first=send(body);assert first[0]==200 and first[1]['success_rows']==2
replay=send(body);assert replay[0]==200 and replay[1]['duplicate_rows']==2
changed=json.loads(json.dumps(body));changed['records'][0]['punch_minute']='10:00'
conflict=send(changed);assert conflict[0]==409
other=json.loads(json.dumps(body));other['source_system']='device_b'
for record in other['records']:record['employee_no']='HS03_B'
forged=send(other,source='device_b',secret=keys['device_a']['k1']);assert forged[0]==403
second=send(other,source='device_b');assert second[0]==200 and second[1]['success_rows']==2
login=call('/api/v1/auth/login','POST',{'username':'admin','password':env['HS03_DEMO_PASSWORD']});assert login[0]==200
cookies=http.cookies.SimpleCookie()
for value in login[2].get_all('Set-Cookie'):cookies.load(value)
headers={'Cookie':'; '.join(k+'='+v.value for k,v in cookies.items()),'Origin':base,'X-CSRF-Token':cookies['csrf_token'].value}
status=call('/api/v1/attendance/import/batches/'+first[1]['batch_no'],headers=headers);assert status[0]==200 and status[1]['success_rows']==2
employees=call('/api/v1/employees',headers=headers);eid=next(e['id'] for e in employees[1]['items'] if e['employee_no']=='HS03_A')
calc=call('/api/v1/attendance/calculate','POST',{'start_date':'2026-10-20','end_date':'2026-10-20','employee_ids':[eid]},headers);assert calc[0]==200
records=call('/api/v1/attendance/records?start_date=2026-10-20&end_date=2026-10-20',headers=headers);assert records[0]==200
rid=records[1]['items'][0]['id'];detail=call('/api/v1/attendance/records/'+str(rid)+'/detail',headers=headers);assert detail[0]==200
assert len(detail[1]['punches'])==2
assert {r['time'] for r in detail[1]['punches']}=={'09:00','18:00'}
assert {r['source_system'] for r in detail[1]['punches']}=={'device_a'}
# 回读数据结构原样保存在服务器私有文件，仓库只记录去敏断言结果。
p=root/'detail.json';p.write_text(json.dumps(detail[1],ensure_ascii=False));p.chmod(0o600)
print(json.dumps({'status':'PASS','signed_insert':first[0],'inserted_rows':first[1]['success_rows'],'same_batch_retry':replay[0],'duplicate_rows':replay[1]['duplicate_rows'],'changed_content':conflict[0],'source_a_cannot_claim_b':forged[0],'source_b_independent_insert':second[1]['success_rows'],'batch_readback':status[0],'batch_success_rows':status[1]['success_rows'],'attendance_recalculate':calc[0],'daily_record_detail':detail[0],'daily_record_id':rid},ensure_ascii=False,indent=2))
