"""仅服务器：最后工作日后继续按原方案计薪；不补考勤或产量。"""
from datetime import date, datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace as N
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from app.models.attendance import AttendanceShift, DailyAttendance, ShiftSchedule, PunchRecord
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollDetailItem, SalaryItem, PayrollTask, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee
from app.services.payroll_employment import last_pay_day, employment_context, continue_salary_fields
from app.services.payroll_inputs import MonthlyAttendance, build_payroll_fields
from app.services.annual_payment_projection import year_entitlement
from app.services.payroll_tax_settlement import employment_months, TaxSettlementError
from app.services.piecework import check_employment, PieceworkError
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api
from tests.test_piecework import (
    ROOT as PIECE_ROOT, approve as approve_piece, counts as piece_counts, line, payload as piece_payload, piecework_state,
    seed_reviewed_legacy_piecework, set_piecework_price, submit as submit_piece,
)
from tests.test_annual_payment_projection import profile


def person(work='2026-11-15', pay='2026-12-31'):
    return N(hire_date=date(2026,11,1), leave_date=date.fromisoformat(work),
             last_pay_date=date.fromisoformat(pay) if pay else None,status='left')


def test_old_pay_end_falls_back_without_changing_legacy_projection():
    old=person(pay=None)
    assert last_pay_day(old)==date(2026,11,15)
    assert year_entitlement(old,[profile()],2026)['concentrated_total']==D('5000')
    del old.last_pay_date
    assert last_pay_day(old)==date(2026,11,15)


def test_annual_entitlement_and_tax_piecework_use_inclusive_pay_end():
    employee=person(pay='2026-12-15')
    assert year_entitlement(employee,[profile()],2026)['concentrated_total']==D('14838.71')
    assert employment_months(employee,'2026-12')==2
    check_employment(employee,'2026-12')
    with pytest.raises(TaxSettlementError):employment_months(employee,'2027-01')
    with pytest.raises(PieceworkError):check_employment(employee,'2027-01')


def test_pay_continuation_does_not_change_actual_hours_or_make_overtime():
    employee=person();start,end=date(2026,11,1),date(2026,11,30)
    fields={'employed_days':D(15),'attendance_factor':D('.25'),'actual_minutes':D(120),
            'actual_days':D(1),'workday_ot_minutes':D(0)}
    continued=continue_salary_fields(fields,employee,start,end)
    assert continued['attendance_factor']==D('.7500')
    assert continued['employed_days']==30
    for key in ('actual_minutes','actual_days','workday_ot_minutes'):assert continued[key]==fields[key]
    assert fields['attendance_factor']==D('.25')
    context=employment_context(employee,start,end)
    assert context['continuation_start']=='2026-11-16' and context['continuation_days']==15


def test_whole_month_without_attendance_keeps_zero_real_days_and_month_salary_factor():
    employee=person(pay='2026-12-15');start,end=date(2026,12,1),date(2026,12,31)
    values=build_payroll_fields(profile=profile(monthly='100000'),attendance=MonthlyAttendance(),period='2026-12',employed_days=0)
    values=continue_salary_fields(values,employee,start,end)
    assert values['attendance_factor']==D('.4839') and values['employed_days']==15
    assert values['actual_minutes']==values['actual_days']==values['total_ot_minutes']==0


