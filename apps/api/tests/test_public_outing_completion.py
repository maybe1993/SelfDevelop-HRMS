"""公出可信来源的事务、范围、锁定与不改变考勤保护；仅服务器隔离库。"""
from copy import deepcopy
from datetime import date
import pytest,pytest_asyncio
from sqlalchemy import select,func
from app.models.approval import FlowInstance,FlowTemplate,FlowTemplateVersion,PublicOutingApprovalEffect,FlowNodeInstance
from app.models.attendance import AttendanceSpecial,AttendanceChange,PunchRecord,DailyAttendance
from app.models.attendance_lock import AttendanceLock,AttendanceLockEvent
from app.services.public_outing_completion import complete_public_outing,CompletionError
from tests.test_approval_completion import completion,act
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample

@pytest_asyncio.fixture
async def public(completion):
 s=completion
 async def create(kind='outing',nodes=None):
  v=await s.db.scalar(select(FlowTemplateVersion).join(FlowTemplate,FlowTemplate.id==FlowTemplateVersion.template_id).where(FlowTemplate.business_type==kind))
  v.definition=dict(nodes=nodes if nodes is not None else [dict(id='review',type='approval',approver_rule=dict(type='specified_user',user_ids=[s.user.id])),dict(id='end',type='end')],config=dict(auto_pass_same_person=False,auto_pass_approved=False))
  await s.db.flush();body=s.body(kind);r=await s.client.post('/api/v1/my/requests',json=body);return r,body
 s.create_public=create
 yield s

async def count(s,model):return await s.db.scalar(select(func.count()).select_from(model))

@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['outing','business_trip'])
async def test_source_once_cancel_and_self_read_no_attendance_effect(public,kind):
 s=public;r,b=await s.create_public(kind);assert r.status_code==201,r.text;iid=r.json()['instance_id']
 before=[await count(s,m) for m in (AttendanceChange,PunchRecord,DailyAttendance)]
 assert await count(s,PublicOutingApprovalEffect)==0
 r=await act(s,iid);assert r.status_code==200 and r.json()['status']=='approved',r.text
 inst=await s.db.get(FlowInstance,iid)
 for _ in range(2):await complete_public_outing(s.db,inst)
 row=await s.db.scalar(select(AttendanceSpecial));rid=row.id
 assert row.special_type==kind and row.hours is None and row.destination==b['detail']['destination']
 assert await count(s,PublicOutingApprovalEffect)==1
 assert [await count(s,m) for m in (AttendanceChange,PunchRecord,DailyAttendance)]==before
 source=await s.client.get(f'/api/v1/attendance/public-outing-records/{rid}/source');assert source.status_code==200 and source.json()['verified'],source.text
 own=await s.client.get(f'/api/v1/my/requests/{iid}/public-outing-source');assert own.status_code==200 and own.json()['verified'] and not own.json()['can_cancel'],own.text
 r=await s.client.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'测试取消'});assert r.status_code==200,r.text
 r=await s.client.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'再次点击'});assert r.status_code==200 and r.json()['idempotent'],r.text
 await complete_public_outing(s.db,inst);await s.db.flush();await s.db.refresh(row)
 assert row.status=='cancelled' and inst.status=='approved'
 effect=await s.db.get(PublicOutingApprovalEffect,iid);await s.db.refresh(effect);assert effect.cancel_reason=='测试取消'
 assert [await count(s,m) for m in (AttendanceChange,PunchRecord,DailyAttendance)]==before

