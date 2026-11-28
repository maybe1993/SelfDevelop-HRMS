"""真实启用豁免、批准请假及工资入口；仅服务器隔离库，不写正式工资。"""
from copy import deepcopy
from datetime import date
from decimal import Decimal as M
import pytest, pytest_asyncio
from sqlalchemy import select
from app.models.attendance import AttendanceShift, ShiftSchedule, DailyAttendance
from app.models.hr import SalaryProfile
from app.models.insurance import SiPolicy, SiPolicyRate, EmployeeInsurance
from app.models.payroll import PayrollDetail, PayrollTask, SalaryItem, TaxLedger
from app.services.attendance_freshness import status
from tests.test_exempt_execution import execution, full, preview_sample, public, completion, requests_sample, sample, enabled, good, business


@pytest_asyncio.fixture
async def wage(execution):
    s=execution
    rest=AttendanceShift(code=s.prefix+'rest',name='工资核对休息班',shift_kind='rest',start_minute=0,end_minute=0,status='active')
    s.db.add(rest);await s.db.flush()
    old={(r.work_date):r for r in (await s.db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid))).all()}
    for n in range(1,31):
        day=date(2026,11,n)
        if n in (2,3):continue
        if day in old:old[day].shift_id=rest.id
        else:s.db.add(ShiftSchedule(employee_id=s.eid,work_date=day,shift_id=rest.id))
    profile=await s.db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id==s.eid));profile.monthly_salary=M('9600')
    item=await s.db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.scheme.id));item.formula='base_salary * attendance_factor'
    s.db.add(SalaryItem(scheme_id=s.scheme.id,code='LEAVE_CHECK',name='请假分钟核对',formula='leave_minutes',item_type='statistical',calc_order=2))
    policy=SiPolicy(code=s.prefix+'si',name='明确零缴费合成政策',effective_from=date(2025,1,1),status='active');s.db.add(policy);await s.db.flush()
    for kind in ['pension','medical','unemployment','work_injury','maternity','housing']:
        s.db.add(SiPolicyRate(policy_id=policy.id,kind=kind,employee_rate=M('0'),employer_rate=M('0'),base_floor=M('0'),base_ceiling=M('30000')))
    s.db.add(EmployeeInsurance(employee_id=s.eid,policy_id=policy.id,effective_from=date(2025,1,1),declared_base=M('9600'),status='active',base_year=2026))
    await s.db.commit()
    scheme_id=s.scheme.id
    s.wcalc=lambda: s.client.post('/api/v1/payroll/calculate',json=dict(period='2026-11',scheme_id=scheme_id,employee_ids=[s.eid]))
    s.wrecalc=lambda: s.xrecalc(start_date='2026-11-01',end_date='2026-11-30')
    yield s


async def detail(s,tid):
    return await s.db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==tid).execution_options(populate_existing=True))


@pytest.mark.asyncio
@pytest.mark.parametrize('punch,keys,expected,leave_minutes',[(True,['personal'],'9600',0),(True,[],'9000',60),(False,['personal'],'600',0)])
async def test_actual_salary_uses_processed_attendance_and_preserves_leave(wage,punch,keys,expected,leave_minutes):
    s=wage;await s.approved('leave',start_time='14:00',end_time='15:00',days='.125')
    b=deepcopy(s.full_save);b['policy'].update(punch_exempt=punch,leave_type_keys=keys)
    v=good(await s.client.post('/api/v1/attendance/exempt-review-versions',json=b),201)
    await enabled(s,rule_version_id=v['id'],expected_rule_digest=v['digest'])
    good(await s.wrecalc());before=await business(s)
    r=good(await s.wcalc());d=await detail(s,r['task_id'])
    assert d.gross_pay==M(expected) and d.net_pay==M(expected) and d.tax==0
    assert d.attendance_snapshot['exempt_attendance']==dict(version=1,days=2,actual_minutes=int(M(expected)/10),exempt_leave_minutes=60 if keys else 0,deducted_leave_minutes=leave_minutes)
    from app.models.payroll import PayrollDetailItem
    check=await s.db.scalar(select(PayrollDetailItem).where(PayrollDetailItem.detail_id==d.id,PayrollDetailItem.item_code=='LEAVE_CHECK'))
    assert check.amount==leave_minutes
    assert not (await s.db.scalars(select(TaxLedger).where(TaxLedger.employee_id==s.eid))).all()
    after=await business(s);assert before[:9]==after[:9], '请假、额度、审批和原考勤保持'
    first=deepcopy(d.attendance_snapshot);r=good(await s.wcalc());assert r['reused_task']
    assert (await detail(s,r['task_id'])).attendance_snapshot==first


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['missing_result','missing_basis','self_consistent_wrong_result','stopped','source_changed'])
async def test_incomplete_exemption_refuses_actual_payroll_and_preserves_draft(wage,change):
    s=wage;x=await enabled(s);good(await s.wrecalc());r=good(await s.wcalc());tid=r['task_id']
    old=deepcopy({c.name:getattr(await detail(s,tid),c.name) for c in PayrollDetail.__table__.columns})
    row=await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,11,2)))
    if change=='missing_result':row.exempt_result=None
    elif change=='missing_basis':row.exempt_basis=None
    elif change=='self_consistent_wrong_result':
        from app.services.rule_versions import digest
        value=deepcopy(row.exempt_result);value['actual_minutes']=1;basis=deepcopy(row.exempt_basis);basis['result']=value;basis['digest']=digest({k:v for k,v in basis.items() if k!='digest'});row.exempt_result=value;row.exempt_basis=basis
    elif change=='stopped':good(await s.xaction(x,'stopped'))
    else:s.full_source.reason='已变更，需重新核对'
    await s.db.commit()
    r=await s.wcalc();assert r.status_code==409,r.text
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==409,r.text
    assert {c.name:getattr(await detail(s,tid),c.name) for c in PayrollDetail.__table__.columns}==old