async def set_dates(s, *, pay=date(2026,12,31), work=date(2026,11,15), factor=True, preserve_existing=False):
    # 仅为隔离样本准备二日期；正式办理入口由同版人事模块提供。
    async with s.factory() as db:
        employee=await db.get(Employee,s.eid)
        assert hasattr(type(employee),'last_pay_date'), '此专项须与新增最后计薪日期模型同版执行'
        employee.status='left';employee.leave_date=datetime.combine(work,datetime.min.time(),timezone.utc)
        employee.last_pay_date=pay
        if not preserve_existing:
            for cls,column in ((DailyAttendance,DailyAttendance.work_date),(PunchRecord,PunchRecord.work_date),(ShiftSchedule,ShiftSchedule.work_date)):
                await db.execute(delete(cls).where(cls.employee_id==s.eid,column>work))
        if factor:
            base=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='BASE'))
            base.formula='base_salary * attendance_factor'
        await db.commit()
    recalc=await s.a.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],start_date='2026-11-01',end_date='2026-11-30'))
    assert recalc.status_code==200,recalc.text
    if pay < date(2026,12,1):
        return
    # 个税资料通过原正常接口核对；不伪造已锁个税台账。
    async with s.factory() as db:
        source=await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.eid,PayrollTaxInput.period=='2026-11'))
        policy,parameters=source.policy_id,source.parameters
    response=await s.a.post('/api/v1/payroll/tax/inputs',json=dict(employee_id=s.eid,period='2026-12',
        policy_id=policy,parameters=parameters,reason='合成离职计薪月份个税核对'))
    assert response.status_code==201,response.text


@pytest_asyncio.fixture
async def reverse_no_overtime(payroll_transactions):
    """只给明确“无加班”的两场景安排正常休息；不改共用夹具或公司日历。"""
    s=payroll_transactions
    from app.api.attendance_schedule import load_day_type_map
    from app.services.attendance_rules import DAY_TYPE_WORK
    async with s.factory() as db:
        day_types=await load_day_type_map(db,date(2026,11,16),date(2026,11,30))
    rest_days=sorted(day for day,kind in day_types.items() if kind!=DAY_TYPE_WORK)
    assert rest_days, '本场景应明确包含正常休息日'
    response=await s.a.post('/api/v1/attendance/shifts',json=dict(code='PAY-REST-'+uuid4().hex[:12],
        name='合成离职核对休息班',shift_kind='rest',start_minute=0,end_minute=0))
    assert response.status_code==201,response.text
    rest_id=response.json()['id']
    try:
        # 原共用夹具每天都有卡；本“正常休息”样本明确这些天没有出勤原始卡。
        async with s.factory() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date.in_(rest_days)))
            await db.commit()
        assigned=await s.a.post('/api/v1/attendance/schedule/assign',json=dict(items=[
            dict(employee_id=s.eid,work_date=day.isoformat(),shift_id=rest_id) for day in rest_days]))
        assert assigned.status_code==200,assigned.text
        recalculated=await s.a.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],
            start_date='2026-11-01',end_date='2026-11-30'))
        assert recalculated.status_code==200,recalculated.text
        actual=await daily_rows(s)
        later=[row for row in actual if row['work_date']>date(2026,11,15)]
        assert len(later)==15
        assert all(row[key]==0 for row in later for key in ('workday_ot_minutes','restday_ot_minutes','holiday_ot_minutes'))
        assert all(row['actual_minutes']==0 and not row['is_missing_punch'] for row in later if row['work_date'] in rest_days)
        assert any(row['actual_minutes']==480 for row in later if row['work_date'] not in rest_days)
        yield s
    finally:
        # 只清本次休息班的引用；工资来源是JSON留证，没有指向班次的外键。
        # 两个实际班次外键依次为日报SET NULL、排班CASCADE；先主动清本样本引用再删班次。
        async with s.factory() as db:
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.shift_id==rest_id))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.shift_id==rest_id))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id==rest_id))
            await db.commit()


async def calculate(s,period='2026-12'):
    return await s.a.post('/api/v1/payroll/calculate',json=dict(period=period,scheme_id=s.schemes[0],employee_ids=[s.eid]))


async def detail(s,tid):
    async with s.factory() as db:
        row=await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id==tid))
        return {c.name:getattr(row,c.name) for c in row.__table__.columns}


