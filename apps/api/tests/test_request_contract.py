"""申请契约与可信身份；仅隔离 PostgreSQL 合成资料。"""
from copy import deepcopy
from uuid import uuid4
import pytest,pytest_asyncio
from sqlalchemy import select,func
from app.models.approval import FlowTemplate,FlowTemplateVersion,FlowInstance,FlowNodeInstance
from tests.test_hs01_scope import sample,PERMISSIONS
from tests.portal_cookie_fixtures import login_existing_portal_user
DETAILS={
 'leave':{'leave_type':'personal','start_date':'2026-11-02','end_date':'2026-11-02','days':1},
 'overtime':{'ot_date':'2026-11-02','start_time':'18:00','end_time':'20:00','hours':2,'ot_kind':'workday'},
 'business_trip':{'time_mode':'specified','start_time':'22:00','end_time':'00:00','destination':'隔离目的地','start_date':'2026-11-02','end_date':'2026-11-03'},
 'outing':{'destination':'隔离现场','date':'2026-11-02','start_time':'09:00','end_time':'11:00'},
 'compensatory':{'date':'2026-11-02','hours':4},
 'makeup':{'date':'2026-11-02','punch_type':'punch_in','time':'09:00'},
}
@pytest_asyncio.fixture
async def requests_sample(sample):
 s=sample
 from dataclasses import replace
 from datetime import date,timedelta
 from app.models.system import User
 from app.models.attendance import AttendanceShift,ShiftSchedule
 from app.main import app
 from app.api.deps import get_current_principal
 user=User(username=s.prefix+'request',employee_id=s.people[0].id,password_hash='unused',status='active');s.db.add(user);await s.db.flush()
 old_scope=s.set_scope;old_principal=app.dependency_overrides[get_current_principal]
 def set_scope(*args,**kw):
  old_scope(*args,**kw);principal=old_principal()
  override=lambda:replace(principal,user_id=user.id)
  app.dependency_overrides[get_current_principal]=override
  from tests.trusted_attendance_client import register_trusted_override
  register_trusted_override(s.client,override)
 s.set_scope=set_scope;s.set_scope('self',permissions=PERMISSIONS|frozenset({'portal:access'}))
 shift=AttendanceShift(code=s.prefix+'shift',name='八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');s.db.add(shift);await s.db.flush()
 for n in range(8):s.db.add(ShiftSchedule(employee_id=s.people[0].id,work_date=date(2026,11,1)+timedelta(days=n),shift_id=shift.id))
 await s.db.flush()
 for kind in DETAILS:
  t=FlowTemplate(business_type=kind,name='隔离'+kind,status='published');s.db.add(t);await s.db.flush()
  v=FlowTemplateVersion(template_id=t.id,version=1,definition={'nodes':[{'id':'review','type':'approval','approver_rule':{'type':'specified_user','user_ids':[999]}},{'id':'end','type':'end'}],'config':{'auto_pass_same_person':False}},variables=[])
  s.db.add(v);await s.db.flush();t.current_version_id=v.id
 await s.db.flush()
 def body(kind='leave',**kw):return dict(request_type=kind,title='同名申请',detail=deepcopy(DETAILS[kind]),request_id=str(uuid4()),**kw)
 s.body=body
 await login_existing_portal_user(s,user,actor_id=user.id,employee_id=s.people[0].id)
 yield s
@pytest.mark.asyncio
@pytest.mark.parametrize('kind',[kind for kind in DETAILS if kind != 'compensatory'])
async def test_valid_requests_keep_title_and_unique_source(requests_sample,kind):
 s=requests_sample;body=s.body(kind);r=await s.client.post('/api/v1/my/requests',json=body);assert r.status_code==201,r.text
 inst=await s.db.get(FlowInstance,r.json()['instance_id']);assert inst.form_snapshot['title']==body['title']
 assert inst.form_snapshot['applicant_employee_id']==s.people[0].id
 assert inst.form_snapshot['_request']['client_request_id']==body['request_id']
 assert inst.business_id=='myreq-'+inst.form_snapshot['_request']['source_id']
 r=await s.client.get('/api/v1/my/requests');assert r.json()[0]['title']==body['title']
@pytest.mark.asyncio
@pytest.mark.parametrize('key',['applicant_employee_id','applicant_name','employee_id','user_id','request_type','status','_definition','_request'])
async def test_reserved_fields_rejected_before_flow(requests_sample,key):
 s=requests_sample;b=s.body();b['detail'][key]=s.people[3].id
 r=await s.client.post('/api/v1/my/requests',json=b);assert r.status_code==422,r.text
 assert (await s.db.execute(select(func.count(FlowInstance.id)))).scalar_one()==0
