"""核心考勤读取：真实已算日报/月报、可信来源和额度，按角色核对返回值。"""
import pytest
from sqlalchemy import select

from app.models.attendance import DailyAttendance
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.test_attendance_waiting_access import (
    attendance_writer, snapshot as attendance_state, DAY, PERIOD,
)
from tests.test_leave_management_waiting_access import leave_manager, leave_state, YEAR, DAY as LEAVE_DAY
from tests.test_request_contract import concurrent_requests  # noqa: F401
from tests.test_makeup_transactions import makeup_transaction  # noqa: F401
from tests.test_overtime_transactions import overtime_transactions  # noqa: F401
from tests.test_public_outing_transactions import public_outing_transactions  # noqa: F401
from tests.test_attendance_cancellation_waiting_access import (
    cancellation_writer, approved_source, snapshot as source_state,
)


async def login_reader(s, permissions, scope='company', admin=None):
    changed = await patch_role(admin or s.admin, s.rid, dict(permission_codes=permissions, data_scope_type=scope))
    assert changed.status_code == 200
    client, response = await s.login()
    assert response.status_code == 200 and client.cookies.get('session_id')
    me = await client.get('/api/v1/auth/me')
    assert me.status_code == 200 and not me.json()['is_super']
    return client


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['schedule', 'daily', 'records', 'monthly', 'detail', 'recalc', 'reconciliation'])
async def test_core_attendance_reads_existing_results_and_self_scope(attendance_writer, kind):
    s = attendance_writer
    async with s.factory() as db:
        record_id = await db.scalar(select(DailyAttendance.id).where(
            DailyAttendance.employee_id == s.attendance_target, DailyAttendance.work_date == DAY))
    assert record_id is not None
    params = dict(start_date=str(DAY), end_date=str(DAY))
    path = '/api/v1/attendance/' + kind
    permission = 'attendance:read'
    if kind == 'monthly':
        path, params = '/api/v1/attendance/monthly-report', dict(period=PERIOD)
    elif kind == 'detail':
        path, params = f'/api/v1/attendance/records/{record_id}/detail', {}
    elif kind == 'recalc':
        path = '/api/v1/attendance/recalculation-status'
        params['employee_id'] = s.attendance_target
    elif kind == 'reconciliation':
        path, params = '/api/v1/attendance/reconciliation/' + str(DAY), {}
        permission = 'attendance:import'
    before = await attendance_state(s)
    try:
        company = await login_reader(s, [permission])
        response = await company.get(path, params=params)
        assert response.status_code == 200
        expected = response.json()
        if kind == 'detail':
            assert expected['record']['id'] == record_id and expected['record']['actual_minutes'] == 480
        elif kind == 'reconciliation':
            assert expected['local_rows'] == 2 and expected['status'] == 'waiting_external'
            assert expected['external_rows'] is expected['matched_rows'] is expected['has_difference'] is None
        elif kind == 'recalc':
            assert expected['pending_count'] == 0 and expected['items'] == []
        else:
            assert {row['employee_id'] for row in expected['items']} == {s.attendance_target}
            if kind in ['daily', 'records']:
                assert expected['total'] == 1
        limited = await login_reader(s, [permission], 'self')
        response = await limited.get(path, params=params)
        if kind in ['detail', 'recalc']:
            assert response.status_code == 404
        else:
            assert response.status_code == 200
            if kind == 'reconciliation':
                assert response.json()['local_rows'] == 0 and response.json()['matched_rows'] is None
            else:
                assert response.json()['items'] == []
                if kind in ['daily', 'records']:
                    assert response.json()['total'] == 0
        # 同一个现存目标改为本人后，确实能够读取；不是把所有人一律隐藏。
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.attendance_target))).status_code == 200
        own, response = await s.login()
        assert response.status_code == 200
        response = await own.get(path, params=params)
        assert response.status_code == 200 and response.json() == expected
        denied = await login_reader(s, ['portal:access'])
        assert (await denied.get(path, params=params)).status_code == 403
        assert await attendance_state(s) == before
    finally:
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.people[0]))).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['leaves', 'leave-quotas', 'review'])
async def test_leave_read_ledger_and_existing_review_follow_real_scope(leave_manager, kind):
    s = leave_manager
    params = dict(start_date=str(LEAVE_DAY), end_date=str(LEAVE_DAY))
    path = '/api/v1/attendance/leaves'
    permissions = ['leave:read']
    if kind != 'leaves':
        params = dict(year=YEAR, leave_type=s.lv_types['review']['key'])
        path = '/api/v1/attendance/leave-quotas'
    if kind == 'review':
        quota_id = s.lv_quotas[(s.lv_people[1], s.lv_types['review']['key'])]
        path, params = f'/api/v1/attendance/leave-quotas/{quota_id}/review', {}
        permissions.append('leave:write')
    before = await leave_state(s)
    try:
        reader = await login_reader(s, permissions)
        response = await reader.get(path, params=params)
        assert response.status_code == 200
        expected = response.json()
        if kind == 'review':
            assert expected['quota_id'] == quota_id and expected['employee_id'] == s.lv_people[1]
        elif kind == 'leaves':
            assert expected['total'] == 2
            assert {row['id'] for row in expected['items']} == {s.lv_leave, s.lv_control_leave}
        else:
            assert {row['employee_id'] for row in expected['items']} == set(s.lv_people)
        limited = await login_reader(s, permissions, 'self')
        response = await limited.get(path, params=params)
        if kind == 'review':
            assert response.status_code == 404
        else:
            assert response.status_code == 200
            assert {row['employee_id'] for row in response.json()['items']} == ({s.lv_people[0]} if kind == 'leave-quotas' else set())
        # 回读实际同部门另一员工的资料，再明确绑定为本人形成正对照。
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.lv_people[1]))).status_code == 200
        own, response = await s.login()
        assert response.status_code == 200
        response = await own.get(path, params=params)
        assert response.status_code == 200
        if kind == 'review':
            assert response.json() == expected
        else:
            assert {row['employee_id'] for row in response.json()['items']} == {s.lv_people[1]}
        denied = await login_reader(s, ['portal:access'])
        assert (await denied.get(path, params=params)).status_code == 403
        if kind == 'review':
            readonly = await login_reader(s, ['leave:read'])
            assert (await readonly.get(path)).status_code == 403
        assert await leave_state(s) == before
    finally:
        assert (await patch_user(s.admin, s.uid, dict(employee_id=s.lv_people[0]))).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['overtime', 'outing'])
