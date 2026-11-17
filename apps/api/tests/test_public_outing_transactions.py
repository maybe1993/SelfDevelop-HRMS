"""公出来源事务专项：独立真实会话、可观测锁等待、写入后故障回滚。仅隔离库。"""
import asyncio,json
from uuid import uuid4
import pytest,pytest_asyncio
from sqlalchemy import select,delete,func,text
from sqlalchemy.exc import IntegrityError
from app.models.approval import FlowTemplate,FlowTemplateVersion,FlowInstance,FlowNodeInstance,FlowActionLog,FlowCC,PublicOutingApprovalEffect
from app.models.attendance import AttendanceSpecial,AttendanceChange
from tests.test_request_contract import concurrent_requests,DETAILS
from tests.test_hs02_sessions import accounts

@pytest_asyncio.fixture
async def public_outing_transactions(concurrent_requests):
 s=concurrent_requests
 async with s.factory() as db:
  t=FlowTemplate(business_type='outing',name='事务专项-'+str(uuid4()),status='published');db.add(t);await db.flush()
  v=FlowTemplateVersion(template_id=t.id,version=1,definition={'nodes':[{'id':'review','type':'approval','approver_rule':{'type':'specified_user','user_ids':[s.aid]}},{'id':'end','type':'end'}],'config':{'auto_pass_same_person':False}},variables=[])
  db.add(v);await db.flush();t.current_version_id=v.id;await db.commit();tid,vid=t.id,v.id
 async def create():
  employee,_=await s.login();a,_=await s.login(is_admin=True);b,_=await s.login(is_admin=True)
  r=await employee.post('/api/v1/my/requests',json={'request_type':'outing','title':'加班事务专项','request_id':str(uuid4()),'detail':DETAILS['outing']});assert r.status_code==201,r.text
  iid=r.json()['instance_id']
  async with s.factory() as db:
   node=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid))).scalar_one()
   return a,b,iid,node.id
 s.create_public_outing=create
 try:yield s
 finally:
  async with s.factory() as db:
   ids=select(FlowInstance.id).where(FlowInstance.template_version_id==vid)
   records=select(AttendanceSpecial.id).where(AttendanceSpecial.approval_instance_id.in_(ids))
   await db.execute(delete(AttendanceChange).where(AttendanceChange.special_record_id.in_(records)))
   await db.execute(delete(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.instance_id.in_(ids)))
   await db.execute(delete(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id.in_(ids)))
   for model in (FlowActionLog,FlowCC,FlowNodeInstance):await db.execute(delete(model).where(model.instance_id.in_(ids)))
   await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id==vid))
   t=await db.get(FlowTemplate,tid);t.current_version_id=None;await db.flush()
   await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id==vid));await db.delete(t);await db.commit()

async def counters(s,iid,nid):
 async with s.factory() as db:
  inst=await db.get(FlowInstance,iid);node=await db.get(FlowNodeInstance,nid)
  rec=(await db.execute(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))).scalar_one_or_none()
  effect=await db.get(PublicOutingApprovalEffect,iid)
  changes=(await db.execute(select(func.count(AttendanceChange.id)).where(AttendanceChange.special_record_id==rec.id))).scalar_one() if rec else 0
  logs=(await db.execute(select(func.count(FlowActionLog.id)).where(FlowActionLog.instance_id==iid,FlowActionLog.action=='approve'))).scalar_one()
  return {'instance':inst.status,'node':node.status,'actions':inst.action_count,'approve_logs':logs,'record_id':rec.id if rec else None,'record_status':rec.status if rec else None,'receipt':effect is not None,'changes':changes,'cancel_reason':effect.cancel_reason if effect else None,'cancelled':bool(effect.cancelled_at) if effect else False}

async def observe_wait(s,first_pid):
 async def poll():
  while True:
   async with s.factory() as db:
    rows=(await db.execute(text("SELECT pid,wait_event FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND :p=ANY(pg_blocking_pids(pid))"),{'p':first_pid})).all()
   if rows:
    assert rows[0][0]!=first_pid
    print(json.dumps({'proof':'POSTGRES_LOCK_WAIT','holder_pid':first_pid,'waiter_pid':rows[0][0],'wait_event':rows[0][1]}));return
   await asyncio.sleep(.02)
 await asyncio.wait_for(poll(),timeout=10)