@pytest.mark.asyncio
@pytest.mark.parametrize('kind,patch',[
 ('leave',{'start_date':'2026-02-30'}),('leave',{'days':-1}),('overtime',{'hours':'NaN'}),
 ('business_trip',{'end_date':'2026-01-01'}),('outing',{'start_time':'99:00'}),('makeup',{'punch_type':'invalid'}),
])
async def test_invalid_business_contract_never_starts(requests_sample,kind,patch):
 s=requests_sample;b=s.body(kind);b['detail'].update(patch)
 r=await s.client.post('/api/v1/my/requests',json=b);assert r.status_code==422,r.text
 assert (await s.db.execute(select(func.count(FlowInstance.id)))).scalar_one()==0
@pytest.mark.asyncio
async def test_same_title_distinct_request_and_retry_conflict(requests_sample):
 s=requests_sample;a=s.body();b=s.body();b['detail']['start_date']=b['detail']['end_date']='2026-11-03'
 ra=await s.client.post('/api/v1/my/requests',json=a);rb=await s.client.post('/api/v1/my/requests',json=b)
 assert ra.status_code==rb.status_code==201 and ra.json()['instance_id']!=rb.json()['instance_id']
 replay=await s.client.post('/api/v1/my/requests',json=a);assert replay.status_code==201 and replay.json()['idempotent'] and replay.json()['instance_id']==ra.json()['instance_id']
 b['request_id']=a['request_id'];bad=await s.client.post('/api/v1/my/requests',json=b);assert bad.status_code==409
 rows=(await s.db.execute(select(FlowInstance))).scalars().all();assert len({v.business_id for v in rows})==2
@pytest.mark.asyncio
async def test_legacy_without_request_id_uses_content_not_title(requests_sample):
 s=requests_sample;a=s.body();a.pop('request_id');b=deepcopy(a);b['detail']['start_date']=b['detail']['end_date']='2026-11-03'
 ra=await s.client.post('/api/v1/my/requests',json=a);rb=await s.client.post('/api/v1/my/requests',json=b)
 assert ra.status_code==rb.status_code==201 and ra.json()['instance_id']!=rb.json()['instance_id']
 assert (await s.client.post('/api/v1/my/requests',json=a)).json()['idempotent']
@pytest.mark.asyncio
async def test_long_title_and_normalized_retry(requests_sample):
 s=requests_sample;b=s.body();b['title']='申请'*64
 r=await s.client.post('/api/v1/my/requests',json=b);assert r.status_code==201,r.text
 b['detail']['days']='1.00'
 r2=await s.client.post('/api/v1/my/requests',json=b);assert r2.status_code==201 and r2.json()['instance_id']==r.json()['instance_id'] and r2.json()['idempotent']
@pytest.mark.asyncio
async def test_resubmit_cannot_replace_identity_and_valid_change_is_preserved(requests_sample):
 s=requests_sample;b=s.body();r=await s.client.post('/api/v1/my/requests',json=b);inst=await s.db.get(FlowInstance,r.json()['instance_id']);inst.status='rejected';inst.reject_strategy='to_applicant';await s.db.flush()
 original=deepcopy(inst.form_snapshot)
 for patch in [{'applicant_employee_id':s.people[3].id},{'_request':{}},{'request_type':'overtime'},{'end_date':'2026-01-01'}]:
  r=await s.client.post(f'/api/v1/my/requests/{inst.id}/resubmit',json={'detail':patch});assert r.status_code==422,r.text
  await s.db.refresh(inst);assert inst.status=='rejected' and inst.form_snapshot==original
 r=await s.client.post(f'/api/v1/my/requests/{inst.id}/resubmit',json={'detail':{'end_date':'2026-11-03','days':2}});assert r.status_code==200,r.text
 await s.db.refresh(inst);assert inst.form_snapshot['applicant_employee_id']==s.people[0].id and inst.form_snapshot['title']==b['title'] and inst.form_snapshot['days']=='2'
 assert inst.action_count==1 and inst.form_snapshot['_request']['source_id']==original['_request']['source_id']
