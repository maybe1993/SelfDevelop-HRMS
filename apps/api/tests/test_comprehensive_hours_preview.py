"""综合工时只读预览，使用独立数据库、真实 Cookie 及正常业务入口。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import AttendanceShift, ComprehensiveHoursRule, DailyAttendance, ShiftSchedule
from app.services.comprehensive_hours import period_window
from app.services.employment_cutoffs import shanghai_today
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import rates_case, recalculate_attendance, lock, wage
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
    finally:
        async with case.factory() as db:
            for model in (DailyAttendance, ShiftSchedule):
                await db.execute(delete(model).where(model.employee_id == eid, model.shift_id.in_(shift_ids)))
            await db.execute(delete(AttendanceShift).where(AttendanceShift.id.in_(shift_ids)))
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
        'effective_month': '2026-11', 'cycle_months': 1, 'standard_hours': 100,
    }), 201)['id']
    try:
        url = f'{BASE}/{rule_id}/period-preview'
        payload = {'employee_id': case.eid, 'month': '2026-11'}
        trial = ok(await case.a.post(url, json=payload))
        assert trial['status'] == 'ready', trial
        assert trial['paid_overtime_minutes'] == 0 and trial['comp_overtime_minutes'] == 60
        assert trial['remaining_excess_minutes'] == trial['difference_minutes'] - 60
        assert (await lock(case)).status_code == 200
        locked = ok(await case.a.post(url, json=payload))
        assert locked['status'] == 'ready', locked
        assert locked['paid_overtime_minutes'] == 60 and locked['comp_overtime_minutes'] == 60
        assert locked['remaining_excess_minutes'] == locked['difference_minutes'] - 120
        assert locked['source_digest'] != trial['source_digest']
    finally:
        async with case.factory() as db:
            await db.execute(delete(ComprehensiveHoursRule).where(ComprehensiveHoursRule.id == rule_id))
            await db.commit()
