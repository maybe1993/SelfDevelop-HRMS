"""从启用规则、实际打卡和日报到工资与税费。仅在服务器的合成库执行。"""
from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from app.models.attendance import AttendanceShift, DailyAttendance, HolidayCalendar, LeaveQuota, LeaveType, OvertimeRule, PunchRecord, ShiftSchedule
from app.models.payroll import PayrollDetail, PayslipIssue, SalaryItem
from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent
from app.services.payroll_overtime_compensation import verified_compensation_views
from tests.rbac_client import patch_user
from tests.test_annual_payroll_api import annual_api, plan, trial  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import (
    assign, day, lock, rates_case, recalculate_attendance, save_salary, statement, wage,
)
from tests.test_overtime_execution import values
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def prepared_compensation(case):
    from app.models.comp_credit import OvertimeLeaveCredit
    codes = 'otw_' + uuid4().hex[:10]
    case.ot_prefix = codes
    own_type = None
    try:
        async with case.factory() as db:
            current = (await db.scalars(select(LeaveType).where(LeaveType.status == 'active',
                                                               LeaveType.special_kind == 'compensatory'))).all()
            assert len(current) <= 1
            if not current:
                own_type = LeaveType(key=codes, name='合成调休', special_kind='compensatory', unit='hour',
                                     min_minutes=30, ot_type_scope='all', expiry_months=0, is_public_rest=False)
                db.add(own_type)
            await db.commit()
            for code, name, formula in [('MINUTES', '付费分钟核对', 'total_ot_minutes'),
                                        ('ALL_PAY', '三类加班费核对', 'total_ot_pay')]:
                db.add(SalaryItem(scheme_id=case.schemes[0], code=code, name=name, formula=formula, item_type='statistical'))
            await db.commit()
        yield case
    finally:
        async with case.factory() as db:
            sources = select(OvertimeRule.id).where(OvertimeRule.code.startswith(codes))
            versions = select(AttendanceRuleVersion.id).where(AttendanceRuleVersion.source_id.in_(sources))
            await db.execute(delete(OvertimeLeaveCredit).where(OvertimeLeaveCredit.employee_id == case.eid))
            await db.execute(delete(LeaveQuota).where(LeaveQuota.employee_id == case.eid))
            await db.execute(delete(OvertimeExecutionEvent).where(OvertimeExecutionEvent.version_id.in_(versions)))
            await db.execute(delete(AttendanceRuleVersion).where(AttendanceRuleVersion.source_id.in_(sources)))
            await db.execute(delete(OvertimeRule).where(OvertimeRule.id.in_(sources)))
            await db.execute(delete(HolidayCalendar).where(HolidayCalendar.name == codes))
            own_shift = select(AttendanceShift.id).where(AttendanceShift.code == codes)
            await db.execute(delete(DailyAttendance).where(DailyAttendance.employee_id == case.eid,
                                                          DailyAttendance.shift_id.in_(own_shift)))
            await db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id == case.eid,
                                                        ShiftSchedule.shift_id.in_(own_shift)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.code == codes))
            if own_type is not None:
                await db.execute(delete(LeaveType).where(LeaveType.key == codes))
            await db.commit()


@pytest_asyncio.fixture
async def overtime_case(rates_case):
    async with prepared_compensation(rates_case) as case:
        yield case