@pytest.mark.asyncio
async def test_legacy_wrong_employee_is_not_silently_rebound(requests_sample):
 s=requests_sample;b=s.body();r=await s.client.post('/api/v1/my/requests',json=b);inst=await s.db.get(FlowInstance,r.json()['instance_id']);inst.status='rejected'
 form=dict(inst.form_snapshot);form.pop('_request',None);form['applicant_employee_id']=s.people[3].id;inst.form_snapshot=form;await s.db.flush()
 r=await s.client.post(f'/api/v1/my/requests/{inst.id}/resubmit',json={});assert r.status_code==409,r.text
@pytest.mark.asyncio
async def test_legacy_metadata_is_not_trusted_and_source_is_stable(requests_sample):
 s=requests_sample;b=s.body();r=await s.client.post('/api/v1/my/requests',json=b);inst=await s.db.get(FlowInstance,r.json()['instance_id']);inst.status='rejected';inst.reject_strategy='to_applicant';inst.idempotency_key='old:'+s.prefix;await s.db.commit()
 r=await s.client.post(f'/api/v1/my/requests/{inst.id}/resubmit',json={});assert r.status_code==409,r.text
 await s.db.refresh(inst);assert inst.status=='rejected'
@pytest.mark.asyncio
async def test_alias_and_client_key_not_allowed_to_change_type(requests_sample):
 s=requests_sample;b=s.body('makeup');b['request_type']='punch_correction'
 r=await s.client.post('/api/v1/my/requests',json=b);assert r.status_code==201
 b['request_type']='makeup';r2=await s.client.post('/api/v1/my/requests',json=b);assert r2.json()['instance_id']==r.json()['instance_id']
 b.update(request_type='leave',detail=deepcopy(DETAILS['leave']));r3=await s.client.post('/api/v1/my/requests',json=b);assert r3.status_code==409
@pytest.mark.asyncio
async def test_wrong_client_id_and_nested_metadata_and_size_rejected(requests_sample):
 s=requests_sample
 for patch in [{'request_id':'bad'}, {'detail':{'note':{'employee_id':123}}}, {'detail':{'note':'x'*70000}}]:
  b=s.body();b.update(patch);r=await s.client.post('/api/v1/my/requests',json=b);assert r.status_code==422,r.text
 assert (await s.db.execute(select(func.count(FlowInstance.id)))).scalar_one()==0

@pytest_asyncio.fixture
async def concurrent_requests(accounts):
 from datetime import datetime,timezone
 from app.models.system import Employee,Permission,RolePermission,User
 from sqlalchemy import delete
 s=accounts
 async with s.factory() as db:
  e=Employee(employee_no='REQ-'+str(uuid4())[:12],name='并发申请员工',status='active',hire_date=datetime(2025,1,1,tzinfo=timezone.utc));db.add(e);await db.flush()
  user=await db.get(User,s.uid);user.employee_id=e.id
  perm=(await db.execute(select(Permission).where(Permission.code=='portal:access'))).scalar_one_or_none()
  if perm is None:perm=Permission(code='portal:access',name='员工中心',module='portal');db.add(perm);await db.flush()
  db.add(RolePermission(role_id=s.rid,permission_id=perm.id))
  t=FlowTemplate(business_type='leave',name='并发申请模板',status='published');db.add(t);await db.flush()
  v=FlowTemplateVersion(template_id=t.id,version=1,definition={'nodes':[{'id':'review','type':'approval','approver_rule':{'type':'specified_user','user_ids':[s.aid]}},{'id':'end','type':'end'}]},variables=[]);db.add(v);await db.flush();t.current_version_id=v.id
  from app.models.attendance import AttendanceShift,ShiftSchedule
  from datetime import date,timedelta
  shift=AttendanceShift(code=e.employee_no,name='八小时班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,status='active');db.add(shift);await db.flush()
  for n in range(8):db.add(ShiftSchedule(employee_id=e.id,work_date=date(2026,11,1)+timedelta(days=n),shift_id=shift.id))
  from tests.payroll_tax_fixtures import seed_tax_configuration
  tax_pid=await seed_tax_configuration(db,[e.id],actor=s.aid)
  await db.commit();eid,tid,vid=e.id,t.id,v.id;shiftid=shift.id
 try:yield s
 finally:
  async with s.factory() as db:
   ids=select(FlowInstance.id).where(FlowInstance.template_version_id==vid)
   from app.models.approval import FlowActionLog,FlowCC
   await db.execute(delete(FlowActionLog).where(FlowActionLog.instance_id.in_(ids)))
   await db.execute(delete(FlowCC).where(FlowCC.instance_id.in_(ids)))
   await db.execute(delete(FlowNodeInstance).where(FlowNodeInstance.instance_id.in_(ids)))
   from app.models.approval import ApprovalBusinessEffect
   from app.models.attendance import LeaveRecord,LeaveUsage,AttendanceChange
   await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id==eid))
   await db.execute(delete(LeaveUsage).where(LeaveUsage.instance_id.in_(ids)))
   await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id.in_(ids)))
   await db.execute(delete(LeaveRecord).where(LeaveRecord.approval_instance_id.in_(ids)))
   await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id==vid))
   t=await db.get(FlowTemplate,tid);t.current_version_id=None;await db.flush()
   await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id==vid));await db.delete(t)
   from app.models.attendance import ShiftSchedule,AttendanceShift
   await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==eid));await db.execute(delete(AttendanceShift).where(AttendanceShift.id==shiftid))
   from app.models.attendance import LeaveQuotaReview, LeaveQuota
   await db.execute(delete(LeaveQuotaReview).where(LeaveQuotaReview.quota_id.in_(select(LeaveQuota.id).where(LeaveQuota.employee_id==eid))))
   from app.models.payroll_tax_config import PayrollTaxInput,PayrollTaxPolicy
   await db.execute(delete(PayrollTaxInput).where(PayrollTaxInput.employee_id==eid))
   await db.execute(delete(PayrollTaxPolicy).where(PayrollTaxPolicy.id==tax_pid))
   user=await db.get(User,s.uid);user.employee_id=None;await db.flush();await db.execute(delete(Employee).where(Employee.id==eid));await db.commit()

