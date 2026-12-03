from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app.models.attendance import AttendanceSpecial, LeaveRecord, PunchRecord
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_personnel_field_visibility import personnel_state  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_calendar_shows_own_effective_records_with_month_boundaries(personnel_state):
    s = personnel_state
    day = date(2028, 2, 29)
    next_day = date(2028, 3, 1)
    period = dict(period='2028-02', employee_id=s.other_eid)
    path = '/api/v1/my/attendance/calendar'
    base = dict(start_date=day, end_date=next_day, start_minute=1320, end_minute=120)
    people = [s.eid, s.other_eid]
    try:
        async with s.factory.begin() as db:
            for eid in people:
                for status in ['approved', 'cancelled']:
                    db.add(LeaveRecord(employee_id=eid, leave_type='personal', status=status, **base))
                    db.add(AttendanceSpecial(employee_id=eid, special_type='overtime', status=status, **base))
                for side, minute, revoked in [('punch_in', 1260, None), ('punch_out', 1560, None),
                                              ('punch_out', 1580, {'cancelled': True})]:
                    db.add(PunchRecord(employee_id=eid, work_date=day, punch_type=side, punch_minute=minute,
                                       source_system='manual', external_id=uuid4().hex, content_hash='b'*64,
                                       makeup_revocation=revoked))
        reader = await role_login(s, ['portal:access'], {})
        res = await reader.get(path, params=period)
        assert res.status_code == 200
        data = res.json()
        interval = dict(start_date=str(day), end_date=str(next_day), start_minute=1320, end_minute=120)
        assert data == {'period':'2028-02', 'punches':[
            dict(work_date=str(day), punch_type='punch_in', punch_minute=1260),
            dict(work_date=str(day), punch_type='punch_out', punch_minute=1560)],
            'leave':[interval], 'overtime':[interval]}
        march = (await reader.get(path, params={'period':'2028-03'})).json()
        assert march['punches'] == [] and march['overtime'] == march['leave'] == [interval]
        for invalid in ['2028-00', '2028-13', '0000-01']:
            assert (await reader.get(path, params={'period':invalid})).status_code == 422
        manager = await role_login(s, ['attendance:read'], {})
        assert (await manager.get(path, params=period)).status_code == 403
    finally:
        async with s.factory.begin() as db:
            for model in (LeaveRecord, AttendanceSpecial, PunchRecord):
                await db.execute(delete(model).where(model.employee_id.in_(people)))
