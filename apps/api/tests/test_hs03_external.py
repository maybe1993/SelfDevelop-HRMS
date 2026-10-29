"""外部导入完整应用测试：签名、真实持久化、重复、来源与并发；仅隔离库。"""
import asyncio,json,secrets,time,hmac,hashlib
from datetime import datetime,timezone
from types import SimpleNamespace
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import select,delete,func
from app.models.system import Employee
from app.models.attendance import PunchRecord,AttendanceImportBatch
from tests.test_hs02_sessions import accounts
PATH='/api/v1/external/v1/attendance/import/punches'

@pytest_asyncio.fixture
async def stream(accounts,monkeypatch):
    from app.core import config
    from app import main
    from app.api import attendance
    s=accounts;prefix='hs03_'+secrets.token_hex(5)
    a,b=prefix+'a',prefix+'b';ka,kb=secrets.token_hex(32),secrets.token_hex(32)
    settings=config.get_settings().model_copy(update={'ATTENDANCE_IMPORT_ENABLED':True,
        'ATTENDANCE_IMPORT_CLIENT_IDS':[a,b], 'ATTENDANCE_IMPORT_SHARED_SECRET':ka,
        'ATTENDANCE_IMPORT_CLIENT_KEYS':{a:{'k1':SecretStr(ka)},b:{'k1':SecretStr(kb)}}})
    monkeypatch.setattr(config,'get_settings',lambda:settings);monkeypatch.setattr(main,'get_settings',lambda:settings)
    monkeypatch.setattr(attendance,'get_settings',lambda:settings,raising=False)
    async with s.factory() as db:
        emp=Employee(employee_no=prefix,name='隔离导入员工',hire_date=datetime(2025,1,1,tzinfo=timezone.utc),status='active')
        db.add(emp);await db.commit();eid=emp.id
    def payload(batch='batch',record='punch',minute='09:00',source=a):
        return {'source_system':source,'client_batch_no':batch,'records':[{'external_id':record,'employee_no':prefix,'work_date':'2026-10-20','punch_minute':minute,'punch_type':'punch_in'}]}
    def signed(body,source=a,key='k1',secret=ka,timestamp=None,path=PATH):
        raw=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode() if not isinstance(body,bytes) else body
        ts=str(int(time.time()) if timestamp is None else timestamp)
        value='\n'.join(['HRMS-HMAC-SHA256-V1','POST',path,source,key,ts,hashlib.sha256(raw).hexdigest()])
        sig=hmac.new(secret.encode(),value.encode(),hashlib.sha256).hexdigest()
        return raw,{'X-HRMS-Source':source,'X-HRMS-Key-Id':key,'X-HRMS-Timestamp':ts,'X-HRMS-Signature':sig,'Content-Type':'application/json'}
    async def send(body=None,**kwargs):
        c=s.client();c.headers.pop('Origin',None);raw,headers=signed(body or payload(),**kwargs)
        return await c.post(PATH,content=raw,headers=headers)
    try:yield SimpleNamespace(s=s,a=a,b=b,ka=ka,kb=kb,settings=settings,eid=eid,payload=payload,signed=signed,send=send)
    finally:
        async with s.factory() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id==eid))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system.in_([a,b])))
            await db.execute(delete(Employee).where(Employee.id==eid));await db.commit()

@pytest.mark.asyncio
async def test_signed_without_browser_cookie_really_persists(stream):
    x=stream;r=await x.send();assert r.status_code==200,r.text
    assert r.json()['success_rows']==1
    async with x.s.factory() as db:
        rows=list((await db.execute(select(PunchRecord).where(PunchRecord.employee_id==x.eid))).scalars())
        assert len(rows)==1 and rows[0].source_system==x.a and rows[0].punch_minute==540
        batch=await db.get(AttendanceImportBatch,rows[0].import_batch_id)
        assert batch.success_rows==1 and batch.status=='success'