async def test_trusted_special_source_and_list_read_real_owner_and_foreign(cancellation_writer, kind):
    s = cancellation_writer
    instance_id, record_id, _, _ = await approved_source(s, kind)
    root = '/api/v1/attendance/' + ('overtime-records' if kind == 'overtime' else 'public-outing-records')
    source_path = f'{root}/{record_id}/source'
    list_path = '/api/v1/attendance/special-records'
    before = await source_state(s)
    row = before['attendance_special'][(record_id,)]
    params = dict(special_type=row['special_type'], start_date=str(row['start_date']), end_date=str(row['end_date']))
    admin = s.makeup_admin
    try:
        company = await login_reader(s, ['attendance:read'], admin=admin)
        response = await company.get(source_path)
        assert response.status_code == 200 and response.json()['verified']
        expected = response.json()
        assert expected['instance_id'] == instance_id and not expected['can_cancel']
        response = await company.get(list_path, params=params)
        assert response.status_code == 200 and response.json()['total'] == 1
        assert {item['id'] for item in response.json()['items']} == {record_id}
        own = await login_reader(s, ['attendance:read'], 'self', admin)
        response = await own.get(source_path)
        assert response.status_code == 200 and response.json() == expected
        assert (await patch_user(admin, s.uid, dict(clear_employee=True))).status_code == 200
        foreign, response = await s.login()
        assert response.status_code == 200
        assert (await foreign.get(source_path)).status_code == 404
        response = await foreign.get(list_path, params=params)
        assert response.status_code == 200 and response.json() == {'total': 0, 'items': []}
        denied = await login_reader(s, ['portal:access'], admin=admin)
        assert (await denied.get(source_path)).status_code == 403
        assert (await denied.get(list_path, params=params)).status_code == 403
        assert await source_state(s) == before
    finally:
        assert (await patch_user(admin, s.uid, dict(employee_id=s.eid))).status_code == 200


