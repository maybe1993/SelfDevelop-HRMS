"""社保、考勤、审批对象范围；仅复用隔离库合成资料，禁止连接业务库。"""
from datetime import date
from decimal import Decimal
import secrets
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from app.models.insurance import SiPolicy, EmployeeInsurance
from app.models.attendance import (AttendanceShift, ShiftSchedule, DailyAttendance, LeaveRecord,
    LeaveQuota, AttendanceMonthSummary, AttendanceSpecial, PunchRecord, AttendanceImportBatch)
from app.models.approval import FlowTemplate, FlowTemplateVersion, FlowInstance, FlowNodeInstance
from app.models.system import User
from app.core.security import hash_password
from tests.test_hs01_scope import sample, MATRIX, PERMISSIONS

ALL=PERMISSIONS|frozenset({'insurance:read','insurance:write','attendance:read','attendance:write',
    'attendance:calculate','attendance:import','leave:read','leave:write','flow:read','flow:write','portal:access'})
DAY=date(2026,10,20)
DATES={'start_date':str(DAY),'end_date':str(DAY)}

@pytest_asyncio.fixture
async def expanded(sample):
    s=sample
    original=s.set_scope
    def scope(*args,**kwargs):
        kwargs.setdefault('permissions',ALL);original(*args,**kwargs)
    s.set_scope=scope;s.set_scope('dept')
    s.policy=SiPolicy(code=s.prefix,name='隔离政策',effective_from=date(2025,1,1));s.db.add(s.policy)
    s.shift=AttendanceShift(code=s.prefix,name='隔离班',start_minute=540,end_minute=1080)
    s.db.add(s.shift)
    tpl=FlowTemplate(business_type=s.prefix,name='隔离审批');s.db.add(tpl);await s.db.flush()
    version=FlowTemplateVersion(template_id=tpl.id,version=1,definition={'nodes':[]},variables=[])
    s.db.add(version);await s.db.flush()
    s.enrollments=[];s.days=[];s.leaves=[];s.flows=[];s.batches=[];s.users=[]
    for i,emp in enumerate(s.people):
        user=User(username=s.prefix+str(i),employee_id=emp.id,status='active',must_change_password=False,password_hash=hash_password(secrets.token_hex(8)))
        s.db.add(user);await s.db.flush();s.users.append(user)
        enr=EmployeeInsurance(employee_id=emp.id,policy_id=s.policy.id,effective_from=date(2025,1,1),declared_base=Decimal('10000'),base_year=2026)
        day=DailyAttendance(employee_id=emp.id,work_date=DAY,standard_minutes=480,actual_minutes=480)
        leave=LeaveRecord(employee_id=emp.id,leave_type='personal',start_date=DAY,end_date=DAY,leave_days=Decimal('1'),status='approved')
        flow=FlowInstance(business_type='leave',business_id=s.prefix+str(i),template_version_id=version.id,
            applicant_id=user.id,status='pending',form_snapshot={'applicant_employee_id':emp.id,'applicant_name':emp.name},idempotency_key=s.prefix+str(i))
        batch=AttendanceImportBatch(batch_no=s.prefix+str(i),source_system='isolated',submitted_by=emp.id,total_rows=1,success_rows=1,failed_rows=0,duplicate_rows=0)
        s.db.add_all([enr,day,leave,flow,batch]);await s.db.flush()
        s.db.add_all([ShiftSchedule(employee_id=emp.id,work_date=DAY,shift_id=s.shift.id,source='manual'),
            LeaveQuota(employee_id=emp.id,leave_type='personal',year=2026,granted_days=Decimal('5')),
            AttendanceMonthSummary(employee_id=emp.id,period='2026-10',actual_days=Decimal('1')),
            AttendanceSpecial(employee_id=emp.id,special_type='outing',start_date=DAY,end_date=DAY),
            PunchRecord(employee_id=emp.id,work_date=DAY,punch_type='punch_in',punch_minute=540,
                source_system='isolated',external_id=s.prefix+str(i),content_hash='a'*64,import_batch_id=batch.id)])
        s.enrollments.append(enr);s.days.append(day);s.leaves.append(leave);s.flows.append(flow);s.batches.append(batch)
    # 跨部门审批待办：员工端的明确指派不被管理端部门范围替代。
    node=FlowNodeInstance(instance_id=s.flows[3].id,node_key='approval',node_type='approval',name='隔离待办',
                         assignee_id=1,status='pending',dedup_key=s.prefix+'-approval-0')
    s.db.add(node);await s.db.flush();s.node=node
    yield s

