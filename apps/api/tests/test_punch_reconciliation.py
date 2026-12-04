"""Check daily import differences with normal logins and independent reads of business records."""
import pytest
from sqlalchemy import select

from app.models.attendance import PunchRecord
from app.models.system import Employee
from tests.rbac_client import patch_user
from tests.test_attendance_core_read_roles import login_reader
from tests.test_attendance_waiting_access import DAY, attendance_writer, snapshot
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer

URL = f'/api/v1/attendance/reconciliation/{DAY}'


def punch(s, side, clock, employee_no=None, identity=None):
    return dict(external_id=identity or f'{s.attendance_prefix}-{s.attendance_target}-{side}',
                employee_no=employee_no or s.attendance_prefix, work_date=str(DAY),
                punch_minute=clock, punch_type=side)


async def compare(s, client, rows):
    return await client.post(URL, json=dict(source_system=s.attendance_prefix, records=rows))


@pytest.mark.asyncio
async def test_import_reconciliation_reports_three_differences_and_preserves_corrected_punch(attendance_writer):
    s = attendance_writer
    async with s.factory.begin() as db:
        records = (await db.scalars(select(PunchRecord).where(
            PunchRecord.employee_id == s.attendance_target, PunchRecord.source_system == s.attendance_prefix,
        ))).all()
        original = next(row for row in records if row.punch_type == 'punch_in')
        corrected = PunchRecord(employee_id=original.employee_id, work_date=DAY, punch_type='punch_in',
                                punch_minute=555, source_system='makeup_approval', manually_corrected=True,
                                external_id=s.attendance_prefix + '-correction', content_hash='a' * 64)
        db.add(corrected)
        await db.flush()
        original.replacement_punch_id = corrected.id
    before = await snapshot(s)
    operator = await login_reader(s, ['attendance:import'])
    external_extra = punch(s, 'punch_out', '18:05', identity=s.attendance_prefix + '-missed')
    original_source = punch(s, 'punch_in', '09:00')
    response = await compare(s, operator, [original_source, external_extra, original_source])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['has_difference'] is True
    assert {key: result[key] for key in ('missing_in_local', 'missing_in_external', 'changed_rows',
                                        'matched_rows', 'duplicate_external_rows')} == {
        'missing_in_local': 1, 'missing_in_external': 1, 'changed_rows': 1,
        'matched_rows': 0, 'duplicate_external_rows': 1,
    }
    details = {item['kind']: item for item in result['details']}
    assert details['missing_in_local']['local'] is None
    assert details['missing_in_external']['external'] is None
    assert details['changed']['manually_corrected'] is True
    assert details['changed']['external']['punch_minute'] == 540
    assert details['changed']['local']['punch_minute'] == 555
    identical = await compare(s, operator, [punch(s, 'punch_in', '09:15'), punch(s, 'punch_out', '18:00')])
    assert identical.status_code == 200 and identical.json()['matched_rows'] == 2
    assert identical.json()['has_difference'] is False and identical.json()['details'] == []
    assert await snapshot(s) == before


@pytest.mark.asyncio
async def test_reconciliation_rejects_out_of_scope_or_conflicting_external_rows(attendance_writer):
    s = attendance_writer
    operator = await login_reader(s, ['attendance:import'])
    async with s.factory() as db:
        other = await db.get(Employee, s.attendance_sentinel)
    external = punch(s, 'punch_in', '09:00')
    other_day = await compare(s, operator, [dict(external, work_date='2026-12-30')])
    assert other_day.status_code == 422 and other_day.json()['code'] == 'RECONCILIATION_INVALID_ROW'
    duplicates = await compare(s, operator, [external, dict(external, punch_minute='09:01')])
    assert duplicates.status_code == 422 and duplicates.json()['code'] == 'RECONCILIATION_INVALID_ROW'

    other_row = punch(s, 'punch_in', '10:00', employee_no=other.employee_no, identity=s.attendance_prefix + '-foreign')
    import_result = await operator.post('/api/v1/attendance/import/punches', json=dict(
        source_system=s.attendance_prefix, client_batch_no=s.attendance_prefix + '-foreign', records=[other_row],
    ))
    assert import_result.status_code == 200 and import_result.json()['success_rows'] == 1
    before = await snapshot(s)
    assert (await patch_user(s.admin, s.uid, dict(employee_id=s.attendance_target))).status_code == 200
    try:
        limited = await login_reader(s, ['attendance:import'], 'self')
        empty = await compare(s, limited, [])
        assert empty.status_code == 200 and empty.json()['missing_in_external'] == 2
        assert all(item['external_id'] != other_row['external_id'] for item in empty.json()['details'])
        external = await compare(s, limited, [other_row])
        assert external.status_code == 404 and other.employee_no not in external.text
        denied = await login_reader(s, ['attendance:read'])
        assert (await compare(s, denied, [])).status_code == 403
        assert await snapshot(s) == before
    finally:
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.people[0]))).status_code == 200
