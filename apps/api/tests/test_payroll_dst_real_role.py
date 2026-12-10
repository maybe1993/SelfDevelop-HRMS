"""真实薪资角色核对固定月薪、实际小时工资和原锁定工资；只在服务器隔离库执行。"""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from app.models.attendance import AttendanceGroup, AttendanceImportBatch, AttendancePeriod, AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.punch_source_time import PunchSourceTimeVersion
from app.models.system import Employee
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_payroll_overtime_compensation import payroll_specialist
from tests.test_punch_time_import import IMPORT, save_mode


async def wage_snapshot(s, task_id):
    async with s.factory() as db:
        task = await db.get(PayrollTask, task_id)
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task_id, PayrollDetail.employee_id == s.eid))
        items = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id))).all()
        return dict(task=deepcopy({col.name:getattr(task,col.name) for col in task.__table__.columns}),
            detail=deepcopy({col.name:getattr(detail,col.name) for col in detail.__table__.columns}),
            items={row.item_code:deepcopy({col.name:getattr(row,col.name) for col in row.__table__.columns}) for row in items})


async def salary(s, day, amount):
    path = f'/api/v1/hr/employees/{s.eid}/salary-profile'
    current = await s.a.get(path+'s')
    assert current.status_code == 200, current.text
    response = await s.a.put(path, json=dict(effective_from=str(day),monthly_salary=str(amount),
        expected_configuration_token=current.json()['configuration_token']))
    assert response.status_code == 200, response.text


CASES = ['spring_half','fall_full','cross_month','raise_first_half','raise_second_half','hourly','pure_base','bad_basis',
         'old_draft_none','old_draft_without_plan','old_draft_old_rounding','old_draft_hourly','old_draft_pure',
         'partial_first','partial_last','continuation_full','continuation_half']