@pytest.mark.asyncio
@pytest.mark.parametrize('attack',['wrong_key','wrong_secret','expired','future','huge_time','tamper','wrong_path','body_source','other_source','cookie','origin','missing_signature','disabled','legacy_shared'])
async def test_external_auth_fails_closed(stream,attack):
    x=stream;body=x.payload();kwargs={};extra={}
    if attack=='wrong_key':kwargs['key']='unknown'
    if attack=='wrong_secret':kwargs['secret']='bad'
    if attack=='expired':kwargs['timestamp']=int(time.time())-600
    if attack=='future':kwargs['timestamp']=int(time.time())+600
    if attack=='huge_time':kwargs['timestamp']=10**80
    if attack=='wrong_path':kwargs['path']='/api/v1/attendance/import/punches'
    if attack=='body_source':body['source_system']=x.b
    if attack=='other_source':kwargs['source']=x.b;body['source_system']=x.b
    if attack=='disabled':x.settings.ATTENDANCE_IMPORT_ENABLED=False
    if attack=='legacy_shared':x.settings.ATTENDANCE_IMPORT_CLIENT_KEYS={}
    raw,headers=x.signed(body,**kwargs)
    if attack=='tamper':raw=raw.replace(b'09:00',b'10:00')
    if attack=='missing_signature':headers.pop('X-HRMS-Signature')
    if attack=='cookie':headers['Cookie']='session_id=isolated';headers['Origin']='https://session.test'
    if attack=='origin':headers['Origin']='https://session.test'
    c=x.s.client();c.headers.pop('Origin',None)
    r=await c.post(PATH,content=raw,headers=headers);assert r.status_code==403,(attack,r.text)
    async with x.s.factory() as db:assert (await db.execute(select(func.count(PunchRecord.id)).where(PunchRecord.employee_id==x.eid))).scalar_one()==0

@pytest.mark.asyncio
async def test_batch_retry_and_changed_body_conflict(stream):
    x=stream;a=await x.send();b=await x.send();c=await x.send(x.payload(minute='10:00'))
    assert a.status_code==b.status_code==200 and b.json()['duplicate_rows']==1
    assert c.status_code==409,c.text
    async with x.s.factory() as db:
        assert (await db.execute(select(func.count(PunchRecord.id)).where(PunchRecord.employee_id==x.eid))).scalar_one()==1
        assert (await db.execute(select(PunchRecord.punch_minute).where(PunchRecord.employee_id==x.eid))).scalar_one()==540

@pytest.mark.asyncio
async def test_sources_and_key_rotation_are_independent(stream):
    x=stream;assert (await x.send()).status_code==200
    assert (await x.send(x.payload(source=x.b),source=x.b,secret=x.kb)).status_code==200
    x.settings.ATTENDANCE_IMPORT_CLIENT_KEYS[x.a]['k2']=SecretStr(secrets.token_hex(32))
    k2=x.settings.ATTENDANCE_IMPORT_CLIENT_KEYS[x.a]['k2'].get_secret_value()
    assert (await x.send(x.payload(batch='rotation',record='new'),key='k2',secret=k2)).status_code==200
    del x.settings.ATTENDANCE_IMPORT_CLIENT_KEYS[x.a]['k1']
    assert (await x.send(x.payload(batch='revoked',record='no'))).status_code==403
    assert (await x.send(x.payload(source=x.b,batch='still',record='yes'),source=x.b,secret=x.kb)).status_code==200

@pytest.mark.asyncio
async def test_concurrent_same_batch_and_conflicting_record(stream):
    x=stream
    a,b=await asyncio.gather(x.send(),x.send());assert a.status_code==b.status_code==200
    c,d=await asyncio.gather(x.send(x.payload(batch='c',record='race',minute='09:00')),x.send(x.payload(batch='d',record='race',minute='10:00')))
    assert sorted([c.status_code,d.status_code])==[200,409],(c.text,d.text)
    async with x.s.factory() as db:assert (await db.execute(select(func.count(PunchRecord.id)).where(PunchRecord.employee_id==x.eid))).scalar_one()==2

@pytest.mark.asyncio
async def test_bad_rows_count_once_and_conflicts_do_not_partially_write(stream):
    x=stream;body=x.payload();body['records'].append({'external_id':'bad','employee_no':'missing','work_date':'bad','punch_minute':'bad'})
    r=await x.send(body);assert r.status_code==200
    assert (r.json()['success_rows'],r.json()['failed_rows'],r.json()['total_rows'])==(1,1,2)
    body=x.payload(batch='conflict',record='new');body['records'].append(x.payload(minute='10:00')['records'][0])
    r=await x.send(body);assert r.status_code==409
    async with x.s.factory() as db:assert (await db.execute(select(func.count(PunchRecord.id)).where(PunchRecord.employee_id==x.eid))).scalar_one()==1

