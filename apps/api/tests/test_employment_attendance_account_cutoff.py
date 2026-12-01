"""新离职两日期的正常排班、考勤、账号边界；仅服务器隔离库执行。

依赖根759cc12模型/0063及离职审批，生产b532eb0；不替换认证、不造审批凭据。
"""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4
import secrets

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import AttendanceChange, AttendanceImportBatch, AttendanceMonthSummary, AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import LifecycleEvent
from app.models.personnel_effect import PersonnelApprovalEffect
from app.models.system import Employee, User
from app.core.session import session_key, csrf_key
from app.services import employment_cutoffs as cutoff
from app.services.employment_account_expiry import process_due_accounts
from app.services.attendance_freshness import snapshot
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer
from tests.test_payroll_transactions import payroll_transactions
from tests.training_approval_fixtures import definition, protected_state, same, training_flow_case
from tests.rbac_client import patch_user, patch_role


@pytest_asyncio.fixture
async def cutoff_case(training_flow_case):
    s = training_flow_case; s.cutoff_template = s.cutoff_shift = None
    s.cutoff_prefix = 'cutoff_'+uuid4().hex[:12]
    try:
        async with s.factory() as db:
            assert not await db.scalar(select(FlowTemplate.id).where(FlowTemplate.business_type == 'resign'))
        response = await s.admin.post('/api/v1/flow/templates',json={'name':'合成离职日期审批',
            'business_type':'resign','definition':definition(s.tf_reviewer_id)})
        assert response.status_code == 201
        s.cutoff_template = response.json()['id']
        assert (await s.admin.post(f'/api/v1/flow/templates/{s.cutoff_template}/publish',json={})).status_code == 200
        response = await s.admin.post('/api/v1/attendance/shifts',json={'code':s.cutoff_prefix,
            'name':'截止日合成八小时班','start_minute':540,'end_minute':1080,
            'break_start_minute':720,'break_end_minute':780})
        assert response.status_code == 201
        s.cutoff_shift = response.json()['id']
        # 本例普通审批经办必须能读到新离职的两日期；正常改角色、重置口令、改密及登录。
        from tests.test_personnel_approval_effects import configure_role
        configured=await configure_role(s.admin,s.tf_reviewer_role,{'field_visibility':{
            'flow:view_other_sensitive':{'approval':'visible'},'employee:view_dates':{'approval':'visible'}}})
        assert configured.status_code==200, configured.text
        listing=await s.admin.get('/api/v1/rbac/users',params={'user_id':s.tf_reviewer_id})
        assert listing.status_code==200 and listing.json()['total']==1
        username=listing.json()['items'][0]['username']
        initial,changed=secrets.token_hex(12),secrets.token_hex(12)
        assert (await patch_user(s.admin,s.tf_reviewer_id,{'reset_password':initial})).status_code==200
        reviewer=s.client()
        async def login(password):
            response=await reviewer.post('/api/v1/auth/login',json={'username':username,'password':password})
            assert response.status_code==200
            reviewer.headers['X-CSRF-Token']=reviewer.cookies.get('csrf_token')
        await login(initial)
        assert (await reviewer.post('/api/v1/auth/change-password',json={'old_password':initial,'new_password':changed})).status_code==200
        await login(changed)
        s.tf_reviewer=reviewer
        yield s
    finally:
        async with s.factory() as db:
            versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == s.cutoff_template)
            instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
            await db.execute(delete(PersonnelApprovalEffect).where(PersonnelApprovalEffect.instance_id.in_(instances)))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.people[0]))
            for model in (FlowActionLog,FlowCC,FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(instances)))
            await db.execute(delete(FlowInstance).where(FlowInstance.id.in_(instances)))
            if s.cutoff_template is not None:
                template = await db.get(FlowTemplate,s.cutoff_template)
                template.current_version_id = None; await db.flush()
                await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == s.cutoff_template))
                await db.delete(template)
            for model in (DailyAttendance,AttendanceMonthSummary,PunchRecord,ShiftSchedule,AttendanceChange):
                await db.execute(delete(model).where(model.employee_id == s.people[0]))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system == s.cutoff_prefix))
            if s.cutoff_shift is not None:
                await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id == s.cutoff_shift))
                await db.execute(delete(AttendanceShift).where(AttendanceShift.id == s.cutoff_shift))
            await db.commit()


async def history(s):
    value = await protected_state(s)
    value['employee'] = {key:row for key,row in value['employee'].items() if row['id'] != s.people[0]}
    return value