READS=[('/insurance/enrollments',{}),('/attendance/schedule',DATES),('/attendance/leaves',{}),
    ('/attendance/leave-quotas',{'year':2026}),('/attendance/daily',DATES),('/attendance/records',DATES),
    ('/attendance/special-records',dict(DATES,special_type='outing')),('/attendance/monthly-report',{'period':'2026-10'})]

@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices',MATRIX)
async def test_extended_read_matrix(expanded,scope,indices):
    s=expanded;s.set_scope(scope,[s.departments[1].id] if scope=='dept_custom' else [])
    expected={s.people[i].id for i in indices}
    for path,params in READS:
        r=await s.client.get('/api/v1'+path,params=params);assert r.status_code==200,(path,r.text)
        data=r.json();rows=data if isinstance(data,list) else data['items']
        assert {row['employee_id'] for row in rows}==expected,(scope,path)
        if isinstance(data,dict) and 'total'in data:assert data['total']==len(expected)
    r=await s.client.post('/api/v1/insurance/preview',params={'period':'2026-10'},json={})
    assert r.status_code==200 and {row['employee_id'] for row in r.json()}==expected
    r=await s.client.get('/api/v1/flow/instances');assert r.status_code==200
    assert r.json()['total']==len(indices)
    assert {row['id'] for row in r.json()['items']}=={s.flows[i].id for i in indices}
    r=await s.client.get('/api/v1/attendance/reconciliation/'+str(DAY))
    assert r.status_code==200 and r.json()['local_rows']==len(indices)
    r=await s.client.get('/api/v1/attendance/import/batches')
    assert r.status_code==200 and {row['batch_no'] for row in r.json()}=={s.batches[i].batch_no for i in indices}

@pytest.mark.asyncio
@pytest.mark.parametrize('action',['insurance_create','insurance_close','assign','cycle','clear','leave_create','leave_update','quota','recalculate','monthly','flow_terminate','import','batch_retry','external_id_collision'])
async def test_extended_unauthorized_writes_are_atomic(expanded,action):
    s=expanded;own=s.people[0].id;foreign=s.people[3].id
    record={'external_id':s.prefix+'-new','employee_no':s.people[3].employee_no,'work_date':str(DAY),'punch_minute':'09:00'}
    jobs={
      'insurance_create':('POST','/insurance/enrollments',{'employee_id':foreign,'policy_id':s.policy.id,'effective_from':'2027-01-01','declared_base':'10000'}),
      'insurance_close':('POST',f'/insurance/enrollments/{s.enrollments[3].id}/close?effective_to=2026-12-31',{}),
      'assign':('POST','/attendance/schedule/assign',{'items':[dict(employee_id=e,work_date=str(DAY),shift_id=s.shift.id) for e in [own,foreign]]}),
      'cycle':('POST','/attendance/schedule/cycle',{'employee_ids':[own,foreign],'anchor_date':str(DAY),'end_date':str(DAY),'pattern':[s.shift.id]}),
      'clear':('DELETE','/attendance/schedule?start_date=2026-10-20&end_date=2026-10-20',None),
      'leave_create':('POST','/attendance/leaves',dict(employee_id=foreign,leave_type='personal',start_date=str(DAY),end_date=str(DAY),leave_days=1)),
      'leave_update':('PATCH',f'/attendance/leaves/{s.leaves[3].id}',{'status':'cancelled'}),
      'quota':('POST','/attendance/leave-quotas/grant',{'year':2026,'items':[dict(employee_id=e,leave_type='personal',granted_days=9) for e in [own,foreign]]}),
      'recalculate':('POST','/attendance/calculate',dict(DATES,employee_ids=[own,foreign])),
      'monthly':('POST','/attendance/monthly-report/generate?period=2026-10',{}),
      'flow_terminate':('POST',f'/flow/instances/{s.flows[3].id}/terminate',{'reason':'隔离测试'}),
      'import':('POST','/attendance/import/punches',{'client_batch_no':s.prefix+'-new','source_system':'isolated','records':[dict(record,employee_no=s.people[0].employee_no,external_id=s.prefix+'-own'),record]}),
      'batch_retry':('POST','/attendance/import/punches',{'client_batch_no':'x','source_system':'isolated','records':[dict(record,employee_no=s.people[0].employee_no)]}),
      'external_id_collision':('POST','/attendance/import/punches',{'client_batch_no':s.prefix+'-collision','source_system':'isolated','records':[dict(record,employee_no=s.people[0].employee_no,external_id=s.prefix+'3')]}),
    }
    if action=='batch_retry':
        from app.services.attendance_import import build_batch_no
        s.batches[3].batch_no=build_batch_no('isolated','x');s.batches[3].client_batch_no='x';await s.db.flush()
    models=[EmployeeInsurance,ShiftSchedule,LeaveRecord,LeaveQuota,DailyAttendance,AttendanceMonthSummary,AttendanceImportBatch,PunchRecord]
    before=[(await s.db.execute(select(func.count(m.id)))).scalar_one() for m in models]
    method,path,body=jobs[action];r=await s.client.request(method,'/api/v1'+path,json=body)
    assert r.status_code==404,(action,r.status_code,r.text)
    if action == 'insurance_create': assert r.json()['message']=='员工不存在或无权访问'
    assert before==[(await s.db.execute(select(func.count(m.id)))).scalar_one() for m in models]
    for item in [s.enrollments[3],s.leaves[3],s.flows[3]]:await s.db.refresh(item)
    assert s.enrollments[3].effective_to is None and s.leaves[3].status=='approved' and s.flows[3].status=='pending'
    quotas=list((await s.db.execute(select(LeaveQuota.granted_days))).scalars());assert all(q==5 for q in quotas)

