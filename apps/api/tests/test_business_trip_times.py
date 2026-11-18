"""申报时刻、旧摘要兼容、重放与模式保护；隔离库。"""
from copy import deepcopy
from datetime import date
from uuid import uuid4
import pytest
from sqlalchemy import select
from app.models.approval import FlowInstance,PublicOutingApprovalEffect
from app.models.attendance import AttendanceSpecial
from app.models.attendance_lock import AttendanceLock,AttendanceLockEvent
from app.services.request_contract import normalize_detail,payload_hash,retry_key
from app.services.public_outing_completion import values
from tests.test_public_outing_completion import public
from tests.test_approval_completion import completion,act
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample
LEGACY=dict(destination='隔离目的地',start_date='2026-11-02',end_date='2026-11-03')
TIMED=dict(**LEGACY,time_mode='specified',start_time='22:00',end_time='00:00')

def test_legacy_exact_shape_and_minutes():
 assert normalize_detail('business_trip',LEGACY)==LEGACY
 assert values('business_trip',1,1,LEGACY)['end_minute']==1440
 assert values('business_trip',1,1,TIMED)['end_minute']==0

@pytest.mark.parametrize('patch',[{'time_mode':None},{'start_time':None},{'end_time':None},{'start_time':'24:00'},{'end_time':'24:00'},{'end_date':'2026-11-02','end_time':'22:00'},{'end_date':'2026-11-02','end_time':'06:00'},{'time_mode':'date'}])
def test_invalid_times(patch):
 with pytest.raises(ValueError):normalize_detail('business_trip',dict(TIMED,**patch))

@pytest.mark.parametrize('missing',['time_mode','start_time','end_time'])
def test_partial_time_mode_cannot_fall_back(missing):
 d=dict(TIMED);d.pop(missing)
 with pytest.raises(ValueError):normalize_detail('business_trip',d)

@pytest.mark.asyncio
async def test_new_date_only_refused_but_exact_legacy_replay_and_resubmit(public):
 s=public;r,b=await s.create_public('business_trip');iid=r.json()['instance_id'];inst=await s.db.get(FlowInstance,iid)
 # 合成旧代码保存的原单，非通过新接口绕过必填。
 f=deepcopy(inst.form_snapshot)
 for k in ('time_mode','start_time','end_time'):f.pop(k)
 digest=payload_hash('business_trip',b['title'],LEGACY,s.people[0].id)
 f['_request']['payload_hash']=digest;inst.form_snapshot=f;await s.db.commit()
 b['detail']=LEGACY
 replay=await s.client.post('/api/v1/my/requests',json=b);assert replay.status_code==201 and replay.json()['idempotent'],replay.text
 b['request_id']=str(uuid4());bad=await s.client.post('/api/v1/my/requests',json=b);assert bad.status_code==422,bad.text
 await act(s,iid,'reject')
 bad=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={'detail':TIMED});assert bad.status_code==422,bad.text
 ok=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={});assert ok.status_code==200,ok.text
 assert (await act(s,iid)).status_code==200
 effect=await s.db.get(PublicOutingApprovalEffect,iid);assert effect.detail==LEGACY
 row=await s.db.get(AttendanceSpecial,effect.special_record_id);assert row.start_minute==0 and row.end_minute==1440

@pytest.mark.asyncio
async def test_timed_resubmit_and_midnight_lock_end_date(public):
 s=public;r,_=await s.create_public('business_trip');iid=r.json()['instance_id']
 await act(s,iid,'reject')
 for patch in ({'time_mode':None},{'start_time':None},{'end_time':'24:00'}):
  r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={'detail':patch});assert r.status_code==422,r.text
 r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={});assert r.status_code==200,r.text
 lock=AttendanceLock(name=s.prefix+'零点末日锁定',employee_ids=[s.people[0].id],start_date=date(2026,11,3),end_date=date(2026,11,3),created_by=s.actor,reason='核对结束日期')
 s.db.add(lock);await s.db.flush();s.db.add(AttendanceLockEvent(lock_id=lock.id,action='locked',actor_id=s.actor,reason='隔离测试'));await s.db.commit()
 r=await act(s,iid);assert r.status_code==409,r.text
 assert await s.db.get(PublicOutingApprovalEffect,iid) is None