@pytest.mark.asyncio
@pytest.mark.parametrize('case',CASES)
async def test_real_specialist_uses_daily_dst_fraction_without_changing_old_locked_payroll(payroll_transactions,case):
    s = payroll_transactions
    source = 'dst-' + uuid4().hex[:12]
    group_id = period_id = None
    added_shifts = []
    spring, cross = case == 'spring_half', case == 'cross_month'
    period = '2026-03' if spring else '2026-11'
    first = date(2026,3,1) if spring else date(2026,10,26) if cross else date(2026,11,1)
    last = date(2026,3,31) if spring else date(2026,11,30)
    work_days = [date(2026,3,7),date(2026,3,8)] if spring else [date(2026,10,31),date(2026,11,2)] if cross else [date(2026,11,1),date(2026,11,2)]
    partial = case.startswith('partial_')
    continued = case.startswith('continuation_')
    if case == 'partial_first':
        first,work_days = date(2026,11,16),[date(2026,11,16),date(2026,11,17)]
    if case == 'partial_last' or continued:
        last = date(2026,11,15)
    monthly = '8000' if partial or continued else '8700'
    expected_gross = (Decimal('10875') if case == 'raise_first_half' else Decimal('8700') if case == 'raise_second_half'
        else Decimal('650') if case in ('hourly','old_draft_hourly') else Decimal('8700') if case in ('pure_base','old_draft_pure') else Decimal('6525'))
    if partial: expected_gross = Decimal('3816.09')
    if continued: expected_gross = Decimal('8000') if case == 'continuation_full' else Decimal('7816.09')
    try:
        async with s.factory.begin() as db:
            employee = await db.get(Employee,s.eid)
            employee.hire_date = datetime(2026,1,1,tzinfo=timezone.utc)
            if case == 'partial_first': employee.hire_date = datetime(2026,11,16,tzinfo=timezone.utc)
            number = employee.employee_no
            group = AttendanceGroup(name=source,timezone='America/New_York',status='active',scope_type='employee',scope_values=f'[{s.eid}]')
            db.add(group)
            await db.flush()
            group_id = group.id
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == s.eid))
            if partial or continued:
                # 共用夹具预先有整月排班；本例只准备真实工作期，不给延续期补造考勤。
                for model,column in ((DailyAttendance,DailyAttendance.work_date),(ShiftSchedule,ShiftSchedule.work_date)):
                    await db.execute(delete(model).where(model.employee_id == s.eid,
                        (column < first) | (column > last)))
            formula = 'actual_minutes / 60 * hourly_rate' if case in ('hourly','old_draft_hourly') else 'base_salary' if case in ('pure_base','old_draft_pure') else 'base_salary * attendance_factor'
            await db.execute(update(SalaryItem).where(SalaryItem.scheme_id == s.schemes[0],SalaryItem.code == 'BASE').values(formula=formula))
            if spring:
                tax = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid,PayrollTaxInput.period == '2026-11'))
                db.add(PayrollTaxInput(employee_id=s.eid,period=period,version=1,policy_id=tax.policy_id,
                    created_by=s.aid,parameters=deepcopy(tax.parameters),reason='明确核对春季合成工资期初'))
        await salary(s,date(2026,1,1),monthly)
        if case.startswith('raise_'):
            await salary(s,work_days[1],'17400')
        for kind in ('rest','fixed'):
            made = await s.a.post('/api/v1/attendance/shifts',json=dict(code=source+'-'+kind,name='合成时区计薪班',
                shift_kind=kind,start_minute=0 if kind == 'rest' or not (spring or cross) else 1320,
                end_minute=0 if kind == 'rest' else 360 if spring or cross else 480,
                end_day_offset=1 if kind == 'fixed' and (spring or cross) else 0))
            assert made.status_code == 201,made.text
            added_shifts.append(made.json()['id'])
        days = [first+timedelta(days=n) for n in range((last-first).days+1)]
        assigned = await s.a.post('/api/v1/attendance/schedule/assign',json={'items':[
            dict(employee_id=s.eid,work_date=str(day),shift_id=added_shifts[1 if day in work_days else 0]) for day in days]})
        assert assigned.status_code == 200,assigned.text
        await save_mode(s.a,source,'explicit_offset')
        registered = await s.a.post('/api/v1/attendance/settings/group-timezone-effective',json=dict(
            group_id=group_id,employee_ids=[s.eid],effective_date=str(first),expected_timezone='America/New_York'))
        assert registered.status_code == 201,registered.text
        if spring:
            stamps = [('2026-03-07T22:00:00-05:00','2026-03-08T01:30:00-05:00'),
                      ('2026-03-08T22:00:00-04:00','2026-03-09T06:00:00-04:00')]
        elif cross:
            stamps = [('2026-10-31T22:00:00-04:00','2026-11-01T06:00:00-05:00'),
                      ('2026-11-02T22:00:00-05:00','2026-11-03T02:00:00-05:00')]
        else:
            stamps = [('2026-11-01T00:00:00-04:00','2026-11-01T03:30:00-05:00' if case == 'raise_first_half' else '2026-11-01T08:00:00-05:00'),
                      ('2026-11-02T00:00:00-05:00','2026-11-02T08:00:00-05:00' if case == 'raise_first_half' else '2026-11-02T04:00:00-05:00')]
        if case == 'partial_first':
            stamps = [('2026-11-16T00:00:00-05:00','2026-11-16T08:00:00-05:00'),
                      ('2026-11-17T00:00:00-05:00','2026-11-17T04:00:00-05:00')]
        if case == 'continuation_full':
            stamps[1] = ('2026-11-02T00:00:00-05:00','2026-11-02T08:00:00-05:00')
        records = [dict(employee_no=number,work_date=str(day),punch_type=side,external_id=f'{day}-{side}',source_time=stamp)
            for day,pair in zip(work_days,stamps) for side,stamp in zip(('punch_in','punch_out'),pair)]
        preview = await s.a.post(IMPORT+'/precheck',json=dict(source_system=source,records=records))
        assert preview.status_code == 200 and preview.json()['success_rows'] == 4,preview.text
        saved = await s.a.post(IMPORT+'/punches',json=dict(source_system=source,records=records,client_batch_no=source,
            time_context_token=preview.json()['time_context_token']))
        assert saved.status_code == 200 and saved.json()['success_rows'] == 4,saved.text
        recalculated = await s.a.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],start_date=str(first),end_date=str(last)))
        assert recalculated.status_code == 200,recalculated.text
        if case == 'partial_last' or continued:
            # 先按真实顺序登记在职期间的时区与考勤，办完离职后再核算工资。
            async with s.factory.begin() as db:
                employee = await db.get(Employee,s.eid)
                employee.status = 'left'
                employee.leave_date = datetime(2026,11,15,tzinfo=timezone.utc)
                employee.last_pay_date = date(2026,11,30) if continued else None
        if cross:
            async with s.factory.begin() as db:
                source_period = AttendancePeriod(name=source,start_day=26,end_day=56,cross_month=True,scope_type='all',status='active')
                db.add(source_period)
                await db.flush()
                period_id = source_period.id
            bound = await s.a.post('/api/v1/payroll/attendance-periods',json=dict(employee_ids=[s.eid],period_id=period_id,
                pay_month=period,start_date='2026-10-26',end_date='2026-11-25'))
            assert bound.status_code == 200,bound.text
        specialist = await payroll_specialist(s)
        me = (await specialist.get('/api/v1/auth/me')).json()
        assert specialist.cookies.get('session_id') and not me['is_super']
        # 先锁另一份完整原单，后续只试算另一方案；原单金额和其税务快照须保留。
        old_trial = await specialist.post('/api/v1/payroll/calculate',json=dict(period=period,scheme_id=s.schemes[1],employee_ids=[s.eid]))
        assert old_trial.status_code == 200,old_trial.text
        old_id = old_trial.json()['task_id']
        locked = await specialist.post(f'/api/v1/payroll/tasks/{old_id}/lock',json={})
        assert locked.status_code == 200,locked.text
        original = await wage_snapshot(s,old_id)
        if case == 'bad_basis':
            before = await wage_snapshot(s,s.tids[0])
            async with s.factory.begin() as db:
                row = await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                    DailyAttendance.work_date == work_days[0]))
                damaged = deepcopy(row.normal_time_basis)
                damaged.pop('planned_utc_intervals')
                row.normal_time_basis = damaged
            rejected = await specialist.post('/api/v1/payroll/calculate',json=dict(
                period=period,scheme_id=s.schemes[0],employee_ids=[s.eid]))
            assert rejected.status_code == 404,rejected.text
            assert await wage_snapshot(s,s.tids[0]) == before
            assert await wage_snapshot(s,old_id) == original
            return
        async with s.factory() as db:
            inputs = [(r.id,deepcopy(r.normal_time_basis),r.actual_minutes,r.standard_minutes) for r in
                (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == s.eid).order_by(DailyAttendance.id))).all()]
        for _ in range(2):
            calculated = await specialist.post('/api/v1/payroll/calculate',json=dict(period=period,scheme_id=s.schemes[0],employee_ids=[s.eid]))
            assert calculated.status_code == 200,calculated.text
            task_id = calculated.json()['task_id']
            current = await wage_snapshot(s,task_id)
            assert current['items']['BASE']['amount'] == expected_gross
            assert current['detail']['gross_pay'] == expected_gross
            assert current['detail']['salary_rate_basis']['fixed_salary_attendance']['policy'] == 'fixed-salary-elapsed-day-v1'
            assert await wage_snapshot(s,old_id) == original
            if partial or continued:
                assert current['detail']['salary_rate_basis']['day_salary_proration']['mode'] == 'partial'
        if case.startswith('old_draft_'):
            async with s.factory.begin() as db:
                detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == task_id,PayrollDetail.employee_id == s.eid))
                if case == 'old_draft_none': detail.salary_rate_basis = None
                else:
                    old = deepcopy(detail.salary_rate_basis)
                    if case == 'old_draft_old_rounding':
                        assert old['day_salary_proration'].pop('preserve_formula_rounding') is True
                    else:
                        old.pop('day_salary_proration')
                    detail.salary_rate_basis = old
            before = await wage_snapshot(s,task_id)
            attempted = await specialist.post(f'/api/v1/payroll/tasks/{task_id}/lock',json={})
            if case in ('old_draft_none','old_draft_without_plan','old_draft_old_rounding'):
                assert attempted.status_code == 409 and '重新试算' in attempted.text,attempted.text
                assert await wage_snapshot(s,task_id) == before
                retrial = await specialist.post('/api/v1/payroll/calculate',json=dict(period=period,scheme_id=s.schemes[0],employee_ids=[s.eid]))
                assert retrial.status_code == 200,retrial.text
            else:
                assert attempted.status_code == 200,attempted.text
        final = await specialist.post(f'/api/v1/payroll/tasks/{task_id}/lock',json={})
        assert final.status_code == 200,final.text
        final_snapshot = await wage_snapshot(s,task_id)
        assert (await specialist.post(f'/api/v1/payroll/tasks/{task_id}/lock',json={})).json()['idempotent']
        assert await wage_snapshot(s,task_id) == final_snapshot
        assert await wage_snapshot(s,old_id) == original
        async with s.factory() as db:
            assert inputs == [(r.id,deepcopy(r.normal_time_basis),r.actual_minutes,r.standard_minutes) for r in
                (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == s.eid).order_by(DailyAttendance.id))).all()]
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PunchRecord).where(PunchRecord.source_system == source))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system == source))
            await db.execute(delete(PunchSourceTimeVersion).where(PunchSourceTimeVersion.source_system == source))
            await db.execute(delete(AttendanceGroupTimezoneHistory).where(AttendanceGroupTimezoneHistory.employee_id == s.eid))
            if group_id is not None: await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id == group_id))
            if period_id is not None:
                await db.execute(delete(PayrollAttendancePeriod).where(PayrollAttendancePeriod.employee_id == s.eid))
                await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == period_id))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == s.eid,DailyAttendance.shift_id.in_(added_shifts)))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid,ShiftSchedule.shift_id.in_(added_shifts)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(added_shifts)))