async def originals(s):
    """保留既有任务/工资原项目全字段；不把新增试算当作旧资料变化。"""
    async with s.factory() as db:
        result={}
        for cls,query in ((PayrollTask,select(PayrollTask).where(PayrollTask.id.in_(s.tids))),
            (PayrollDetail,select(PayrollDetail).where(PayrollDetail.task_id.in_(s.tids))),
            (PayrollDetailItem,select(PayrollDetailItem).join(PayrollDetail).where(PayrollDetail.task_id.in_(s.tids))),
            (TaxLedger,select(TaxLedger).where(TaxLedger.employee_id==s.eid))):
            result[cls.__tablename__]=[{c.name:str(getattr(r,c.name)) for c in cls.__table__.columns}
                                      for r in (await db.scalars(query.order_by(cls.id))).all()]
        return result


@pytest.mark.asyncio
async def test_monthly_salary_continues_without_schedule_and_original_locked_pay_is_retained(payroll_transactions):
    s=payroll_transactions
    locked=await s.a.post(f'/api/v1/payroll/tasks/{s.tids[1]}/lock',json={})
    assert locked.status_code==200,locked.text
    await set_dates(s)
    before=await originals(s)
    response=await calculate(s);assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==100000
    source=row['attendance_snapshot'];assert source['days']==0 and source['version']==3
    assert source['payroll_employment']['continuation_days']==31
    async with s.factory() as db:
        assert not (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date>=date(2026,12,1)))).all()
    assert await originals(s)==before
    again=await s.a.post(f'/api/v1/payroll/tasks/{s.tids[1]}/lock',json={})
    assert again.status_code==200 and again.json()['idempotent'] is True
    assert await originals(s)==before


@pytest.mark.asyncio
async def test_partial_pay_month_is_inclusive_and_later_month_is_not_created(payroll_transactions):
    s=payroll_transactions;await set_dates(s,pay=date(2026,12,15))
    response=await calculate(s);assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==D('48390.00')  # 原工资系数保留四位小数的规则。
    assert row['attendance_snapshot']['payroll_employment']['continuation_days']==15
    before=await detail(s,response.json()['task_id'])
    response=await calculate(s,'2027-01');assert response.status_code==404,response.text
    assert await detail(s,before['task_id'])==before
    async with s.factory() as db:
        assert await db.scalar(select(PayrollTask.id).where(PayrollTask.scheme_id==s.schemes[0],PayrollTask.period=='2027-01')) is None


@pytest.mark.asyncio
async def test_pay_end_changed_after_trial_requires_retrial_without_changing_old_wages(payroll_transactions):
    s=payroll_transactions;await set_dates(s)
    response=await calculate(s);assert response.status_code==200,response.text
    tid=response.json()['task_id'];before=await detail(s,tid);old=await originals(s)
    async with s.factory() as db:
        employee=await db.get(Employee,s.eid);employee.last_pay_date=date(2026,12,20);await db.commit()
    locked=await s.a.post(f'/api/v1/payroll/tasks/{tid}/lock',json={})
    assert locked.status_code==409,locked.text
    assert locked.json()['code']=='PAYROLL_ATTENDANCE_CHANGED'
    assert await detail(s,tid)==before and await originals(s)==old


@pytest.mark.asyncio
async def test_annual_balance_is_settled_in_last_pay_month_without_fabricated_attendance(annual_api):
    s=annual_api;await set_dates(s,pay=date(2026,12,15),factor=False)
    before=await originals(s)
    response=await calculate(s);assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==D('14838.71')
    proof=row['annual_payroll_basis']
    assert D(proof['concentrated_amount'])==D('14838.71')
    assert proof['sources']['context']['employment']['last_pay_date']=='2026-12-15'
    assert row['attendance_snapshot']['days']==0
    assert await originals(s)==before
    locked=await s.a.post(f"/api/v1/payroll/tasks/{row['task_id']}/lock",json={})
    assert locked.status_code==200,locked.text
    again=await s.a.post(f"/api/v1/payroll/tasks/{row['task_id']}/lock",json={})
    assert again.status_code==200 and again.json()['idempotent'] is True


