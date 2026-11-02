"""加班来源、完成与取消事务，仅隔离库。"""
from copy import deepcopy
from decimal import Decimal
import pytest,pytest_asyncio
from sqlalchemy import select,func
from app.models.approval import FlowInstance,FlowTemplate,FlowTemplateVersion,OvertimeApprovalEffect,FlowNodeInstance
from app.models.attendance import AttendanceSpecial,AttendanceChange
from app.services.overtime_completion import complete_overtime
from app.services.request_contract import normalize_detail
from tests.test_approval_completion import completion,act
from tests.test_request_contract import requests_sample
from tests.test_hs01_scope import sample

@pytest_asyncio.fixture
async def overtime(completion):
 s=completion
 async def create(nodes=None,detail=None):
  v=(await s.db.execute(select(FlowTemplateVersion).join(FlowTemplate,FlowTemplate.id==FlowTemplateVersion.template_id).where(FlowTemplate.business_type=='overtime'))).scalar_one()
  v.definition={'nodes':nodes if nodes is not None else [{'id':'review','type':'approval','approver_rule':{'type':'specified_user','user_ids':[s.user.id]}},{'id':'end','type':'end'}],'config':{'auto_pass_same_person':False}}
  await s.db.flush();body=s.body('overtime')
  if detail:body['detail'].update(detail)
  return await s.client.post('/api/v1/my/requests',json=body),body
 s.create_ot=create
 yield s

@pytest.mark.parametrize('start,end,hours',[('18:00','20:00','2'),('22:00','02:00','4'),('18:00','19:17','1.28'),('00:00','24:00','24')])
def test_normalized_interval_hours(start,end,hours):
 d=normalize_detail('overtime',{'ot_date':'2026-11-02','start_time':start,'end_time':end,'hours':hours,'ot_kind':'workday'});assert d['hours']==hours

@pytest.mark.parametrize('hours',['1','2.001','23'])
def test_declared_hours_cannot_disagree(hours):
 with pytest.raises(ValueError):normalize_detail('overtime',{'ot_date':'2026-11-02','start_time':'18:00','end_time':'20:00','hours':hours,'ot_kind':'workday'})

@pytest.mark.asyncio
async def test_final_source_repeat_and_cancel_keeps_history(overtime):
 s=overtime;r,b=await s.create_ot();assert r.status_code==201,r.text;iid=r.json()['instance_id']
 assert (await s.db.execute(select(func.count(AttendanceSpecial.id)))).scalar_one()==0
 done=await act(s,iid);assert done.status_code==200 and done.json()['status']=='approved',done.text
 inst=await s.db.get(FlowInstance,iid)
 for _ in range(2):await complete_overtime(s.db,inst)
 await s.db.flush()
 row=(await s.db.execute(select(AttendanceSpecial))).scalar_one();rid=row.id
 effect=await s.db.get(OvertimeApprovalEffect,iid)
 assert row.hours==Decimal('2') and row.approval_instance_id==iid and effect.detail['ot_kind']=='workday'
 assert (await s.db.execute(select(func.count(AttendanceChange.id)))).scalar_one()==1
 view=await s.client.get(f'/api/v1/attendance/overtime-records/{rid}/source');assert view.status_code==200 and view.json()['verified'],view.text
 cancel=await s.client.post(f'/api/v1/attendance/overtime-records/{rid}/cancel',json={'reason':'演示取消，不再安排'});assert cancel.status_code==200,cancel.text
 retry=await s.client.post(f'/api/v1/attendance/overtime-records/{rid}/cancel',json={'reason':'再次点击'});assert retry.status_code==200 and retry.json()['idempotent'],retry.text
 await complete_overtime(s.db,inst);await s.db.flush();await s.db.refresh(row);await s.db.refresh(inst)
 assert row.status=='cancelled' and inst.status=='approved'
 assert (await s.db.execute(select(func.count(AttendanceChange.id)))).scalar_one()==2
 await s.db.refresh(effect);assert effect.cancel_reason=='演示取消，不再安排'

@pytest.mark.asyncio
@pytest.mark.parametrize('nodes',[[],[{'id':'end','type':'end'}]])
async def test_immediate_completion(overtime,nodes):
 s=overtime;r,b=await s.create_ot(nodes);assert r.status_code==201 and r.json()['status']=='approved',r.text
 retry=await s.client.post('/api/v1/my/requests',json=b);assert retry.status_code==201 and retry.json()['idempotent'],retry.text
 assert (await s.db.execute(select(func.count(OvertimeApprovalEffect.instance_id)))).scalar_one()==1

