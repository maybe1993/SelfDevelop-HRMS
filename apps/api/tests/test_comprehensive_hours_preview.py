"""综合工时只读预览，使用独立数据库、真实 Cookie 及正常业务入口。"""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import AttendancePeriod, AttendanceShift, ComprehensiveHoursRule, DailyAttendance, LeaveQuota, LeaveType, PunchRecord, ShiftSchedule
from app.models.comprehensive_hours import ComprehensiveHoursSettlement
from app.models.payroll import SalaryItem
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from app.services.comprehensive_hours import period_window
from app.services.employment_cutoffs import shanghai_today
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import rates_case, recalculate_attendance, lock, statement, wage
from tests.test_payroll_overtime_compensation import enable, overtime_case
from tests.test_payroll_transactions import payroll_transactions


BASE = '/api/v1/attendance/settings/comprehensive-hours'


def test_cycle_is_anchored_to_effective_month_and_covers_leap_year():
    window = (date(2027, 12, 1), date(2028, 2, 29))
    for month in ('2027-12', '2028-01', '2028-02'):
        assert period_window(month, '2027-09', 3) == window
    with pytest.raises(ValueError, match='早于'):
        period_window('2027-08', '2027-09', 3)
    with pytest.raises(ValueError, match='生效月'):
        period_window('2027-09', '0000-05', 3)


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.asyncio
async def test_cross_month_preview_requires_real_read_and_both_scopes_and_preserves_sources(contract_directory_reads):
    case = contract_directory_reads
    eid, other = case.cd_people
    today = shanghai_today()
    end = today.replace(day=1) - timedelta(days=1)
    start = (end.replace(day=1) - timedelta(days=1)).replace(day=1)
    assert (date.fromisoformat(case.cd_start)) <= start
    period = (start.strftime('%Y-%m'), end.strftime('%Y-%m'))
    source = {'name': uuid4().hex, 'scope_type': 'employee', 'scope_values': [eid],
              'cycle_months': 2, 'effective_month': period[0], 'standard_hours': 12}
    rule_ids, shift_ids = [], []
    leave_key = None
    attendance_period_id = None

    async def rule(**changes):
        item = ok(await case.a.post(BASE, json=source | changes), 201)
        rule_ids.append(item['id'])
        return f'{BASE}/{item["id"]}/period-preview'

    async def snapshot():
        async with case.factory() as db:
            values = (await db.scalars(select(DailyAttendance).where(
                DailyAttendance.employee_id == eid).order_by(DailyAttendance.work_date))).all()
            return [(item.id, item.updated_at, item.input_signature, item.actual_minutes) for item in values]

    async def make_shift(name, minutes, kind):
        result = ok(await case.a.post('/api/v1/attendance/shifts', json={
            'code': uuid4().hex[:12], 'name': name, 'start_minute': (540 if minutes else 0),
            'end_minute': (540 + minutes if minutes else 0), 'shift_kind': kind,
            'punch_required': False,
        }), 201)
        shift_ids.append(result['id'])
        return result['id']

    def assignment(day, shift):
        return {'employee_id': eid, 'work_date': day.isoformat(), 'shift_id': shift}

    try:
        preview = await rule()
        missing_month = ok(await case.a.post(await rule(effective_month=None),
            json={'employee_id': eid, 'month': period[1]}))
        assert missing_month['status'] == 'needs_review' and '生效月' in missing_month['issues'][0]
        assert missing_month['start_date'] is None and missing_month['actual_minutes'] is None
        incomplete = ok(await case.a.post(preview, json={'employee_id': eid, 'month': period[1]}))
        assert incomplete['status'] == 'needs_review' and incomplete['standard_minutes'] == 720
        assert incomplete['actual_minutes'] is None and '缺少日报' in incomplete['issues'][0]

        rest = await make_shift('综合工时休息班', 0, 'rest')
        work = await make_shift('综合工时八小时班', 480, 'fixed')
        dates = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
        ok(await case.a.post('/api/v1/attendance/schedule/assign', json={
            'items': [assignment(day, work if day in (start, end) else rest) for day in dates],
        }))
        ok(await case.a.post('/api/v1/attendance/calculate', json={
            'employee_ids': [eid], 'start_date': start.isoformat(), 'end_date': end.isoformat(),
        }))
        before = await snapshot()
        assert len(before) == len(dates)
        admin = ok(await case.a.post(preview, json={'employee_id': eid, 'month': period[0]}))
        assert admin['status'] == 'ready' and admin['issues'] == []
        assert (admin['start_date'], admin['end_date']) == (start.isoformat(), end.isoformat())
        assert (admin['standard_minutes'], admin['actual_minutes'], admin['difference_minutes']) == (720, 960, 240)
        assert admin['remaining_excess_minutes'] == 240

        reader = await role_login(case, ['attendance:read'], {})
        assert ok(await reader.post(preview, json={'employee_id': eid, 'month': period[1]})) == admin
        assert (await reader.post(BASE, json=source)).status_code == 403
        assert (await reader.post(preview, json={'employee_id': other, 'month': period[1]})).status_code == 404
        cross_scope = await rule(scope_values=[eid, other])
        assert (await patch_role(case.a, case.rid, {'data_scope_type': 'dept'})).status_code == 200
        department = await role_login(case, ['attendance:read'], {})
        assert ok(await department.post(preview, json={'employee_id': eid, 'month': period[1]})) == admin
        assert (await department.post(cross_scope, json={'employee_id': eid, 'month': period[1]})).status_code == 404
        assert (await department.post(cross_scope, json={'employee_id': other, 'month': period[1]})).status_code == 404
        limited = await role_login(case, ['portal:access'], {})
        assert (await limited.post(preview, json={'employee_id': eid, 'month': period[1]})).status_code == 403
        assert await snapshot() == before

        shifted_rule = await rule(standard_hours_mode='shift', standard_hours=None)
        shifted = ok(await case.a.post(shifted_rule, json={'employee_id': eid, 'month': period[1]}))
        assert shifted['status'] == 'ready' and shifted['standard_minutes'] == shifted['actual_minutes'] == 960
        ok(await case.a.post('/api/v1/attendance/schedule/assign', json={'items': [assignment(end, rest)]}))
        stale = ok(await case.a.post(preview, json={'employee_id': eid, 'month': period[1]}))
        assert stale['status'] == 'needs_review' and stale['actual_minutes'] is None
        assert '重新计算' in stale['issues'][0] and await snapshot() == before

        ok(await case.a.post('/api/v1/attendance/schedule/assign', json={'items': [assignment(end, work)]}))
        ok(await case.a.post('/api/v1/attendance/calculate', json={
            'employee_ids': [eid], 'start_date': start.isoformat(), 'end_date': end.isoformat(),
        }))
        leave_key = 'ch_' + uuid4().hex[:12]
        async with case.factory() as db:
            db.add(LeaveType(key=leave_key, name='综合工时隔离调休', special_kind='compensatory',
                unit='hour', allow_overdraft=False, is_public_rest=False, expiry_months=0))
            db.add(LeaveQuota(employee_id=eid, leave_type=leave_key, year=today.year, granted_days=Decimal('.375')))
            await db.commit()
        first_monthly = await rule(cycle_months=1, standard_hours=13, under_hours_mode='comp_offset')
        first_body = {'employee_id': eid, 'month': period[0]}
        plan = ok(await case.a.post(first_monthly, json=first_body))
        assert plan['available_actions'] == ['carry', 'settle']
        assert (plan['settlement_balance_minutes'], plan['expected_comp_debit_minutes'],
                plan['expected_carry_out_minutes']) == (-300, 180, -120)
        decision = {**first_body, 'action':'settle', 'source_digest':plan['source_digest'], 'reason':'合成月末确认'}
        observer, response = await case.login(is_admin=True)
        ok(response)
        scoped_plan = ok(await observer.post(cross_scope, json=first_body))
        scoped_writer = await role_login(case, ['attendance:read', 'attendance:write'], {})
        outside_rule = {**decision, 'source_digest': scoped_plan['source_digest']}
        assert (await scoped_writer.post(cross_scope.replace('period-preview', 'period-confirm'),
                                         json=outside_rule)).status_code == 404
        assert ok(await observer.get(cross_scope.replace('period-preview', 'period-confirmation'),
                                     params=first_body)) is None

        readonly = await role_login(case, ['attendance:read'], {})
        confirm_url = first_monthly.replace('period-preview', 'period-confirm')
        first_lookup = first_monthly.replace('period-preview', 'period-confirmation')
        assert (await readonly.post(confirm_url, json=decision)).status_code == 403
        assert ok(await observer.get(first_lookup, params=first_body)) is None
        saved = ok(await case.a.post(confirm_url, json=decision))
        assert saved['comp_debit_minutes'] == 180 and saved['carry_out_minutes'] == -120
        assert saved['actor_id'] == case.aid and saved['actor_name']
        assert ok(await case.a.post(confirm_url, json=decision)) == saved
        assert (await case.a.post(confirm_url, json={**decision, 'reason':'重复覆盖'})).status_code == 409
        assert ok(await readonly.get(first_lookup, params=first_body)) == saved
        second_monthly = await rule(cycle_months=1, standard_hours=3)
        plan = ok(await case.a.post(second_monthly, json={'employee_id': eid, 'month': period[1]}))
        assert (plan['difference_minutes'], plan['carry_in_minutes'], plan['settlement_balance_minutes']) == (300, -120, 180)
        assert plan['prior_confirmation_id'] == saved['id']
        attendance_period_id = ok(await case.a.post('/api/v1/attendance/settings/periods', json={
            'name':uuid4().hex,'start_day':1,'end_day':31,'scope_type':'department','scope_values':[case.cd_departments[0]],
        }), 201)['id']
        payment_month = (end + timedelta(days=1)).strftime('%Y-%m')
        ok(await case.a.post('/api/v1/payroll/attendance-periods', json={
            'period_id':attendance_period_id,'employee_ids':[eid],'start_date':end.replace(day=1).isoformat(),
            'end_date':end.isoformat(),'pay_month':payment_month,
        }))
        payment_plan = ok(await case.a.post(second_monthly, json={'employee_id':eid,'month':period[1]}))
        assert payment_plan['default_salary_month'] == payment_month and payment_plan['source_digest'] != plan['source_digest']
        assert (await patch_role(case.a, case.rid, {'data_scope_type': 'company'})).status_code == 200
        confirmer = await role_login(case, ['attendance:read', 'attendance:write'], {})
        second_confirm = second_monthly.replace('period-preview', 'period-confirm')
        second_lookup = second_monthly.replace('period-preview', 'period-confirmation')
        second_body = {'employee_id': eid, 'month': period[1]}
        settle = {**second_body, 'action': 'settle', 'reason': '按配置工资月确认',
                  'source_digest': payment_plan['source_digest']}
        override = await confirmer.post(second_confirm, json={
            **settle, 'reason': '尝试改发月份',
            'salary_month': (end + timedelta(days=45)).strftime('%Y-%m'),
        })
        assert override.status_code == 409 and '不能改选工资月份' in override.json()['message']
        assert ok(await observer.get(second_lookup, params=second_body)) is None
        assert ok(await observer.get(first_lookup, params=first_body)) == saved

        confirmed = ok(await confirmer.post(second_confirm, json=settle))
        assert confirmed['actor_id'] == case.uid and confirmed['actor_name']
        assert confirmed['salary_month'] == payment_month and confirmed['salary_minutes'] == 180
        assert confirmed['prior_confirmation_id'] == saved['id'] and confirmed['carry_in_minutes'] == -120
        assert confirmed['carry_out_minutes'] == 0 and confirmed['salary_included'] is False
        assert ok(await confirmer.post(second_confirm, json=settle)) == confirmed
        verifier = await role_login(case, ['attendance:read'], {})
        assert ok(await verifier.get(second_lookup, params=second_body)) == confirmed
        assert ok(await verifier.get(first_lookup, params=first_body)) == saved
        async with case.factory() as db:
            from app.services.comp_leave_usage import usable_at
            kind = await db.scalar(select(LeaveType).where(LeaveType.key == leave_key))
            assert await usable_at(db, eid, kind, today) == 0
            quota = await db.scalar(select(LeaveQuota).where(LeaveQuota.employee_id == eid, LeaveQuota.leave_type == leave_key))
            assert quota.granted_days == quota.used_days == Decimal('.375')
    finally:
        async with case.factory() as db:
            for model in (DailyAttendance, ShiftSchedule):
                await db.execute(delete(model).where(model.employee_id == eid, model.shift_id.in_(shift_ids)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(shift_ids)))
            await db.execute(delete(ComprehensiveHoursSettlement).where(ComprehensiveHoursSettlement.rule_id.in_(rule_ids)))
            if attendance_period_id:
                await db.execute(delete(PayrollAttendancePeriod).where(PayrollAttendancePeriod.period_id == attendance_period_id))
                await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == attendance_period_id))
            if leave_key:
                await db.execute(delete(LeaveQuota).where(LeaveQuota.employee_id == eid, LeaveQuota.leave_type == leave_key))
                await db.execute(delete(LeaveType).where(LeaveType.key == leave_key))
            await db.execute(delete(ComprehensiveHoursRule).where(ComprehensiveHoursRule.id.in_(rule_ids)))
            await db.commit()