@pytest.mark.asyncio
async def test_work_month_continuation_does_not_require_post_work_schedules(payroll_transactions):
    s=payroll_transactions;await set_dates(s,pay=date(2026,11,30))
    response=await calculate(s,'2026-11');assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==100000
    source=row['attendance_snapshot']
    assert source['days']==15 and source['payroll_employment']['continuation_days']==15
    assert source['payroll_employment']['last_work_date']=='2026-11-15'
    async with s.factory() as db:
        assert not (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date>date(2026,11,15)))).all()


@pytest.mark.asyncio
async def test_piecework_continuation_month_preserves_legacy_reviewed_quantity(piecework_state):
    s=piecework_state;await set_dates(s)
    vid=await seed_reviewed_legacy_piecework(s,'2026-12',[line('3','5')])
    before=await originals(s)
    response=await calculate(s);assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==D('100015.00')
    assert D(row['piecework_payroll_basis']['amount'])==15
    assert row['piecework_payroll_basis']['version_id']==vid
    assert row['attendance_snapshot']['days']==0
    assert await originals(s)==before


@pytest.mark.asyncio
async def test_late_confirmed_piecework_uses_original_work_month(piecework_state):
    s = piecework_state
    await set_dates(s)
    await set_piecework_price(s, '5', employee_id=s.eid)
    november = piece_payload(s, rows=[line('3', '5')])
    december = await s.a.post(PIECE_ROOT+'/batches', json=november | {'period': '2026-12'})
    assert december.status_code == 409 and december.json()['code'] == 'PIECEWORK_REVIEW_REQUIRED'
    assert '没有实际工作日期' in december.json()['message'] and '原属的工资期' in december.json()['message']
    december_sheet = await s.b.get(PIECE_ROOT+'/sheets', params={'period': '2026-12', 'employee_id': s.eid})
    assert december_sheet.status_code == 200 and december_sheet.json()['total'] == 0
    version = await submit_piece(s, november)
    result = await approve_piece(s, version)
    assert result.status_code == 200, result.text
    current = await s.b.get(f'{PIECE_ROOT}/versions/{version}')
    assert current.status_code == 200 and current.json()['period'] == '2026-11'
    assert current.json()['amount'] == '15.00' and current.json()['status'] == 'approved'


@pytest.mark.asyncio
async def test_continuation_month_without_work_or_piecework_pays_zero_piecework(piecework_state):
    s = piecework_state
    await set_dates(s)
    before = await originals(s), await piece_counts(s)
    response = await calculate(s)
    assert response.status_code == 200, response.text
    task_id = response.json()['task_id']
    draft = await detail(s, task_id)
    assert draft['gross_pay'] == D('100000.00') and draft['attendance_snapshot']['days'] == 0
    proof = draft['piecework_payroll_basis']
    assert proof['policy'] == 'piecework-no-work-dates-v1' and proof['amount'] == '0.00'
    assert proof['last_work_date'] == '2026-11-15' and proof['start_date'] == '2026-12-01'
    assert (await originals(s), await piece_counts(s)) == before
    locked = await s.a.post(f'/api/v1/payroll/tasks/{task_id}/lock', json={})
    assert locked.status_code == 200, locked.text
    final = await detail(s, task_id)
    assert final['status'] == 'locked' and final['piecework_payroll_basis'] == proof
    assert await piece_counts(s) == before[1]