@pytest.mark.asyncio
async def test_parallel_final_approval_blocks_then_writes_once(public_outing_transactions,monkeypatch):
 import app.services.public_outing_completion as service
 s=public_outing_transactions;a,b,iid,nid=await s.create_public_outing();original=service.complete_public_outing
 entered,release=asyncio.Event(),asyncio.Event();pids=[]
 async def paused(db,inst):
  row=await original(db,inst);pids.append((await db.execute(text('SELECT pg_backend_pid()'))).scalar_one());entered.set();await release.wait();return row
 monkeypatch.setattr(service,'complete_public_outing',paused)
 first=asyncio.create_task(a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}));second=None
 try:
  await asyncio.wait_for(entered.wait(),10)
  second=asyncio.create_task(b.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}))
  await observe_wait(s,pids[0])
 finally:
  release.set()
  results=await asyncio.wait_for(asyncio.gather(*(t for t in (first,second) if t is not None),return_exceptions=True),15)
 assert sorted(r.status_code for r in results)==[200,404],[r.text for r in results]
 c=await counters(s,iid,nid);assert c['instance']==c['node']=='approved' and c['actions']==c['approve_logs']==1 and c['changes']==0 and c['receipt']
 print(json.dumps({'proof':'PARALLEL_APPROVAL_SINGLE_EFFECT','result':c}))

@pytest.mark.asyncio
async def test_parallel_cancel_preserves_first_reason_once(public_outing_transactions,monkeypatch):
 import app.services.public_outing_completion as service
 s=public_outing_transactions;a,b,iid,nid=await s.create_public_outing();r=await a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'});assert r.status_code==200,r.text
 rid=(await counters(s,iid,nid))['record_id'];original=service.cancel;entered,release=asyncio.Event(),asyncio.Event();pids=[]
 async def paused(db,*args):
  result=await original(db,*args)
  if not entered.is_set():pids.append((await db.execute(text('SELECT pg_backend_pid()'))).scalar_one());entered.set();await release.wait()
  return result
 monkeypatch.setattr(service,'cancel',paused)
 first=asyncio.create_task(a.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'第一次并发取消'}));second=None
 try:
  await asyncio.wait_for(entered.wait(),10);second=asyncio.create_task(b.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'第二次并发取消'}));await observe_wait(s,pids[0])
 finally:
  release.set()
  results=await asyncio.wait_for(asyncio.gather(*(t for t in (first,second) if t is not None),return_exceptions=True),15)
 assert [r.status_code for r in results]==[200,200] and sum(r.json()['idempotent'] for r in results)==1,[r.text for r in results]
 c=await counters(s,iid,nid);assert c['instance']=='approved' and c['record_status']=='cancelled' and c['changes']==0 and c['cancel_reason']=='第一次并发取消'
 print(json.dumps({'proof':'PARALLEL_CANCEL_SINGLE_CHANGE','result':c}))

@pytest.mark.asyncio
@pytest.mark.parametrize('after_flush',[False,True])
async def test_storage_failure_approval_rolls_back_then_retry(public_outing_transactions,monkeypatch,after_flush):
 import app.services.public_outing_completion as service
 s=public_outing_transactions;a,b,iid,nid=await s.create_public_outing();original=service.complete_public_outing
 async def broken(db,inst):
  if after_flush:await original(db,inst)
  raise IntegrityError('isolated public outing failure',{},Exception('isolated'))
 monkeypatch.setattr(service,'complete_public_outing',broken)
 with pytest.raises(IntegrityError):await a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})
 c=await counters(s,iid,nid);assert c['instance']==c['node']=='pending' and c['actions']==c['approve_logs']==c['changes']==0 and not c['receipt'] and c['record_id'] is None
 monkeypatch.setattr(service,'complete_public_outing',original);r=await b.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'});assert r.status_code==200,r.text
 c=await counters(s,iid,nid);assert c['changes']==0 and c['actions']==c['approve_logs']==1 and c['receipt']
 print(json.dumps({'proof':'APPROVAL_FAILURE_RETRY','after_all_flush':after_flush,'result':c}))

@pytest.mark.asyncio
async def test_storage_failure_cancel_rolls_back_then_retry(public_outing_transactions,monkeypatch):
 import app.services.public_outing_completion as service
 s=public_outing_transactions;a,b,iid,nid=await s.create_public_outing();assert (await a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'})).status_code==200
 rid=(await counters(s,iid,nid))['record_id'];original=service.cancel
 async def broken(db,row,actor,reason):
  await original(db,row,actor,reason);raise IntegrityError('isolated public cancellation failure',{},Exception('isolated'))
 monkeypatch.setattr(service,'cancel',broken)
 with pytest.raises(IntegrityError):await a.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'失败不能保留此原因'})
 c=await counters(s,iid,nid);assert c['record_status']=='approved' and c['changes']==0 and c['cancel_reason'] is None and not c['cancelled']
 monkeypatch.setattr(service,'cancel',original);r=await b.post(f'/api/v1/attendance/public-outing-records/{rid}/cancel',json={'reason':'重试成功原因'});assert r.status_code==200,r.text
 c=await counters(s,iid,nid);assert c['record_status']=='cancelled' and c['changes']==0 and c['cancel_reason']=='重试成功原因'
 print(json.dumps({'proof':'CANCELLATION_FAILURE_RETRY','result':c}))
