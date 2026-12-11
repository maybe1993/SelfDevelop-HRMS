"""公出抵扣后的考勤状态与补卡提示使用同一结果。"""
from datetime import date, datetime
from hashlib import sha256

import pytest

from app.api import employee as employee_api
from app.api.deps import get_current_principal
from app.main import app
from app.models.attendance import MakeupRule, PunchRecord
from app.models.system import Role, UserRole
from tests.portal_cookie_fixtures import login_existing_portal_user
from tests.test_approval_completion import completion  # noqa: F401
from tests.test_hs01_scope import sample  # noqa: F401
from tests.test_public_attendance_execution import enabled, good, public_calc  # noqa: F401
from tests.test_public_outing_preview import preview_sample, public  # noqa: F401
from tests.test_request_contract import requests_sample  # noqa: F401


@pytest.mark.asyncio
async def test_public_coverage_removes_lateness_from_the_employee_makeup_hint(public_calc, monkeypatch):
    s = public_calc
    first, second = date(2026, 11, 2), date(2026, 11, 3)
    await s.approved(start_time='09:00', end_time='09:03')
    await enabled(s)

    class FixedDay(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 3, 12, tzinfo=tz)

    monkeypatch.setattr(employee_api, 'datetime', FixedDay)
    s.db.add(MakeupRule(name='合成补卡提示规则', scope_type='employee', scope_values=f'[{s.eid}]',
                        hint_mode='recent_days', hint_recent_days=2))
    for day, side, minute in ((first, 'punch_in', 548), (first, 'punch_out', 1080),
                              (second, 'punch_out', 1080)):
        external_id = f'{s.prefix}-{day}-{side}'
        s.db.add(PunchRecord(employee_id=s.eid, work_date=day, punch_type=side, punch_minute=minute,
                             external_id=external_id, source_system='csv',
                             content_hash=sha256(external_id.encode()).hexdigest()))

    role = Role(code=f'{s.prefix}-hint-admin', name='隔离考勤管理员', is_super=True)
    s.db.add(role)
    await s.db.flush()
    s.db.add(UserRole(user_id=s.actor, role_id=role.id))
    app.dependency_overrides.pop(get_current_principal)
    await login_existing_portal_user(s, s.user, actor_id=s.actor, employee_id=s.eid)
    assert good(await s.client.get('/api/v1/auth/me'))['is_super']

    rules = '/api/v1/attendance/settings/punch-tolerances'
    rule = good(await s.client.post(rules, json={
        'name': '五分钟宽限', 'employee_ids': [s.eid], 'start_date': str(first), 'end_date': str(second),
        'late_tolerance': 5, 'early_tolerance': 5,
    }), 201)
    good(await s.client.post(f'{rules}/{rule["id"]}/activate', json={'reason': '核对公出后的异常'}))
    assert good(await s.precalc())['computed_days'] == 2

    attendance = good(await s.client.get('/api/v1/my/attendance/summary', params={'period': '2026-11'}))
    worked, missing = attendance['days']
    assert worked['work_date'] == str(first) and worked['late_minutes'] == 8
    assert worked['actual_late_minutes'] == 5 and worked['late_abnormal'] is False
    assert worked['attendance_result']['is_missing_punch'] is False
    assert missing['work_date'] == str(second) and missing['attendance_result']['is_missing_punch'] is True

    hints = good(await s.client.get('/api/v1/my/makeup-hints'))
    assert hints['visible'] is True and hints['pending'] is False
    assert hints['days'] == [{'work_date': str(second), 'missing_punch': True,
                              'late_minutes': 0, 'early_leave_minutes': 0}]