async def state(s):
    async with s.factory() as db:
        result = {}
        for model in (Employee,DailyAttendance,ShiftSchedule,AttendanceMonthSummary,LifecycleEvent):
            condition = model.id == s.people[0] if model is Employee else model.employee_id == s.people[0]
            rows = (await db.execute(select(model.__table__).where(condition))).mappings().all()
            result[model.__tablename__] = {r['id']:deepcopy(dict(r)) for r in rows}
        return result


async def user_state(s):
    async with s.factory() as db:
        row = (await db.execute(select(User.__table__).where(User.id == s.uid))).mappings().one()
        return deepcopy(dict(row))


async def approve_departure(s, work, pay):
    response = await s.tf_worker.post('/api/v1/my/requests',json={'request_type':'resign',
        'title':'分别确认工作及计薪截止','request_id':str(uuid4()),'detail':{
            'last_work_date':work.isoformat(),'last_pay_date':pay.isoformat(),'note':'合成日期边界检查'}})
    assert response.status_code == 201
    iid = response.json()['instance_id']
    async with s.factory() as db:
        nid = await db.scalar(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id == iid,
            FlowNodeInstance.status == 'pending',FlowNodeInstance.assignee_id == s.tf_reviewer_id))
    assert nid is not None
    todo=await s.tf_reviewer.get('/api/v1/my/todo'); assert todo.status_code==200
    visible=next(r for r in todo.json() if r['instance_id']==iid)
    assert visible['form']['last_work_date']==work.isoformat() and visible['form']['last_pay_date']==pay.isoformat()
    response = await s.tf_reviewer.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve','comment':'日期已确认'})
    assert response.status_code == 200 and response.json()['status'] == 'approved'
    return iid


async def assign(s, days, *, people=None):
    return await s.admin.post('/api/v1/attendance/schedule/assign',json={'items':[
        {'employee_id':eid,'work_date':day.isoformat(),'shift_id':s.cutoff_shift}
        for eid in (people or [s.people[0]]) for day in days]})


async def calculate(s, first, last):
    return await s.admin.post('/api/v1/attendance/calculate',json={'start_date':first.isoformat(),
        'end_date':last.isoformat(),'employee_ids':[s.people[0]],'use_schedule':True})


async def punch_workdays(s,days):
    person=await s.admin.get(f'/api/v1/hr/employees/{s.people[0]}'); assert person.status_code==200
    records=[{'external_id':s.cutoff_prefix+'-'+str(day)+'-'+side,'employee_no':person.json()['employee_no'],
        'work_date':day.isoformat(),'punch_type':side,'punch_minute':clock}
        for day in days for side,clock in [('punch_in','09:00'),('punch_out','18:00')]]
    imported=await s.admin.post('/api/v1/attendance/import/punches',json={'source_system':s.cutoff_prefix,
        'client_batch_no':s.cutoff_prefix,'mapping_version':'v1','records':records})
    assert imported.status_code==200


def advance(monkeypatch, day):
    from app.services import personnel_approval_effects
    monkeypatch.setattr(cutoff,'shanghai_today',lambda:day)
    monkeypatch.setattr(personnel_approval_effects,'shanghai_today',lambda:day)


async def actual_clock(s,monkeypatch):
    from app.services import personnel_effect_clock
    monkeypatch.setattr(personnel_effect_clock,'get_sessionmaker',lambda:s.factory)
    await personnel_effect_clock.process_due_changes()


@pytest.mark.asyncio
@pytest.mark.parametrize('operation',['assign','cycle'])
async def test_new_departure_workday_inclusive_and_later_schedule_batch_is_rejected(cutoff_case,operation):
    s=cutoff_case; today=cutoff.shanghai_today(); old=await history(s)
    await approve_departure(s,today,today+timedelta(days=2))
    assert (await assign(s,[today-timedelta(days=1),today])).status_code == 200
    before=await state(s)
    if operation=='assign':
        response=await assign(s,[today+timedelta(days=1)],people=s.people[:2])
    else:
        response=await s.admin.post('/api/v1/attendance/schedule/cycle',json={
            'employee_ids':s.people[:2],'anchor_date':today.isoformat(),'end_date':(today+timedelta(days=1)).isoformat(),
            'pattern':[s.cutoff_shift]})
    assert response.status_code==409 and '工作' in response.json()['message']
    same(await state(s),before)
    async with s.factory() as db:
        assert not await db.scalar(select(ShiftSchedule.id).where(ShiftSchedule.employee_id==s.people[1],
            ShiftSchedule.shift_id==s.cutoff_shift))
    # 允许HR清理旧排班，但不会自动删除任何历史。
    response=await s.admin.delete('/api/v1/attendance/schedule',params={'start_date':today.isoformat(),
        'end_date':today.isoformat(),'employee_id':s.people[0]})
    assert response.status_code==200
    same(await history(s),old)