@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['outing','business_trip'])
@pytest.mark.parametrize('nodes',[[],[{'id':'end','type':'end'}]])
async def test_auto_completion_same_source(public,kind,nodes):
 s=public;r,b=await s.create_public(kind,nodes);assert r.status_code==201 and r.json()['status']=='approved',r.text
 replay=await s.client.post('/api/v1/my/requests',json=b);assert replay.status_code==201 and replay.json()['idempotent']
 assert await count(s,PublicOutingApprovalEffect)==1

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['source','content','identity','legacy'])
async def test_bad_sources_rollback_whole_approval(public,bad):
 s=public;r,_=await s.create_public();iid=r.json()['instance_id'];inst=await s.db.get(FlowInstance,iid)
 if bad=='identity':s.user.employee_id=s.people[1].id
 elif bad=='legacy':inst.idempotency_key='old:'+s.prefix
 else:
  f=deepcopy(inst.form_snapshot)
  if bad=='source':f['_request']['source_id']='broken'
  else:f['destination']='changed'
  inst.form_snapshot=f
 await s.db.commit();r=await act(s,iid);assert r.status_code==409,r.text
 inst=await s.db.get(FlowInstance,iid);assert inst.status=='pending' and inst.action_count==0
 assert await count(s,PublicOutingApprovalEffect)==await count(s,AttendanceSpecial)==0

@pytest.mark.asyncio
async def test_rejected_withdrawn_and_history_do_not_backfill(public):
 s=public;r,_=await s.create_public();iid=r.json()['instance_id'];assert (await act(s,iid,'reject')).status_code==200
 assert await count(s,AttendanceSpecial)==0
 r,_=await s.create_public();iid2=r.json()['instance_id'];assert (await s.client.post(f'/api/v1/my/requests/{iid2}/withdraw',json={})).status_code==200
 assert await count(s,AttendanceSpecial)==0
 inst=await s.db.get(FlowInstance,iid);inst.status='approved';await s.db.flush()
 with pytest.raises(CompletionError,match='历史已通过'):await complete_public_outing(s.db,inst)

@pytest.mark.asyncio
@pytest.mark.parametrize('stage',['approval','cancel'])
async def test_locked_period_blocks_approval_and_cancel(public,stage):
 s=public;r,_=await s.create_public();iid=r.json()['instance_id'];eid=s.people[0].id;actor=s.actor
 if stage=='cancel':assert (await act(s,iid)).status_code==200
 row=await s.db.scalar(select(AttendanceSpecial));rid=row.id if row else None
 lock=AttendanceLock(name=s.prefix+'锁定',employee_ids=[eid],start_date=date(2026,11,2),end_date=date(2026,11,2),created_by=actor,reason='测试锁定')
 s.db.add(lock);await s.db.flush();s.db.add(AttendanceLockEvent(lock_id=lock.id,action='locked',actor_id=actor,reason='测试保护'));await s.db.commit()
 r=await act(s,iid) if stage=='approval' else await s.client.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'测试取消'})
 assert r.status_code==409,r.text
 inst=await s.db.get(FlowInstance,iid)
 if stage=='approval':assert inst.status=='pending' and inst.action_count==0 and await count(s,AttendanceSpecial)==0
 else:
  effect=await s.db.get(PublicOutingApprovalEffect,iid);assert effect.cancelled_at is None

@pytest.mark.asyncio
async def test_other_user_cannot_read_self_source(public):
 s=public;r,_=await s.create_public();iid=r.json()['instance_id'];assert (await act(s,iid)).status_code==200
 s.actor+=100000
 r=await s.client.get(f'/api/v1/my/requests/{iid}/public-outing-source');assert r.status_code in (403,404),r.text

@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['outing','business_trip'])
async def test_new_source_does_not_change_timing_blockers_old_or_bad_still_blocks(public,kind):
 from app.services.overtime_execution import blockers
 s=public;eid=s.people[0].id
 old=AttendanceSpecial(employee_id=eid,special_type=kind,start_date=date(2026,11,2),end_date=date(2026,11,2),start_minute=0,end_minute=1440,status='approved')
 s.db.add(old);await s.db.flush()
 before=await blockers(s.db,[eid],date(2026,11,2),date(2026,11,3));assert before
 r,_=await s.create_public(kind);iid=r.json()['instance_id'];assert (await act(s,iid)).status_code==200
 assert await blockers(s.db,[eid],date(2026,11,2),date(2026,11,3))==before
 effect=await s.db.get(PublicOutingApprovalEffect,iid);row=await s.db.get(AttendanceSpecial,effect.special_record_id);row.destination='损坏内容';await s.db.flush()
 after=await blockers(s.db,[eid],date(2026,11,2),date(2026,11,3));assert len(after[(eid,date(2026,11,2))])==2