@pytest.mark.asyncio
async def test_missing_and_foreign_objects_share_errors(expanded):
    s=expanded
    for root,foreign in [('/attendance/records/',str(s.days[3].id)+'/detail'),('/attendance/import/batches/',s.batches[3].batch_no)]:
        absent='2147483647/detail' if root.endswith('records/') else 'missing'
        a=await s.client.get('/api/v1'+root+foreign);b=await s.client.get('/api/v1'+root+absent)
        assert a.status_code==b.status_code==404
        assert a.json()['message']==b.json()['message']

@pytest.mark.asyncio
async def test_positive_write_and_assigned_todo_remain_available(expanded,monkeypatch):
    # expanded覆盖身份依赖，本对照只核对人员范围；正常登录和等待
    # 收权保护由test_training_publish_insurance_waiting_access检查。
    import app.api.insurance as insurance_api
    async def trusted_scope_identity(*args,**kwargs):return None
    monkeypatch.setattr(insurance_api,'current_login',trusted_scope_identity)
    s=expanded
    r=await s.client.post(f'/api/v1/insurance/enrollments/{s.enrollments[0].id}/close?effective_to=2026-12-31',json={})
    assert r.status_code==200
    r=await s.client.patch(f'/api/v1/attendance/leaves/{s.leaves[0].id}',json={'status':'cancelled'});assert r.status_code==200
    r=await s.client.get('/api/v1/my/todo');assert r.status_code==200
    assert any(row['node_id']==s.node.id for row in r.json())

@pytest.mark.asyncio
async def test_ambiguous_and_mixed_batches_do_not_expose_totals(expanded):
    s=expanded
    # 批次中成功记录来自两个部门；整批不能当作本人统计展示。
    punch=(await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.people[3].id))).scalar_one()
    punch.import_batch_id=s.batches[0].id;s.batches[0].success_rows=2;s.batches[0].total_rows=2
    s.batches[1].failed_rows=1;s.batches[1].total_rows=2
    s.batches[2].duplicate_rows=1;s.batches[2].total_rows=2
    await s.db.flush()
    r=await s.client.get('/api/v1/attendance/import/batches');assert r.status_code==200 and r.json()==[]
    for batch in s.batches[:3]:
        assert (await s.client.get('/api/v1/attendance/import/batches/'+batch.batch_no)).status_code==404

@pytest.mark.asyncio
async def test_filtered_counts_and_unknown_flow_identity_fail_closed(expanded):
    s=expanded;s.flows[0].form_snapshot={'applicant_employee_id':'bad','applicant_name':'不能猜测身份'}
    s.flows[1].form_snapshot={};await s.db.flush()
    assert (await s.client.get('/api/v1/flow/instances')).json()=={'total':0,'items':[]}
    r=await s.client.get('/api/v1/attendance/records',params=dict(DATES,page_size=1,keyword=s.people[3].employee_no))
    assert r.json()=={'total':0,'items':[]}
    r=await s.client.get('/api/v1/attendance/records',params=dict(DATES,exception_only=True,page_size=1))
    assert r.json()=={'total':0,'items':[]}
    s.set_scope('',own=False)
    for path,params in READS:
        r=await s.client.get('/api/v1'+path,params=params);assert r.status_code==200
        assert (r.json() if isinstance(r.json(),list) else r.json()['items'])==[]
    s.set_scope('company',permissions=frozenset())
    for path,params in READS:
        assert (await s.client.get('/api/v1'+path,params=params)).status_code==403