async def enable(case, date_number, mode, ratio, kind='workday', *, min_minutes=30):
    if mode == 'compensatory':
        # 标准工时下只有休息日加班可转调休。真实安排休息班，再按一小时打卡。
        kind = 'restday'
        async with case.factory() as db:
            shift_id = getattr(case, 'rest', None)
            if shift_id is None:
                rest = AttendanceShift(code=case.ot_prefix, name='合成休息班', shift_kind='rest',
                                       start_minute=0, end_minute=0, status='active')
                db.add(rest)
                await db.flush()
                shift_id = rest.id
            await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
                PunchRecord.work_date == day(date_number), PunchRecord.punch_type == 'punch_out').values(punch_minute=600))
            await db.commit()
        assign = await case.a.post('/api/v1/attendance/schedule/assign', json={'items':[
            dict(employee_id=case.eid,work_date=day(date_number).isoformat(),shift_id=shift_id)]})
        assert assign.status_code == 200, assign.text
    fields = values(rule_type=kind, pay_mode=mode, ratio=Decimal(ratio), compensatory_ratio=Decimal('1'), min_minutes=min_minutes,
                    min_apply_hours=Decimal('0'), scope_values=f'[{case.eid}]')
    async with case.factory() as db:
        source = OvertimeRule(code=f'{case.ot_prefix}_{date_number}', name='分日补偿核对', **fields)
        db.add(source)
        await db.commit()
        await db.refresh(source)
        source_id = source.id
    reviewed = await case.a.get(f'/api/v1/attendance/rule-versions/sources/{source_id}')
    assert reviewed.status_code == 200, reviewed.text
    body = dict(source_id=source_id, expected_digest=reviewed.json()['digest'],
                effective_from=day(date_number).isoformat(), effective_to=day(date_number).isoformat())
    result = await case.a.post('/api/v1/attendance/rule-versions', json=body)
    assert result.status_code == 201, result.text
    version = result.json()
    result = await case.a.post(f"/api/v1/attendance/rule-versions/{version['id']}/execution/enabled",
                               json=dict(expected_digest=version['digest'], expected_event_id=0))
    assert result.status_code == 200, result.text
    return version


async def result_day(case, number):
    async with case.factory() as db:
        return await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == case.eid,
                                                              DailyAttendance.work_date == day(number)))


async def payroll_specialist(case):
    return await role_login(case, ['payroll:read', 'payroll:calculate', 'payroll:lock'],
                            {'payroll:view_amount': {'payroll': 'visible'}})