@pytest.mark.asyncio
@pytest.mark.parametrize('reverse',[False,True])
async def test_daily_recalculation_and_monthly_snapshot_exclude_only_out_of_work_days(cutoff_case,reverse):
    s=cutoff_case; first=date(2026,11,1); work=date(2026,11,2); last=date(2026,11,30)
    pay=date(2026,11,1) if reverse else date(2026,11,5)
    days=[first+timedelta(days=n) for n in range(30)]
    assert (await assign(s,days)).status_code==200
    await punch_workdays(s,(first,work))
    assert (await calculate(s,first,last)).status_code==200
    before=await state(s); old=await history(s)
    after_work={k:r for k,r in before['daily_attendance'].items() if r['work_date']>work}
    assert after_work and any(r['is_missing_punch'] for r in after_work.values())
    await approve_departure(s,work,pay)
    result=await calculate(s,first,last)
    assert result.status_code==200 and result.json()['computed_days']==2
    after=await state(s)
    same({k:r for k,r in after['daily_attendance'].items() if r['work_date']>work},after_work)
    response=await s.admin.post('/api/v1/attendance/monthly-report/generate',params={'period':'2026-11'},json={})
    assert response.status_code==200
    response=await s.admin.get('/api/v1/attendance/monthly-report',params={'period':'2026-11'})
    assert response.status_code==200
    row=next(r for r in response.json()['items'] if r['employee_id']==s.people[0])
    assert row['missing_punch_days']==0 and row['absent_days']==0 and row['should_come_days']==2
    async with s.factory() as db:
        basis=await snapshot(db,s.people[0],first,last)
        empty=await snapshot(db,s.people[0],date(2026,12,1),date(2026,12,31))
    assert basis['days']==2 and basis['employment_cutoff']=={
        'version':1,'hire_date':'2025-01-01','last_work_date':work.isoformat(),'last_pay_date':pay.isoformat()}
    assert empty['days']==0 and empty['employment_cutoff']==basis['employment_cutoff']
    # 账户日期不改变真实工作期：计薪更早时仍保留两个工作日的考勤。
    assert len((await state(s))['daily_attendance'])==30
    same(await history(s),old)


@pytest.mark.asyncio
async def test_last_pay_day_inclusive_login_then_old_session_denied_before_background_disable(cutoff_case,monkeypatch):
    s=cutoff_case; today=cutoff.shanghai_today(); pay=today+timedelta(days=2)
    await approve_departure(s,today,pay)
    for day in (pay-timedelta(days=1),pay):
        advance(monkeypatch,day)
        assert (await s.tf_worker.get('/api/v1/auth/me')).status_code==200
        other,response=await s.login(); assert response.status_code==200
        assert (await other.get('/api/v1/auth/me')).status_code==200
    sid=s.tf_worker.cookies.get('session_id'); other_sid=other.cookies.get('session_id'); assert sid and other_sid
    before=await user_state(s); old=await history(s)
    advance(monkeypatch,pay+timedelta(days=1))
    assert (await s.tf_worker.get('/api/v1/auth/me')).status_code==401
    assert (await s.login())[1].status_code==401
    same(await user_state(s),before)
    # 这时不是仅删Cookie：随后真实后台任务提交停用和版本更新，再清全部会话。
    result=await process_due_accounts(factory=s.factory)
    assert result['disabled']==1
    after=await user_state(s)
    expected=dict(before,status='disabled',session_version=before['session_version']+1,updated_at=after['updated_at'])
    same(after,expected)
    for old_sid in (sid,other_sid):
        assert await s.redis.exists(session_key(old_sid))==0 and await s.redis.exists(csrf_key(old_sid))==0
    assert (await other.get('/api/v1/auth/me')).status_code==401
    repeated=await process_due_accounts(factory=s.factory)
    assert repeated['disabled']==0
    same(await user_state(s),after)
    assert (await s.admin.get('/api/v1/auth/me')).status_code==200
    same(await history(s),old)