@pytest.mark.asyncio
async def test_old_raw_only_draft_cannot_lock_and_locked_wage_stays_frozen(wage):
    s=wage;await enabled(s);good(await s.wrecalc());r=good(await s.wcalc());tid=r['task_id'];d=await detail(s,tid)
    saved=deepcopy(d.attendance_snapshot)
    # 旧程序只引用原始字段，明确按旧算法重建原摘要，不能把新结果用旧摘要锁定。
    import hashlib,json
    from app.services.attendance_freshness import FIELDS
    rows=(await s.db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.work_date))).all()
    values=[]
    for row in rows:
        value=[str(getattr(row,k)) for k in FIELDS]
        if row.day_ownership_basis is not None:value.append(json.dumps(row.day_ownership_basis,sort_keys=True,ensure_ascii=False))
        values.append(value)
    d.attendance_snapshot={'version':2,'digest':hashlib.sha256(json.dumps(values).encode()).hexdigest(),'days':len(rows)};await s.db.commit()
    r=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert r.status_code==409,r.text
    good(await s.wcalc());d=await detail(s,tid);assert d.attendance_snapshot==saved and d.gross_pay==9600
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}))
    d=await detail(s,tid)
    before=deepcopy({c.name:getattr(d,c.name) for c in PayrollDetail.__table__.columns})
    s.full_source.reason='后续来源变化不覆盖锁定工资';await s.db.commit()
    r=good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}));assert r['idempotent']
    assert {c.name:getattr(await detail(s,tid),c.name) for c in PayrollDetail.__table__.columns}==before


@pytest.mark.asyncio
async def test_processed_payslip_readonly_self_and_foreign_scope(wage):
    from app.main import app
    from app.api.deps import get_current_principal
    from app.services.permissions import Principal
    s=wage;await enabled(s);good(await s.wrecalc());r=good(await s.wcalc());tid=r['task_id'];d=await detail(s,tid);did=d.id
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}))
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/issue-payslips',json={}))
    summary=deepcopy(d.attendance_snapshot['exempt_attendance']);assert summary['actual_minutes']==960
    app.dependency_overrides[get_current_principal]=lambda:Principal(s.actor,'readonly',s.eid,frozenset({'payroll:read','portal:access'}),scopes=(('self',frozenset()),))
    own=good(await s.client.get(f'/api/v1/payroll/my/payslips/{did}'));assert own['attendance_explanation']==summary
    assert (await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={})).status_code==403
    assert (await s.wcalc()).status_code==403
    foreign=next(x for x in s.details if x.employee_id!=s.eid)
    assert (await s.client.get(f'/api/v1/payroll/details/{foreign.id}')).status_code==404
    assert (await s.client.get(f'/api/v1/payroll/my/payslips/{foreign.id}')).status_code==404
    # 已锁定旧单没有被补写豁免说明。
    historical=next(x for x in s.details if x.employee_id==s.eid)
    old=good(await s.client.get(f'/api/v1/payroll/details/{historical.id}'));assert old['attendance_explanation'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('permissions',[frozenset(),frozenset({'payroll:read'})])
@pytest.mark.parametrize('operation',['list','detail','acknowledge'])
async def test_without_portal_permission_cannot_read_or_acknowledge_own_wage(wage,permissions,operation):
    from app.main import app
    from app.api.deps import get_current_principal
    from app.services.permissions import Principal
    from app.models.payroll import PayslipIssue
    s=wage;await enabled(s);good(await s.wrecalc());r=good(await s.wcalc());tid=r['task_id'];did=(await detail(s,tid)).id
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={}))
    good(await s.client.post(f'/api/v1/payroll/tasks/{tid}/issue-payslips',json={}))
    app.dependency_overrides[get_current_principal]=lambda:Principal(s.actor,'custom-role',s.eid,permissions,scopes=(('self',frozenset()),))
    path='/api/v1/payroll/my/payslips'
    if operation!='list':path+=f'/{did}'
    response=await s.client.post(path+'/acknowledge',json={}) if operation=='acknowledge' else await s.client.get(path)
    assert response.status_code==403,response.text
    assert response.json()['permission']=='portal:access'
    issue=await s.db.scalar(select(PayslipIssue).where(PayslipIssue.detail_id==did).execution_options(populate_existing=True))
    assert not issue.acknowledged