async def test_specialist_adopts_multiplier_only_on_its_effective_day_and_keeps_locked_amount(overtime_case):
    case = overtime_case
    async with case.factory() as db:
        regular_shift = await db.scalar(select(ShiftSchedule.shift_id).where(
            ShiftSchedule.employee_id == case.eid, ShiftSchedule.work_date == day(16)))
        await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
            PunchRecord.work_date == day(3), PunchRecord.punch_type == 'punch_out').values(punch_minute=1110))
        await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
            PunchRecord.work_date == day(17), PunchRecord.punch_type == 'punch_out').values(punch_minute=1140))
        await db.commit()
    await assign(case, [(3, regular_shift), (17, regular_shift)])
    await save_salary(case, 3, '17400')
    minimum_rule = await enable(case, 3, 'ot_pay', '2', min_minutes=60)
    version = await enable(case, 16, 'ot_pay', '2.5')
    await recalculate_attendance(case)
    for number in (2, 16, 17):
        assert (await result_day(case, number)).workday_ot_minutes == 60
    no_pay = await result_day(case, 3)
    assert no_pay.workday_ot_minutes == 0 and no_pay.overtime_basis['raw_minutes'] == 30

    specialist = await payroll_specialist(case)
    calculated = await trial(case, client=specialist)
    assert calculated.status_code == 200, calculated.text
    draft = await statement(case)
    basis = draft['detail']['salary_rate_basis']
    assert [row['start'] for row in basis['segments']] == ['2026-11-01', '2026-11-03']
    below_minimum, choice = basis['overtime_compensation']
    assert (below_minimum['day'], below_minimum['version_id'], below_minimum['effective_minutes']) == (
        '2026-11-03', minimum_rule['id'], 0)
    assert (choice['day'], choice['version_id'], choice['profile_id'], Decimal(choice['ratio'])) == (
        '2026-11-16', version['id'], basis['segments'][1]['profile_id'], Decimal('2.5'))
    # 2 日 50×1.5，16 日 100×2.5，17 日恢复默认倍率 100×1.5。
    assert draft['lines']['MINUTES']['amount'] == 180
    assert draft['lines']['WORK_OT']['amount'] == draft['lines']['ALL_PAY']['amount'] == 475
    task_detail_path = f'/api/v1/payroll/tasks/{case.tids[0]}/details'
    detail_path = f"/api/v1/payroll/details/{draft['detail']['id']}"
    expected = [
        {'day': '2026-11-03', 'scene': 'workday', 'effective_minutes': 0,
         'pay_mode': 'ot_pay', 'ratio': below_minimum['ratio']},
        {'day': '2026-11-16', 'scene': 'workday', 'effective_minutes': 60,
         'pay_mode': 'ot_pay', 'ratio': choice['ratio']},
    ]
    review = await specialist.get(task_detail_path)
    assert review.status_code == 200
    row, = review.json()['items']
    assert row['salary_rate_explanation']['overtime_compensation'] == expected

    lock_path = f'/api/v1/payroll/tasks/{case.tids[0]}/lock'
    saved = await specialist.post(lock_path, json={})
    assert saved.status_code == 200, saved.text
    original = await statement(case)
    assert original['task']['locked_by_user_id'] == case.uid and original['tax']

    await save_salary(case, 17, '26100')
    await enable(case, 17, 'ot_pay', '3')
    assert (await trial(case, client=specialist)).status_code in (404, 409)
    repeated = await specialist.post(lock_path, json={})
    assert repeated.status_code == 200 and repeated.json()['idempotent'] is True
    reader, signed_in = await case.login()
    assert signed_in.status_code == 200
    readback = await reader.get(detail_path)
    assert readback.status_code == 200 and readback.json()['status'] == 'locked'
    assert readback.json()['salary_rate_explanation']['overtime_compensation'] == expected
    assert Decimal(next(row['amount'] for row in readback.json()['items'] if row['code'] == 'WORK_OT')) == 475
    assert await statement(case) == original

    hidden = await role_login(case, ['payroll:read'], {'payroll:view_amount': {'approval': 'visible'}})
    restricted_detail = await hidden.get(detail_path)
    restricted_task = await hidden.get(task_detail_path)
    assert restricted_detail.status_code == restricted_task.status_code == 200
    hidden_row, = restricted_task.json()['items']
    for restricted in (restricted_detail.json(), hidden_row):
        assert restricted['gross_pay'] == '***'
        assert 'overtime_compensation' not in (restricted['salary_rate_explanation'] or {})

    detail_id = draft['detail']['id']
    try:
        assert (await case.a.post(detail_path + '/payslip')).status_code == 201
        assert (await patch_user(case.a, case.uid, {'employee_id': case.eid})).status_code == 200
        try:
            employee = await role_login(case, ['portal:access'], {})
            payslip = await employee.get(f'/api/v1/payroll/my/payslips/{detail_id}')
            assert payslip.status_code == 200
            assert 'overtime_compensation' not in (payslip.json()['salary_rate_explanation'] or {})
        finally:
            assert (await patch_user(case.a, case.uid, {'clear_employee': True})).status_code == 200
    finally:
        async with case.factory() as db:
            await db.execute(delete(PayslipIssue).where(PayslipIssue.detail_id == detail_id))
            await db.commit()