@pytest.mark.asyncio
async def test_late_piecework_for_locked_work_month_can_use_payroll_adjustment(piecework_state):
    s = piecework_state
    await set_piecework_price(s, '5', employee_id=s.eid)
    locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[1]}/lock', json={})
    assert locked.status_code == 200, locked.text
    original = await detail(s, s.tids[1])
    assert original['piecework_payroll_basis'] is None
    before = await piece_counts(s)
    denied = await s.a.post(PIECE_ROOT+'/batches', json=piece_payload(s, rows=[line('3', '5')]))
    assert denied.status_code == 409 and '工资调整单' in denied.json()['message']
    assert await detail(s, s.tids[1]) == original and await piece_counts(s) == before
    try:
        result = await s.a.post(f'/api/v1/payroll/details/{original["id"]}/adjustments', json={
            'adjust_type': 'supplement', 'amount': '15.00', 'reason': '原工资期迟报三件合成产量',
        })
        assert result.status_code == 201, result.text
        async with s.factory() as db:
            adjustment = await db.scalar(select(PayrollAdjustment).where(PayrollAdjustment.detail_id == original['id']))
            assert adjustment.amount == D('15.00')
        current = await detail(s, s.tids[1])
        assert current['status'] == 'adjusted'
        for key in ('gross_pay', 'net_pay', 'tax', 'tax_snapshot', 'piecework_payroll_basis'):
            assert current[key] == original[key]
        assert await piece_counts(s) == before
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id == original['id']))


def test_pay_before_work_is_not_rejected_and_wage_fraction_stops_at_pay_day():
    employee=person(work='2026-11-30',pay='2026-11-15')
    assert last_pay_day(employee)==date(2026,11,15)
    context=employment_context(employee,date(2026,11,1),date(2026,11,30))
    assert context['work_calendar_days']==30 and context['pay_work_calendar_days']==15
    assert context['employed_days']==15 and context['continuation_days']==0
    actual={'attendance_factor':D(1),'employed_days':D(30),'actual_minutes':D(7200),'actual_days':D(15)}
    fields=continue_salary_fields(actual,employee,date(2026,11,1),date(2026,11,30))
    assert fields['attendance_factor']==D('.5000') and fields['actual_minutes']==7200
    assert year_entitlement(employee,[profile()],2026)['concentrated_total']==D('5000')


async def daily_rows(s):
    async with s.factory() as db:
        rows=(await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id))).all()
        return [{c.name:getattr(row,c.name) for c in row.__table__.columns} for row in rows]


@pytest.mark.asyncio
async def test_reverse_dates_pay_only_through_cutoff_and_preserve_all_actual_work(reverse_no_overtime):
    s=reverse_no_overtime
    await set_dates(s,pay=date(2026,11,15),work=date(2026,11,30),preserve_existing=True)
    actual=await daily_rows(s)
    assert len(actual)==30 and actual[-1]['work_date']==date(2026,11,30)
    response=await calculate(s,'2026-11');assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==D('50000.00')
    assert row['attendance_snapshot']['days']==15
    assert row['attendance_snapshot']['employment_cutoff']==dict(version=1,hire_date='2026-11-01',last_work_date='2026-11-30',last_pay_date='2026-11-15')
    assert await daily_rows(s)==actual
    locked=await s.a.post(f"/api/v1/payroll/tasks/{row['task_id']}/lock",json={})
    assert locked.status_code==200,locked.text
    assert await daily_rows(s)==actual


@pytest.mark.asyncio
async def test_new_dates_do_not_silently_adopt_legacy_wage_snapshot(payroll_transactions):
    s=payroll_transactions
    before=await detail(s,s.tids[0]);assert 'employment_cutoff' not in before['attendance_snapshot']
    await set_dates(s,pay=date(2026,11,30),work=date(2026,11,30),preserve_existing=True)
    locked=await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock',json={})
    assert locked.status_code==409 and locked.json()['code']=='PAYROLL_ATTENDANCE_CHANGED'
    assert await detail(s,s.tids[0])==before