from tests.test_hs02_sessions import accounts
@pytest.mark.asyncio
async def test_real_concurrent_create_and_resubmit_only_once(concurrent_requests):
 import asyncio
 s=concurrent_requests;a,ra=await s.login();b,rb=await s.login();assert ra.status_code==rb.status_code==200
 body={'request_type':'leave','title':'并发同单','request_id':str(uuid4()),'detail':DETAILS['leave']}
 responses=await asyncio.gather(*[c.post('/api/v1/my/requests',json=body) for c in [a,b]])
 assert all(r.status_code==201 for r in responses),[r.text for r in responses]
 assert len({r.json()['instance_id'] for r in responses})==1 and sum(bool(r.json()['idempotent']) for r in responses)==1
 iid=responses[0].json()['instance_id']
 async with s.factory() as db:
  inst=await db.get(FlowInstance,iid);inst.status='rejected';inst.reject_strategy='to_applicant';await db.commit()
 responses=await asyncio.gather(*[c.post(f'/api/v1/my/requests/{iid}/resubmit',json={}) for c in [a,b]])
 assert sorted(r.status_code for r in responses)==[200,404]
 async with s.factory() as db:
  inst=await db.get(FlowInstance,iid);assert inst.action_count==1
  nodes=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid,FlowNodeInstance.status=='pending'))).scalars().all();assert len(nodes)==1 and nodes[0].dedup_key.endswith(':1')
@pytest.mark.asyncio
@pytest.mark.parametrize('case',['no_permission','no_employee','foreign'])
async def test_portal_and_instance_ownership_still_required(requests_sample,case):
 s=requests_sample;b=s.body();r=await s.client.post('/api/v1/my/requests',json=b);inst=await s.db.get(FlowInstance,r.json()['instance_id']);inst.status='rejected';await s.db.flush()
 if case=='no_permission':s.set_scope('self',permissions=frozenset())
 elif case=='no_employee':s.set_scope('self',own=False,permissions=frozenset({'portal:access'}))
 else:inst.applicant_id=9999;await s.db.flush()
 r=await s.client.post(f'/api/v1/my/requests/{inst.id}/resubmit',json={});assert r.status_code==(404 if case=='foreign' else 403)
 await s.db.refresh(inst);assert inst.status=='rejected' and inst.action_count==0
@pytest.mark.asyncio
async def test_normalized_decimal_still_drives_numeric_branch(requests_sample):
 from app.services.expr import evaluate_condition
 s=requests_sample;b=s.body();b['detail']['days']=3;b['detail']['end_date']='2026-11-04'
 r=await s.client.post('/api/v1/my/requests',json=b);assert r.status_code==201
 inst=await s.db.get(FlowInstance,r.json()['instance_id']);assert evaluate_condition('days > 2',inst.form_snapshot)