async def test_specialist_locks_natural_annual_month_using_each_overtime_days_salary(annual_api):
    case = annual_api
    path = f'/api/v1/hr/employees/{case.eid}/salary-profile'
    profiles = await case.a.get(path + 's')
    assert profiles.status_code == 200
    changed = await case.a.put(path, json={
        'expected_configuration_token': profiles.json()['configuration_token'],
        'effective_from': day(12).isoformat(), 'annual_salary': '240000',
        'annual_payout_mode': 'quarterly', 'monthly_payout_ratio': '1',
    })
    assert changed.status_code == 200, changed.text
    await plan(case)
    async with case.factory() as db:
        await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
            PunchRecord.work_date.in_([day(2), day(16)]), PunchRecord.punch_type == 'punch_out').values(punch_minute=1140))
        db.add(SalaryItem(scheme_id=case.schemes[0], code='WORK_OT', name='年薪方案实际加班费',
                         formula='workday_ot_pay', item_type='income'))
        await db.commit()
    await recalculate_attendance(case)
    specialist = await payroll_specialist(case)
    calculated = await trial(case, client=specialist)
    assert calculated.status_code == 200, calculated.text
    draft = await statement(case)
    basis = draft['detail']['salary_rate_basis']
    assert draft['detail']['attendance_period_basis'] is None
    assert 'overtime_compensation' not in basis
    assert [(row['start'], row['workday_ot']) for row in basis['segments']] == [
        ('2026-11-01', 60), ('2026-11-12', 60)]
    # 两天各一小时，年薪折月后时薪分别为 57.47 和 114.94，均使用 1.5 倍。
    amount = Decimal('258.62')
    assert draft['lines']['WORK_OT']['amount'] == draft['detail']['gross_pay'] == amount
    saved = await specialist.post(f'/api/v1/payroll/tasks/{case.tids[0]}/lock', json={})
    assert saved.status_code == 200, saved.text
    locked = await statement(case)
    assert locked['task']['locked_by_user_id'] == case.uid and locked['tax']
    assert locked['detail']['annual_payroll_basis'] == draft['detail']['annual_payroll_basis']
    assert locked['detail']['salary_rate_basis'] == basis
    readback = await specialist.get(f"/api/v1/payroll/details/{locked['detail']['id']}")
    assert readback.status_code == 200 and readback.json()['status'] == 'locked'
    assert Decimal(readback.json()['gross_pay']) == amount
    assert 'overtime_compensation' not in (readback.json()['salary_rate_explanation'] or {})


async def test_compensated_rest_day_excluded_and_later_workday_paid_at_changed_hourly_rate(overtime_case):
    case = overtime_case
    await save_salary(case,16,'17400')
    await enable(case,2,'compensatory','2')
    await enable(case,16,'ot_pay','2.5')
    await recalculate_attendance(case)
    assert (await result_day(case,2)).restday_ot_minutes == 60
    assert (await result_day(case,16)).workday_ot_minutes == 60
    from app.models.comp_credit import OvertimeLeaveCredit
    async with case.factory() as db:
        credit = (await db.scalars(select(OvertimeLeaveCredit).where(
            OvertimeLeaveCredit.employee_id == case.eid))).one()
        assert credit.work_date == day(2) and credit.credited_minutes == 60
    assert (await wage(case)).status_code == 200
    trial = await statement(case)
    assert trial['lines']['MINUTES']['amount'] == 60
    assert trial['lines']['WORK_OT']['amount'] == trial['lines']['ALL_PAY']['amount'] == 250
    entries = trial['detail']['salary_rate_basis']['overtime_compensation']
    assert [(v['day'],v['pay_mode'],v['effective_minutes']) for v in entries] == [
        ('2026-11-02','compensatory',60),('2026-11-16','ot_pay',60)]
    assert (await lock(case)).status_code == 200
    locked = await statement(case)
    assert locked['tax']
    detail = await case.a.get(f"/api/v1/payroll/details/{locked['detail']['id']}")
    assert detail.status_code == 200
    records = detail.json()['salary_rate_explanation']['overtime_compensation']
    assert [(item['day'], item['scene'], item['pay_mode'], Decimal(item['ratio'])) for item in records] == [
        ('2026-11-02', 'restday', 'compensatory', Decimal('1')),
        ('2026-11-16', 'workday', 'ot_pay', Decimal('2.5')),
    ]
    # 已锁工资采用了调休。将同一天改成原工作班、让它按默认规则付费，也必须先核对。
    async with case.factory() as db:
        shift = await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id == case.eid,
                                                                    ShiftSchedule.work_date == day(16)))
        await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
            PunchRecord.work_date == day(2), PunchRecord.punch_type == 'punch_out').values(punch_minute=1140))
        await db.commit()
    scheduled = await case.a.post('/api/v1/attendance/schedule/assign', json={'items':[
        dict(employee_id=case.eid,work_date=day(2).isoformat(),shift_id=shift)]})
    assert scheduled.status_code == 200
    recalculated = await case.a.post('/api/v1/attendance/calculate', json=dict(employee_ids=[case.eid],
        start_date=day(1).isoformat(), end_date=day(30).isoformat()))
    assert recalculated.status_code != 200 and '工资' in recalculated.text
    assert await statement(case) == locked
    async with case.factory() as db:
        entries = (await db.scalars(select(OvertimeLeaveCredit).where(OvertimeLeaveCredit.employee_id == case.eid))).all()
        assert len(entries) == 1 and entries[0].credited_minutes == 60