@pytest.mark.asyncio
async def test_reviewed_monthly_piecework_is_not_zeroed_or_guessed_across_reverse_dates(piecework_state):
    s=piecework_state
    await set_piecework_price(s,'5',employee_id=s.eid)
    body=piece_payload(s,rows=[line('3','5')]);vid=await submit_piece(s,body)
    approved=await approve_piece(s,vid);assert approved.status_code==200,approved.text
    await set_dates(s,pay=date(2026,11,15),work=date(2026,11,30),preserve_existing=True)
    from app.models.piecework import PieceworkVersion,PieceworkReview
    async with s.factory() as db:
        source=await db.get(PieceworkVersion,vid)
        original={c.name:getattr(source,c.name) for c in source.__table__.columns}
        review=await db.scalar(select(PieceworkReview).where(PieceworkReview.version_id==vid))
        reviewed={c.name:getattr(review,c.name) for c in review.__table__.columns}
    wages=await originals(s);actual=await daily_rows(s)
    response=await calculate(s,'2026-11')
    assert response.status_code==409 and response.json()['code']=='PAYROLL_EMPLOYMENT_REVIEW_REQUIRED'
    assert '月度产量无法确认' in response.json()['message']
    assert await originals(s)==wages and await daily_rows(s)==actual
    async with s.factory() as db:
        source=await db.get(PieceworkVersion,vid)
        review=await db.scalar(select(PieceworkReview).where(PieceworkReview.version_id==vid))
        assert {c.name:getattr(source,c.name) for c in source.__table__.columns}==original
        assert {c.name:getattr(review,c.name) for c in review.__table__.columns}==reviewed


@pytest.mark.asyncio
async def test_reverse_dates_keep_later_actual_overtime_for_specific_wage_review(payroll_transactions):
    s=payroll_transactions
    # 合成原始下班卡19:00，真实普通重算生成18:00之后的加班，不直接填写日报金额/分钟。
    async with s.factory() as db:
        punch=await db.scalar(select(PunchRecord).where(PunchRecord.employee_id==s.eid,
            PunchRecord.work_date==date(2026,11,20),PunchRecord.punch_type=='punch_out'))
        punch.punch_minute=1140
        await db.commit()
    await set_dates(s,pay=date(2026,11,15),work=date(2026,11,30),preserve_existing=True)
    actual=await daily_rows(s);day=next(r for r in actual if r['work_date']==date(2026,11,20))
    assert day['workday_ot_minutes']==60
    wages=await originals(s)
    response=await calculate(s,'2026-11')
    assert response.status_code==409 and response.json()['code']=='PAYROLL_EMPLOYMENT_REVIEW_REQUIRED'
    assert '之后仍有加班' in response.json()['message']
    assert await daily_rows(s)==actual and await originals(s)==wages


@pytest.mark.asyncio
async def test_reverse_hourly_scheme_does_not_discard_proven_later_work_as_zero(reverse_no_overtime):
    s=reverse_no_overtime
    await set_dates(s,pay=date(2026,11,15),work=date(2026,11,30),preserve_existing=True)
    async with s.factory() as db:
        item=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='BASE'))
        item.formula='actual_minutes / 60 * hourly_rate'
        await db.commit()
    actual=await daily_rows(s);wages=await originals(s)
    response=await calculate(s,'2026-11')
    assert response.status_code==409 and response.json()['code']=='PAYROLL_EMPLOYMENT_REVIEW_REQUIRED'
    assert '之后仍有真实出勤' in response.json()['message']
    assert await daily_rows(s)==actual and await originals(s)==wages


@pytest.mark.asyncio
async def test_reverse_dates_preserve_real_restday_overtime_in_original_all_days_fixture(payroll_transactions):
    s=payroll_transactions
    # 保留共用夹具“每天工作八小时”的真实安排；周末有卡确实产生休息日加班。
    await set_dates(s,pay=date(2026,11,15),work=date(2026,11,30),preserve_existing=True)
    actual=await daily_rows(s)
    rest_work=[row for row in actual if row['work_date']>date(2026,11,15) and row['restday_ot_minutes']>0]
    assert rest_work and any(row['restday_ot_minutes']==480 for row in rest_work)
    wages=await originals(s)
    response=await calculate(s,'2026-11')
    assert response.status_code==409 and response.json()['code']=='PAYROLL_EMPLOYMENT_REVIEW_REQUIRED'
    assert '之后仍有加班' in response.json()['message']
    assert await daily_rows(s)==actual and await originals(s)==wages
