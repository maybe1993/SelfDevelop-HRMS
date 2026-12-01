"""仅服务器：最后工作日后继续按原方案计薪；不补考勤或产量。"""
from datetime import date, datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace as N

import pytest
from sqlalchemy import delete, select
from app.models.attendance import DailyAttendance, ShiftSchedule, PunchRecord
from app.models.payroll import PayrollDetail, PayrollDetailItem, SalaryItem, PayrollTask, TaxLedger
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
from tests.test_piecework import piecework_state, payload as piece_payload, line, submit as submit_piece, approve as approve_piece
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


async def set_dates(s, *, pay=date(2026,12,31), work=date(2026,11,15), factor=True):
    # 仅为隔离样本准备二日期；正式办理入口由同版人事模块提供。
    async with s.factory() as db:
        employee=await db.get(Employee,s.eid)
        assert hasattr(type(employee),'last_pay_date'), '此专项须与新增最后计薪日期模型同版执行'
        employee.status='left';employee.leave_date=datetime.combine(work,datetime.min.time(),timezone.utc)
        employee.last_pay_date=pay
        for cls,column in ((DailyAttendance,DailyAttendance.work_date),(PunchRecord,PunchRecord.work_date),(ShiftSchedule,ShiftSchedule.work_date)):
            await db.execute(delete(cls).where(cls.employee_id==s.eid,column>work))
        if factor:
            base=await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id==s.schemes[0],SalaryItem.code=='BASE'))
            base.formula='base_salary * attendance_factor'
        await db.commit()
    # 个税资料通过原正常接口核对；不伪造已锁个税台账。
    async with s.factory() as db:
        source=await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==s.eid,PayrollTaxInput.period=='2026-11'))
        policy,parameters=source.policy_id,source.parameters
    response=await s.a.post('/api/v1/payroll/tax/inputs',json=dict(employee_id=s.eid,period='2026-12',
        policy_id=policy,parameters=parameters,reason='合成离职计薪月份个税核对'))
    assert response.status_code==201,response.text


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
async def test_piecework_continuation_month_only_uses_actual_reviewed_quantity(piecework_state):
    s=piecework_state;await set_dates(s)
    body=piece_payload(s,rows=[line('3','5')]);body['period']='2026-12'
    vid=await submit_piece(s,body)
    approved=await approve_piece(s,vid);assert approved.status_code==200,approved.text
    before=await originals(s)
    response=await calculate(s);assert response.status_code==200,response.text
    row=await detail(s,response.json()['task_id'])
    assert row['gross_pay']==D('100015.00')
    assert D(row['piecework_payroll_basis']['amount'])==15
    assert row['attendance_snapshot']['days']==0
    assert await originals(s)==before
