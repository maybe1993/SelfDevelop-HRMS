"""人事办理与员工假别使用独立演示数据和正常登录账号。"""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.attendance import LeaveQuota, LeaveType
from app.models.comp_credit import OvertimeLeaveCredit
from app.services.comp_credit import sync_daily_credits
from tests.rbac_client import patch_user
from tests.test_attendance_core_read_roles import accounts, leave_manager, login_reader
from tests.test_personnel_approval_effects import (act, configure_role, detail, effects, personnel_case,
    payroll_transactions, state, submit, training_flow_case, training_writer)


@pytest.mark.asyncio
async def test_hr_and_employee_read_actual_time_off_credit(leave_manager):
    s = leave_manager
    employee = s.lv_people[1]
    day = date(2026, 12, 2)
    quota_id = None
    new_type = None
    try:
        async with s.factory.begin() as db:
            kind = await db.scalar(select(LeaveType).where(LeaveType.special_kind == 'compensatory',
                                                          LeaveType.status == 'active'))
            if kind is None:
                kind = LeaveType(key='c'+uuid4().hex[:16], name='演示调休', special_kind='compensatory',
                                 balance_unit='hour', balance_step=Decimal('.5'), min_unit='hour',
                                 allow_half_day=True, ot_type_scope='all')
                db.add(kind)
                await db.flush()
                new_type = kind.id
            key = kind.key
            before = await db.scalar(select(LeaveQuota).where(LeaveQuota.employee_id == employee,
                                                          LeaveQuota.leave_type == key, LeaveQuota.year == day.year))
            assert before is None
            basis = dict(pay_mode='compensatory', effective_minutes=60, comp_leave_type_id=kind.id,
                         compensatory_ratio='1', version_id=1, event_id=1, digest='a'*64, name='休息日')
            await sync_daily_credits(db, [(employee, day, basis)], s.aid)
            quota_id = await db.scalar(select(LeaveQuota.id).where(LeaveQuota.employee_id == employee,
                                                               LeaveQuota.leave_type == key, LeaveQuota.year == day.year))
            assert quota_id is not None

        assigned = await patch_user(s.admin, s.uid, {'employee_id': employee})
        assert assigned.status_code == 200
        member = await login_reader(s, ['portal:access', 'leave:read', 'leave:write'], 'self')
        options = await member.get('/api/v1/attendance/leaves/options', params={'employee_id': employee})
        assert options.status_code == 200 and key in {r['key'] for r in options.json()['items']}
        credit = await member.get(f'/api/v1/attendance/leave-quotas/{quota_id}/overtime-credits',
                                  params={'on_date': str(day)})
        assert credit.status_code == 200 and Decimal(credit.json()['items'][0]['credited_minutes']) == 60
        for name in ['comp-leave-types', 'leave-types']:
            row = await member.get('/api/v1/my/'+name, params={'on_date': str(day)})
            assert row.status_code == 200
            matched = next(r for r in row.json()['items'] if r['key'] == key)
            assert Decimal(str(matched['remaining_amount'])) == 1
    finally:
        async with s.factory.begin() as db:
            if quota_id:
                await db.execute(delete(OvertimeLeaveCredit).where(OvertimeLeaveCredit.quota_id == quota_id))
                await db.execute(delete(LeaveQuota).where(LeaveQuota.id == quota_id))
            if new_type:
                await db.execute(delete(LeaveType).where(LeaveType.id == new_type))


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['apply', 'cancel'])
async def test_hr_handles_approved_transfer(personnel_case, monkeypatch, operation):
    s = personnel_case
    due = effects.shanghai_today() + timedelta(days=2)
    request_id = await submit(s, 'transfer', day=due)
    assert (await act(s, request_id)).status_code == 200
    arrangement = (await detail(s, request_id))['personnel_effect']
    before = (await state(s))['employee'][s.people[0]]['department_id']
    configured = await configure_role(s.admin, s.rid, {
        'permission_codes': ['employee:read', 'employee:write'], 'data_scope_type': 'company',
        'field_visibility': {'employee:view_dates': {'personnel': 'visible'}}})
    assert configured.status_code == 200
    hr, login = await s.login()
    assert login.status_code == 200 and (await hr.get('/api/v1/auth/me')).json()['is_super'] is False
    if operation == 'apply':
        monkeypatch.setattr(effects, 'shanghai_today', lambda: due)
    response = await hr.post(f"/api/v1/hr/personnel-effects/{arrangement['id']}/{operation}",
                             json={'reason':'演示员工调动安排调整'} if operation == 'cancel' else {})
    assert response.status_code == 200, response.text
    assert response.json()['status'] == ('applied' if operation == 'apply' else 'cancelled')
    expected = s.departments[1] if operation == 'apply' else before
    assert (await state(s))['employee'][s.people[0]]['department_id'] == expected