async def test_distinct_actual_pay_rates_allow_daily_sum_and_minutes_but_single_rate_formula_needs_review(overtime_case):
    case = overtime_case
    await save_salary(case,16,'17400')
    await enable(case,2,'ot_pay','2')
    await enable(case,16,'ot_pay','2.5')
    await recalculate_attendance(case)
    assert (await wage(case)).status_code == 200
    before = await statement(case)
    assert before['lines']['MINUTES']['amount'] == 120 and before['lines']['ALL_PAY']['amount'] == 350
    async with case.factory() as db:
        await db.execute(update(SalaryItem).where(SalaryItem.scheme_id == case.schemes[0], SalaryItem.code == 'ALL_PAY')
                         .values(formula='workday_ot_rate'))
        await db.commit()
    denied = await wage(case)
    assert denied.status_code != 200 and '工作日' in denied.text and '多个付费倍率' in denied.text
    assert (await lock(case)).status_code == 409
    assert await statement(case) == before
    async with case.factory() as db:
        await db.execute(update(SalaryItem).where(SalaryItem.scheme_id == case.schemes[0], SalaryItem.code == 'ALL_PAY')
                         .values(formula='workday_ot_pay'))
        await db.commit()
    assert (await wage(case)).status_code == 200 and (await lock(case)).status_code == 200


async def test_paid_rest_and_holiday_minutes_use_their_own_rates(overtime_case):
    case = overtime_case
    async with case.factory() as db:
        db.add(HolidayCalendar(holiday_date=day(9), kind='holiday', name=case.ot_prefix, year=2026))
        for n in (8,9):
            for side, minute in [('punch_in',540),('punch_out',600)]:
                db.add(PunchRecord(employee_id=case.eid,work_date=day(n),punch_type=side,punch_minute=minute,
                    source_system='csv',external_id=f'{case.ot_prefix}_{n}_{side}',content_hash='a'*64))
        await db.commit()
    await enable(case,8,'ot_pay','2.5','restday')
    await enable(case,9,'ot_pay','3.5','holiday')
    await recalculate_attendance(case)
    assert (await result_day(case,8)).restday_ot_minutes == 60
    assert (await result_day(case,9)).holiday_ot_minutes == 60
    assert (await wage(case)).status_code == 200
    state = await statement(case)
    assert state['lines']['MINUTES']['amount'] == 240
    # 未启用规则的两次工作日加班各 75 元，休息日 125 元、节假日 175 元。
    assert state['lines']['ALL_PAY']['amount'] == 450
    assert (await lock(case)).status_code == 200