@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['source','identity','content','legacy'])
async def test_failure_rolls_back_approval_and_no_business(overtime,bad):
 s=overtime;r,b=await s.create_ot();iid=r.json()['instance_id'];inst=await s.db.get(FlowInstance,iid)
 if bad=='identity':s.user.employee_id=s.people[1].id
 elif bad=='legacy':inst.idempotency_key='old:'+s.prefix
 else:
  f=deepcopy(inst.form_snapshot)
  if bad=='source':f['_request']['source_id']='bad'
  else:f['note']='被修改的说明'
  inst.form_snapshot=f
 await s.db.commit();result=await act(s,iid);assert result.status_code==409,result.text
 inst=await s.db.get(FlowInstance,iid);assert inst.status=='pending' and inst.action_count==0
 assert (await s.db.execute(select(func.count(AttendanceSpecial.id)))).scalar_one()==0
 assert (await s.db.execute(select(func.count(OvertimeApprovalEffect.instance_id)))).scalar_one()==0

@pytest.mark.asyncio
async def test_reject_resubmit_and_withdraw_never_create_early(overtime):
 s=overtime;r,b=await s.create_ot();iid=r.json()['instance_id'];assert (await act(s,iid,'reject')).status_code==200
 assert (await s.db.execute(select(func.count(AttendanceSpecial.id)))).scalar_one()==0
 r=await s.client.post(f'/api/v1/my/requests/{iid}/resubmit',json={});assert r.status_code==200,r.text
 assert (await act(s,iid)).status_code==200
 r,b=await s.create_ot();iid2=r.json()['instance_id'];assert (await s.client.post(f'/api/v1/my/requests/{iid2}/withdraw',json={})).status_code==200
 assert (await s.db.execute(select(func.count(AttendanceSpecial.id)))).scalar_one()==1

@pytest.mark.asyncio
async def test_history_and_changed_business_never_overwritten(overtime):
 from app.services.approval_completion import CompletionError
 s=overtime;r,b=await s.create_ot();inst=await s.db.get(FlowInstance,r.json()['instance_id']);inst.status='approved';await s.db.commit()
 with pytest.raises(CompletionError,match='历史已通过'):await complete_overtime(s.db,inst)
 r,b=await s.create_ot();iid=r.json()['instance_id'];assert (await act(s,iid)).status_code==200
 effect=await s.db.get(OvertimeApprovalEffect,iid);row=await s.db.get(AttendanceSpecial,effect.special_record_id);row.reason='人工变动';await s.db.commit()
 r=await s.client.post(f'/api/v1/attendance/overtime-records/{row.id}/cancel',json={'reason':'不可覆盖'});assert r.status_code==404,r.text
 await s.db.refresh(row);assert row.status=='approved' and row.reason=='人工变动'

@pytest.mark.asyncio
async def test_employee_source_read_only_and_outside_scope(overtime):
 from app.main import app
 from app.api.deps import get_current_principal
 from app.services.permissions import Principal
 s=overtime;r,b=await s.create_ot();iid=r.json()['instance_id'];assert (await act(s,iid)).status_code==200
 effect=await s.db.get(OvertimeApprovalEffect,iid);rid=effect.special_record_id
 app.dependency_overrides[get_current_principal]=lambda:Principal(s.user.id,'isolated',s.people[0].id,frozenset({'portal:access','attendance:read'}),scopes=(('self',frozenset()),))
 assert (await s.client.get(f'/api/v1/attendance/overtime-records/{rid}/source')).status_code==200
 assert (await s.client.post(f'/api/v1/attendance/overtime-records/{rid}/cancel',json={'reason':'员工不能取消'})).status_code==403
 app.dependency_overrides[get_current_principal]=lambda:Principal(s.user.id,'isolated',s.people[3].id,frozenset({'attendance:read','attendance:write'}),scopes=(('self',frozenset()),))
 assert (await s.client.get(f'/api/v1/attendance/overtime-records/{rid}/source')).status_code==404
 assert (await s.client.post(f'/api/v1/attendance/overtime-records/{rid}/cancel',json={'reason':'越界不能取消'})).status_code==404