@pytest.mark.asyncio
async def test_browser_csrf_still_required_and_cannot_claim_device_source(stream):
    x=stream;c,r=await x.s.login(is_admin=True);assert r.status_code==200
    c.headers.pop('Origin',None);c.headers.pop('X-CSRF-Token',None);c.cookies.delete('csrf_token')
    denied=await c.post('/api/v1/attendance/import/punches',json=x.payload());assert denied.status_code==403
    c,r=await x.s.login(is_admin=True)
    denied=await c.post('/api/v1/attendance/import/punches',json=x.payload());assert denied.status_code==403

@pytest.mark.asyncio
@pytest.mark.parametrize('bad_body',[b'not json',b'\xff',b'{"records":[]}'])
async def test_signed_invalid_json_is_a_plain_input_error(stream,bad_body):
    x=stream;r=await x.send(bad_body);assert r.status_code==422,r.text

@pytest.mark.asyncio
async def test_manual_records_are_never_overwritten(stream):
    x=stream;assert (await x.send()).status_code==200
    async with x.s.factory() as db:
        row=(await db.execute(select(PunchRecord).where(PunchRecord.employee_id==x.eid))).scalar_one()
        row.manually_corrected=True;row.punch_minute=541;await db.commit()
    r=await x.send(x.payload(batch='new'));assert r.status_code==409
    async with x.s.factory() as db:
        row=(await db.execute(select(PunchRecord).where(PunchRecord.employee_id==x.eid))).scalar_one()
        assert row.manually_corrected and row.punch_minute==541

@pytest.mark.asyncio
async def test_same_record_inside_request_and_batch_name_collisions(stream):
    x=stream;body=x.payload(batch='B a');body['records']*=2
    r=await x.send(body);assert r.status_code==200 and (r.json()['success_rows'],r.json()['duplicate_rows'])==(1,1)
    r2=await x.send(x.payload(batch='B_a',record='other'));assert r2.status_code==200
    assert r.json()['batch_no']!=r2.json()['batch_no']

@pytest.mark.asyncio
async def test_partial_retry_keeps_errors_and_legacy_batch_is_not_guessed(stream):
    x=stream;body=x.payload();body['records'].append({'external_id':'bad'})
    first=await x.send(body);again=await x.send(body)
    assert first.status_code==again.status_code==200
    assert again.json()['failed_rows']==1 and again.json()['duplicate_rows']==1 and again.json()['errors']==first.json()['errors']
    async with x.s.factory() as db:
        batch=(await db.execute(select(AttendanceImportBatch).where(AttendanceImportBatch.source_system==x.a))).scalar_one()
        batch.request_hash=None;await db.commit()
    assert (await x.send(body)).status_code==409

@pytest.mark.parametrize('invalid',['duplicate_secret','short_secret','too_many_versions','reserved_source'])
def test_import_settings_reject_unsafe_keys_without_printing_secret(invalid):
    from app.core.config import Settings,get_settings
    args=get_settings().model_dump();secret='q'*32
    keys={'a':{'v1':secret},'b':{'v1':'r'*32}}
    if invalid=='duplicate_secret':keys['b']['v1']=secret
    if invalid=='short_secret':keys['a']['v1']='short'
    if invalid=='too_many_versions':keys['a'].update({'v2':'s'*32,'v3':'t'*32})
    if invalid=='reserved_source':keys={'browser_csv':{'v1':secret}}
    args.update(ATTENDANCE_IMPORT_ENABLED=True,ATTENDANCE_IMPORT_CLIENT_KEYS=keys)
    with pytest.raises(ValueError) as error:Settings(**args)
    assert secret not in str(error.value)


@pytest.mark.asyncio
async def test_verified_source_is_derived_when_body_omits_it(stream):
    x=stream;body=x.payload();body.pop('source_system')
    r=await x.send(body);assert r.status_code==200,r.text
    again=await x.send();assert again.status_code==200 and again.json()['duplicate_rows']==1