@pytest.mark.asyncio
async def test_counts_effective_comp_minutes_and_locked_wage_without_subtracting_draft(overtime_case):
    case = overtime_case
    await enable(case, 2, 'compensatory', '2')
    await enable(case, 16, 'ot_pay', '2.5')
    await recalculate_attendance(case)
    assert (await wage(case)).status_code == 200
    rule_id = ok(await case.a.post(BASE, json={
        'name': uuid4().hex, 'scope_type': 'employee', 'scope_values': [case.eid],
        'effective_month': '2026-11', 'cycle_months': 1, 'standard_hours': 12,
    }), 201)['id']
    try:
        url = f'{BASE}/{rule_id}/period-preview'
        payload = {'employee_id': case.eid, 'month': '2026-11'}
        trial = ok(await case.a.post(url, json=payload))
        assert trial['status'] == 'ready', trial
        assert trial['paid_overtime_minutes'] == 0 and trial['comp_overtime_minutes'] == 60
        assert trial['remaining_excess_minutes'] == trial['difference_minutes'] - 60
        assert trial['unassigned_overtime_minutes'] == 60 and trial['available_actions'] == []
        premature = await case.a.post(url.replace('period-preview', 'period-confirm'), json={
            **payload, 'action': 'settle', 'source_digest': trial['source_digest'], 'reason': '尚未确定补偿去向',
        })
        assert premature.status_code == 409 and '加班未核对' in premature.json()['message']
        assert (await lock(case)).status_code == 200
        locked = ok(await case.a.post(url, json=payload))
        assert locked['status'] == 'ready', locked
        assert locked['paid_overtime_minutes'] == 60 and locked['comp_overtime_minutes'] == 60
        assert locked['unassigned_overtime_minutes'] == 0 and 'settle' in locked['available_actions']
        assert locked['remaining_excess_minutes'] == locked['difference_minutes'] - 120
        assert locked['source_digest'] != trial['source_digest']
    finally:
        async with case.factory() as db:
            await db.execute(delete(ComprehensiveHoursRule).where(ComprehensiveHoursRule.id == rule_id))
            await db.commit()