@pytest.mark.asyncio
@pytest.mark.parametrize('reverse',[False,True])
async def test_real_clock_stops_work_and_account_on_their_separate_days(cutoff_case,monkeypatch,reverse):
    s=cutoff_case; today=cutoff.shanghai_today()
    work,pay=(today+timedelta(days=2),today) if reverse else (today,today+timedelta(days=2))
    await approve_departure(s,work,pay); old=await history(s)
    advance(monkeypatch,min(work,pay)+timedelta(days=1))
    await actual_clock(s,monkeypatch)
    person=(await state(s))['employee'][s.people[0]]; user=await user_state(s)
    assert person['status']==('active' if reverse else 'left')
    assert user['status']==('disabled' if reverse else 'active')
    assert (await s.tf_worker.get('/api/v1/auth/me')).status_code==(401 if reverse else 200)
    advance(monkeypatch,max(work,pay)+timedelta(days=1))
    await actual_clock(s,monkeypatch)
    person=(await state(s))['employee'][s.people[0]]
    assert person['status']=='left' and (await user_state(s))['status']=='disabled'
    before=await state(s); before_user=await user_state(s)
    await actual_clock(s,monkeypatch)
    same(await state(s),before); same(await user_state(s),before_user)
    detail=await s.admin.get(f'/api/v1/hr/employees/{s.people[0]}')
    assert detail.status_code==200 and detail.json()['leave_date']==work.isoformat() and detail.json()['last_pay_date']==pay.isoformat()
    same(await history(s),old)


@pytest.mark.asyncio
async def test_legacy_empty_pay_date_and_unbound_account_keep_original_login_rules(cutoff_case,monkeypatch):
    s=cutoff_case
    legacy_day=date(2026,1,1)
    assert (await assign(s,[legacy_day])).status_code==200
    await punch_workdays(s,[legacy_day])
    assert (await calculate(s,legacy_day,legacy_day)).status_code==200
    async with s.factory() as db:
        baseline=await snapshot(db,s.people[0],legacy_day,legacy_day)
    assert baseline['days']==1 and 'employment_cutoff' not in baseline
    # 明确准备历史档案，不伪造新离职审批；旧账号过去一直为active。
    async with s.factory() as db:
        emp=await db.get(Employee,s.people[0]); emp.status='left'
        emp.leave_date=datetime(2026,1,1,tzinfo=timezone.utc); assert emp.last_pay_date is None
        await db.commit()
    async with s.factory() as db:
        legacy=await snapshot(db,s.people[0],legacy_day,legacy_day)
    same(legacy,baseline)
    before=await user_state(s)
    advance(monkeypatch,date(2027,1,1))
    assert (await s.tf_worker.get('/api/v1/auth/me')).status_code==200
    result=await process_due_accounts(factory=s.factory)
    assert result['disabled']==0
    same(await user_state(s),before)
    assert (await s.admin.get('/api/v1/auth/me')).status_code==200


@pytest.mark.asyncio
async def test_rehire_clears_dates_but_does_not_silently_restore_old_disabled_account(cutoff_case,monkeypatch):
    s=cutoff_case; today=cutoff.shanghai_today(); old_cookie=s.tf_worker.cookies.get('session_id')
    await approve_departure(s,today,today)
    next_day=today+timedelta(days=1); advance(monkeypatch,next_day)
    await actual_clock(s,monkeypatch)
    assert (await user_state(s))['status']=='disabled'
    rehired=await s.admin.post(f'/api/v1/hr/employees/{s.people[0]}/lifecycle',json={
        'action':'rehire','effective_date':next_day.isoformat(),'reason':'重新办理返聘'})
    assert rehired.status_code==200
    person=(await state(s))['employee'][s.people[0]]
    assert person['leave_date'] is None and person['last_pay_date'] is None
    await actual_clock(s,monkeypatch)
    assert (await user_state(s))['status']=='disabled'
    assert (await s.login())[1].status_code==401
    enabled=await patch_user(s.admin,s.uid,{'status':'active'}); assert enabled.status_code==200
    fresh,response=await s.login(); assert response.status_code==200
    assert (await fresh.get('/api/v1/auth/me')).status_code==200
    assert s.tf_worker.cookies.get('session_id')==old_cookie
    assert (await s.tf_worker.get('/api/v1/auth/me')).status_code==401
    user=await user_state(s)
    await actual_clock(s,monkeypatch); same(await user_state(s),user)


def test_cutoff_calendar_uses_shanghai_and_keeps_two_dates_independent(monkeypatch):
    from types import SimpleNamespace
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return datetime(2026,12,1,16,0,tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(cutoff,'datetime',Clock)
    person=SimpleNamespace(hire_date=datetime(2025,1,1,tzinfo=timezone.utc),
        leave_date=datetime(2026,12,3,16,0,tzinfo=timezone.utc),last_pay_date=date(2026,12,1))
    assert cutoff.shanghai_today()==date(2026,12,2) and cutoff.account_expired(person)
    assert cutoff.workday_allowed(person,date(2026,12,4)) and not cutoff.workday_allowed(person,date(2026,12,5))