@pytest.mark.asyncio
async def test_daily_leave_detail_requires_distinct_permission_and_current_employee_scope(attendance_writer):
    from app.models.attendance import LeaveRecord

    s = attendance_writer
    note = '只允许有请假查看权限的合成说明'
    async with s.factory.begin() as db:
        daily = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id == s.attendance_target, DailyAttendance.work_date == DAY))).one()
        path = f'/api/v1/attendance/records/{daily.id}/detail'
        entry = LeaveRecord(employee_id=s.attendance_target, leave_type='personal', start_date=DAY,
                            end_date=DAY, start_minute=540, end_minute=600, reason=note, status='pending')
        db.add(entry)
        await db.flush()
        leave_id = entry.id
    try:
        before = await attendance_state(s)
        reader = await login_reader(s, ['attendance:read'])
        response = await reader.get(path)
        assert response.status_code == 200 and response.json()['leaves'] == []
        assert note not in response.text and response.json()['record']['actual_minutes'] == 480
        assert (await reader.get('/api/v1/attendance/leaves')).status_code == 403
        both = ['attendance:read', 'leave:read']
        limited = await login_reader(s, both, 'self')
        assert (await limited.get(path)).status_code == 404
        specialist = await login_reader(s, both)
        response = await specialist.get(path)
        assert response.status_code == 200
        [visible] = response.json()['leaves']
        assert visible['leave_type'] == 'personal' and visible['leave_type_label'] == '事假'
        assert (visible['id'], visible['reason'], visible['status']) == (leave_id, note, 'pending')
        again = await login_reader(s, ['attendance:read'])
        assert (await again.get(path)).json()['leaves'] == []
        admin, logged_in = await s.login(is_admin=True)
        assert logged_in.status_code == 200
        assert (await admin.get(path)).json()['leaves'] == [visible]
        assert await attendance_state(s) == before
    finally:
        async with s.factory.begin() as db:
            await db.delete(await db.get(LeaveRecord, leave_id))


@pytest.mark.asyncio
async def test_legacy_compensatory_record_follows_leave_permissions(attendance_writer):
    from app.models.attendance import AttendanceSpecial

    s = attendance_writer
    note = '只给有请假查看权的人员核对旧调休'
    params = dict(start_date=str(DAY), end_date=str(DAY), employee_id=s.attendance_target,
                  special_type='compensatory')
    listing = '/api/v1/attendance/special-records'
    async with s.factory.begin() as db:
        daily = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id == s.attendance_target, DailyAttendance.work_date == DAY))).one()
        path = f'/api/v1/attendance/records/{daily.id}/detail'
        old = AttendanceSpecial(employee_id=s.attendance_target, special_type='compensatory',
            start_date=DAY, end_date=DAY, start_minute=600, end_minute=660, hours=1, reason=note,
            status='approved')
        db.add(old)
        await db.flush()
        record_id = old.id

    async def source():
        async with s.factory() as db:
            return (await db.execute(select(AttendanceSpecial.__table__).where(
                AttendanceSpecial.id == record_id))).one()

    async def check_restricted():
        reader = await login_reader(s, ['attendance:read'])
        assert (await reader.get(listing, params=params)).status_code == 403
        response = await reader.get(path)
        assert response.status_code == 200 and note not in response.text
        assert not response.json()['specials_by_type']['compensatory']
        assert not any(row['id'] == record_id for row in response.json()['specials'])
        assert (await reader.get(listing, params={**params, 'special_type': 'outing'})).status_code == 200

    async def visible(client):
        response = await client.get(listing, params=params)
        assert response.status_code == 200
        [item] = [v for v in response.json()['items'] if v['id'] == record_id]
        assert item['reason'] == note and item['hours'] == 1
        response = await client.get(path)
        assert response.status_code == 200
        for entries in (response.json()['specials_by_type']['compensatory'], response.json()['specials']):
            assert any(row['id'] == record_id and row['reason'] == note for row in entries)
        return item

    try:
        before = await source()
        await check_restricted()
        both = ['attendance:read', 'leave:read']
        scoped = await login_reader(s, both, 'self')
        assert (await scoped.get(path)).status_code == 404
        result = await scoped.get(listing, params=params)
        assert result.status_code == 200 and result.json()['total'] == 0
        expected = await visible(await login_reader(s, both))
        await check_restricted()
        observer, logged = await s.login(is_admin=True)
        assert logged.status_code == 200 and await visible(observer) == expected
        assert await source() == before
    finally:
        async with s.factory.begin() as db:
            await db.delete(await db.get(AttendanceSpecial, record_id))