async def test_incomplete_day_cannot_pay_and_other_day_remains_verifiable(overtime_case):
    case = overtime_case
    await enable(case,2,'compensatory','2')
    await enable(case,16,'ot_pay','1.5')
    await recalculate_attendance(case)
    assert (await wage(case)).status_code == 200
    before = await statement(case)
    async with case.factory() as db:
        rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == case.eid,
            DailyAttendance.work_date.in_([day(2), day(16)])).order_by(DailyAttendance.work_date))).all()
        # 老日报没有补偿字段。付费旧规则可以核对，不能把调休规则当作旧付费。
        for row in rows:
            old = dict(row.overtime_basis)
            old.pop('pay_mode')
            old.pop('compensatory_ratio')
            row.overtime_basis = old
        await db.commit()
        views = await verified_compensation_views(db, rows)
        assert views[rows[0].id] == {'state':'review'}
        assert views[rows[1].id]['state'] == 'verified' and views[rows[1].id]['pay_mode'] == 'ot_pay'
    assert (await wage(case)).status_code != 200
    assert (await lock(case)).status_code == 409
    assert await statement(case) == before


async def test_locked_wage_keeps_its_paid_overtime_after_later_compensation_registration(overtime_case):
    case = overtime_case
    # 先用旧版原有的工资依据锁定，再尝试切换为调休。
    assert (await wage(case)).status_code == 200 and (await lock(case)).status_code == 200
    original = await statement(case)
    assert original['lines']['WORK_OT']['amount'] == 150
    await enable(case,2,'compensatory','2')
    recalc = await case.a.post('/api/v1/attendance/calculate', json=dict(employee_ids=[case.eid],
        start_date=day(1).isoformat(), end_date=day(30).isoformat()))
    assert recalc.status_code != 200 and '工资' in recalc.text
    assert (await wage(case)).status_code != 200
    assert (await lock(case)).json()['idempotent']
    assert await statement(case) == original


async def test_annual_non_payment_month_uses_day_rate_without_paying_compensated_hours(annual_api):
    async with prepared_compensation(annual_api) as case:
        weekends = [day(n) for n in range(1, 31) if day(n).weekday() >= 5]
        async with case.factory() as db:
            # 共用的年薪样本每天都打卡。本例只让 2 日与 16 日发生加班。
            await db.execute(delete(PunchRecord).where(
                PunchRecord.employee_id == case.eid, PunchRecord.work_date.in_(weekends)))
            await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
                PunchRecord.work_date.in_([day(2),day(16)]), PunchRecord.punch_type == 'punch_out')
                .values(punch_minute=1140))
            db.add(SalaryItem(scheme_id=case.schemes[0],code='OVERTIME',name='年薪方案实际加班费',
                              formula='total_ot_pay',item_type='income'))
            await db.commit()
        await enable(case,2,'compensatory','2')
        async with case.factory() as db:
            rest_id = await db.scalar(select(ShiftSchedule.shift_id).where(
                ShiftSchedule.employee_id == case.eid, ShiftSchedule.work_date == day(2)))
        await assign(case, [(weekend.day, rest_id) for weekend in weekends])
        await enable(case,16,'ot_pay','2.5')
        await recalculate_attendance(case)
        assert (await result_day(case,2)).restday_ot_minutes == 60
        assert (await result_day(case,16)).workday_ot_minutes == 60
        response = await wage(case)
        assert response.status_code == 200, response.text
        calc = await statement(case)
        assert calc['lines']['MINUTES']['amount'] == 60
        from app.services.payroll_insurance import hourly_rate, q2
        paid = q2(hourly_rate(Decimal('10000'),Decimal('21.75'),Decimal('8')) * Decimal('2.5'))
        assert calc['lines']['OVERTIME']['amount'] == calc['detail']['gross_pay'] == paid
        assert calc['detail']['annual_payroll_basis']
        assert (await lock(case)).status_code == 200
        assert (await statement(case))['tax']

async def test_partial_historical_credit_record_requires_reconciliation_before_wage_lock(overtime_case):
    from app.models.comp_credit import OvertimeLeaveCredit
    case = overtime_case
    await enable(case,2,'compensatory','2')
    await recalculate_attendance(case)
    assert (await wage(case)).status_code == 200
    before = await statement(case)
    async with case.factory() as db:
        # 模拟恢复后的资料不全：同一天的额度来源只剩30分钟，日报记60分钟。
        await db.execute(update(OvertimeLeaveCredit).where(OvertimeLeaveCredit.employee_id == case.eid)
                         .values(credited_minutes=Decimal('30')))
        await db.commit()
    assert (await wage(case)).status_code != 200
    assert (await lock(case)).status_code == 409
    assert await statement(case) == before