@pytest.mark.asyncio
async def test_all_allowed_bulk_writes_and_import_retry(expanded,monkeypatch):
    s=expanded;own=s.people[0]
    body={'client_batch_no':s.prefix+'-allowed','source_system':'isolated','records':[
        {'external_id':s.prefix+'-allowed','employee_no':own.employee_no,'work_date':str(DAY),'punch_minute':'09:00'}]}
    for _ in range(2):
        r=await s.client.post('/api/v1/attendance/import/punches',json=body);assert r.status_code==200,r.text
    assert (await s.db.execute(select(func.count(PunchRecord.id)).where(PunchRecord.external_id==s.prefix+'-allowed'))).scalar_one()==1
    r=await s.client.post('/api/v1/attendance/schedule/assign',json={'items':[dict(employee_id=own.id,work_date=str(DAY),shift_id=s.shift.id)]})
    assert r.status_code==200,r.text
    r=await s.client.delete('/api/v1/attendance/schedule',params=dict(DATES,employee_id=own.id))
    assert r.status_code==200 and r.json()['deleted']==1
    # 前面的考勤/导入检查不覆盖认证；仅最后的旧范围矩阵终止使用其已指定主体。
    # 真实登录及等待时收权由test_flow_management_waiting_access独立检查。
    import app.api.flow as flow_api
    async def trusted_scope_identity(*args,**kwargs):return None
    with monkeypatch.context() as flow_scope:
        flow_scope.setattr(flow_api,'current_login',trusted_scope_identity)
        r=await s.client.post(f'/api/v1/flow/instances/{s.flows[0].id}/terminate',json={'reason':'隔离测试完成'})
        assert r.status_code==200


@pytest.mark.asyncio
async def test_explicit_cross_department_approval_assignment_still_works(expanded):
    s=expanded
    # 只把本项原固定账号1改为已建第一人的实际账号；部门与跨部门目标不变。
    from dataclasses import replace
    from app.api.deps import get_current_principal
    from app.main import app
    from tests.portal_cookie_fixtures import login_existing_portal_user
    actor=s.users[0]
    principal=replace(app.dependency_overrides[get_current_principal](),user_id=actor.id)
    def assigned_test_actor():return principal
    app.dependency_overrides[get_current_principal]=assigned_test_actor
    s.node.assignee_id=actor.id;await s.db.flush()
    await login_existing_portal_user(s,actor,actor_id=actor.id,employee_id=s.people[0].id)
    r=await s.client.post(f'/api/v1/my/todo/{s.node.id}/act',json={'action':'reject','comment':'隔离测试'})
    assert r.status_code==200,r.text
    await s.db.refresh(s.flows[3]);assert s.flows[3].status=='rejected'

@pytest.mark.asyncio
async def test_annual_quota_all_targets_checked_before_update(expanded):
    from app.models.attendance import LeaveType
    s=expanded
    s.db.add(LeaveType(key=s.prefix,name='隔离年假',quota_calc_mode='tenure',annual_tenure_rules='[{"years":0,"days":5}]'))
    await s.db.flush()
    r=await s.client.post('/api/v1/attendance/leave-quotas/calculate-annual?year=2026',json={})
    assert r.status_code==404 and r.json()['message']=='员工不存在或无权访问'
    assert (await s.db.execute(select(func.count(LeaveQuota.id)))).scalar_one()==5

@pytest.mark.asyncio
async def test_precheck_does_not_distinguish_foreign_from_unknown(expanded):
    s=expanded
    async def check(no):
        r=await s.client.post('/api/v1/attendance/import/precheck',json={'records':[
            {'external_id':'isolated','employee_no':no,'work_date':str(DAY),'punch_minute':'09:00'}]})
        assert r.status_code==200
        return r.json()
    a=await check(s.people[3].employee_no);b=await check('missing')
    assert a['success_rows']==b['success_rows']==0
    assert a['error_summary']==b['error_summary']