@pytest.mark.asyncio
async def test_salary_item_adopts_confirmed_minutes_only_once(rates_case):
    case = rates_case
    async with case.factory() as db:
        from sqlalchemy import update
        await db.execute(update(PunchRecord).where(PunchRecord.employee_id == case.eid,
            PunchRecord.work_date.in_((date(2026, 11, 2), date(2026, 11, 16))),
            PunchRecord.punch_type == 'punch_out').values(punch_minute=1080))
        db.add(SalaryItem(scheme_id=case.schemes[0], code='CH_HOURS', name='已确认综合工时',
            formula='comprehensive_overtime_minutes / 60 * hourly_rate', item_type='income'))
        await db.commit()
    await recalculate_attendance(case)
    rule_id = ok(await case.a.post(BASE, json={
        'name': uuid4().hex, 'scope_type': 'employee', 'scope_values': [case.eid],
        'effective_month': '2026-11', 'standard_hours': 12, 'overtime_out_mode': 'to_salary',
    }), 201)['id']
    try:
        url = f'{BASE}/{rule_id}'
        body = {'employee_id':case.eid,'month':'2026-11'}
        assert (await wage(case)).status_code == 200
        trial = await statement(case)
        assert trial['lines']['CH_HOURS']['amount'] == 0
        initial = ok(await case.a.post(url+'/period-preview', json=body))
        assert initial['status'] == 'ready' and initial['default_salary_month'] == '2026-11'
        assert initial['expected_salary_minutes'] > 0
        accepted = ok(await case.a.post(url+'/period-confirm', json={
            **body, 'action':'settle', 'source_digest':initial['source_digest'], 'reason':'按月结清超出工时',
        }))
        assert accepted['salary_minutes'] == initial['expected_salary_minutes']
        stale_lock = await lock(case)
        assert stale_lock.status_code == 409 and stale_lock.json()['code'] == 'PAYROLL_COMPREHENSIVE_HOURS_CHANGED'
        assert (await wage(case)).status_code == 200
        ready = await statement(case)
        assert ready['lines']['CH_HOURS']['amount'] > 0
        assert ready['detail']['comprehensive_hours_basis']['salary_minutes'] == accepted['salary_minutes']
        assert (await lock(case)).status_code == 200 and (await lock(case)).json()['idempotent']
        locked = await statement(case)
        lookup = ok(await case.a.get(url+'/period-confirmation', params=body))
        assert lookup['id'] == accepted['id'] and lookup['salary_included']
        async with case.factory() as db:
            record = await db.get(ComprehensiveHoursSettlement, accepted['id'])
            assert record.salary_detail_id == locked['detail']['id']
    finally:
        async with case.factory() as db:
            await db.execute(delete(ComprehensiveHoursSettlement).where(ComprehensiveHoursSettlement.rule_id == rule_id))
            await db.execute(delete(ComprehensiveHoursRule).where(ComprehensiveHoursRule.id == rule_id))
            await db.commit()