async def test_legacy_or_incomplete_locked_salary_keeps_unproven_days_for_review():
    from app.services.payroll_overtime_compensation import _locked_choice
    old = {'segments':[dict(workday_ot=120, restday_ot=0, holiday_ot=0)]}
    assert _locked_choice(old, day(2)) == ('unknown',None)
    assert _locked_choice({'segments':[dict(workday_ot=0, restday_ot=0, holiday_ot=0)]},day(2)) == ('none',0)
    damaged = dict(old,overtime_days=[])
    assert _locked_choice(damaged,day(2)) == ('unknown',None)
    actual = dict(old,overtime_days=[dict(day=day(2).isoformat(),scene='workday',pay_mode='ot_pay',effective_minutes=120)])
    assert _locked_choice(actual,day(2)) == ('ot_pay',120)
    assert _locked_choice(actual,day(16)) == ('none',0)


async def test_golden_three_overtime_payments_lock_once_and_keep_separate_lines(overtime_case):
    """PAY-G06、G07。时薪 50，两次工作日各一小时、休息日及节假日各一小时。"""
    case = overtime_case
    async with case.factory.begin() as db:
        db.add(HolidayCalendar(holiday_date=day(9), kind='holiday', name=case.ot_prefix, year=2026))
        for code, label, formula in (
            ('REST_OT', '休息日加班费', 'restday_ot_pay'),
            ('HOLIDAY_OT', '节假日加班费', 'holiday_ot_pay'),
        ):
            db.add(SalaryItem(scheme_id=case.schemes[0], code=code, name=label, formula=formula, item_type='income'))
        for n in (8, 9):
            for side, minute in [('punch_in', 540), ('punch_out', 600)]:
                db.add(PunchRecord(employee_id=case.eid, work_date=day(n), punch_type=side, punch_minute=minute,
                                   source_system='csv', external_id=f'{case.ot_prefix}_{n}_{side}', content_hash='a'*64))
    await enable(case, 8, 'ot_pay', '2', 'restday')
    await enable(case, 9, 'ot_pay', '3', 'holiday')
    await recalculate_attendance(case)
    assert (await result_day(case, 8)).restday_ot_minutes == 60
    assert (await result_day(case, 9)).holiday_ot_minutes == 60
    specialist = await payroll_specialist(case)
    calculated = await trial(case, client=specialist)
    assert calculated.status_code == 200, calculated.text
    draft = await statement(case)
    amounts = dict(BASE=8700, WORK_OT=150, REST_OT=100, HOLIDAY_OT=150, MINUTES=240, ALL_PAY=400, SIHF=600)
    assert {k: v['amount'] for k, v in draft['lines'].items()} == amounts
    lock_url = f"/api/v1/payroll/tasks/{calculated.json()['task_id']}/lock"
    locked = await specialist.post(lock_url, json={})
    assert locked.status_code == 200 and not locked.json()['idempotent']
    before = await statement(case)
    assert before['task']['locked_by_user_id'] == case.uid
    retry = await specialist.post(lock_url, json={})
    assert retry.status_code == 200 and retry.json()['idempotent']
    reader, signed_in = await case.login()
    assert signed_in.status_code == 200 and reader.cookies['session_id'] != specialist.cookies['session_id']
    found = await reader.get(f"/api/v1/payroll/details/{draft['detail']['id']}")
    assert found.status_code == 200
    wage_view = found.json()
    assert wage_view['status'] == 'locked'
    assert {row['code']: Decimal(row['amount']) for row in wage_view['items']} == amounts
    assert tuple(Decimal(wage_view[k]) for k in ('gross_pay', 'tax', 'final_net_pay')) == (9100, 105, 8395)
    assert await statement(case) == before
