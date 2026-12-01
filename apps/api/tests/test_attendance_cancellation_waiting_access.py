"""撤销补卡、取消加班/公出：可信实际审批及较晚数据库等待后的角色收回。"""
import asyncio
import json
import secrets
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.approval import (
    FlowActionLog, FlowCC, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
    OvertimeApprovalEffect, PublicOutingApprovalEffect,
)
from app.models.attendance import (
    AttendanceChange, AttendanceImportBatch, AttendanceMonthSummary, AttendanceShift,
    AttendanceSpecial, DailyAttendance, LeaveQuota, LeaveRecord, LeaveUsage, MakeupRule,
    PunchRecord, ShiftSchedule,
)
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.day_policy import AttendanceDayEvent, AttendanceDayPlan, AttendanceDayVersion
from app.models.system import DataScopeRule, Employee, Role, RolePermission, User, UserRole
from app.core.session import invalidate_sessions_for_users
from tests.rbac_client import patch_role, post_account
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_request_contract import concurrent_requests  # noqa: F401
from tests.test_makeup_transactions import makeup_transaction, both_punches, approve
from tests.test_overtime_transactions import overtime_transactions
from tests.test_public_outing_transactions import public_outing_transactions
from tests.test_training_write_access import wait_for_holder


MODELS = (
    Employee, FlowTemplate, FlowTemplateVersion, FlowInstance, FlowNodeInstance, FlowActionLog, FlowCC,
    OvertimeApprovalEffect, PublicOutingApprovalEffect, PunchRecord, AttendanceSpecial, AttendanceChange,
    AttendanceImportBatch, AttendanceShift, ShiftSchedule, DailyAttendance, AttendanceMonthSummary,
    LeaveRecord, LeaveQuota, LeaveUsage, MakeupRule, AttendanceLock, AttendanceLockEvent,
    AttendanceDayPlan, AttendanceDayVersion, AttendanceDayEvent,
)
REASON = '经办核对后取消本次合成来源'


@pytest_asyncio.fixture
async def cancellation_writer(makeup_transaction, overtime_transactions, public_outing_transactions):
    # 三个已验夹具复用同一个真实 accounts/concurrent_requests，来源配置各自独立。
    s = makeup_transaction
    assert s is overtime_transactions is public_outing_transactions
    s.cancellation_user_id = s.cancellation_role_id = None
    code = 'cancel_' + uuid4().hex[:16]
    try:
        role = await s.makeup_admin.post('/api/v1/rbac/roles', json=dict(
            code=code, name='取消来源专用合成角色', data_scope_type='company',
            permission_codes=['attendance:read', 'attendance:write']))
        assert role.status_code == 201, role.text
        s.cancellation_role_id = role.json()['id']
        password, changed_password = secrets.token_hex(12), secrets.token_hex(12)
        created = await post_account(s.makeup_admin, '/api/v1/rbac/users', dict(
            username=code, password=password, role_ids=[s.cancellation_role_id]))
        assert created.status_code == 201, created.text
        s.cancellation_user_id = created.json()['id']
        assert s.cancellation_user_id not in (s.uid, s.aid)
        client = s.client()

        async def login(value):
            result = await client.post('/api/v1/auth/login', json=dict(username=code, password=value))
            assert result.status_code == 200, result.text
            client.headers['X-CSRF-Token'] = client.cookies.get('csrf_token')

        await login(password)
        result = await client.post('/api/v1/auth/change-password', json=dict(
            old_password=password, new_password=changed_password))
        assert result.status_code == 200, result.text
        await login(changed_password)
        me = await client.get('/api/v1/auth/me')
        assert me.status_code == 200
        assert not me.json()['is_super'] and me.json()['employee_id'] is None
        assert set(me.json()['permissions']) == {'attendance:read', 'attendance:write'}
        assert me.json()['data_scope_unrestricted']
        s.cancellation_worker = client
        yield s
    finally:
        async with s.factory() as db:
            if s.cancellation_user_id is not None:
                await db.execute(delete(UserRole).where(UserRole.user_id == s.cancellation_user_id))
                await db.execute(delete(User).where(User.id == s.cancellation_user_id))
            if s.cancellation_role_id is not None:
                await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id == s.cancellation_role_id))
                await db.execute(delete(RolePermission).where(RolePermission.role_id == s.cancellation_role_id))
                await db.execute(delete(Role).where(Role.id == s.cancellation_role_id))
            await db.commit()
        if s.cancellation_user_id is not None:
            await invalidate_sessions_for_users(s.redis, [s.cancellation_user_id])


async def approved_source(s, operation):
    if operation == 'makeup':
        instance_id, node_id = await s.submit_makeup(both_punches())
        approver = s.makeup_admin
    elif operation == 'overtime':
        approver, _, instance_id, node_id = await s.create_overtime()
    else:
        assert operation == 'outing'
        approver, _, instance_id, node_id = await s.create_public_outing()
    result = await approve(approver, node_id)
    assert result.status_code == 200 and result.json()['status'] == 'approved', result.text
    async with s.factory() as db:
        instance = await db.get(FlowInstance, instance_id)
        assert instance.status == 'approved' and instance.applicant_id == s.uid
        assert instance.applicant_id != s.aid
        assert instance.form_snapshot['_request']['owner_employee_id'] == s.eid
        if operation == 'makeup':
            cards = (await db.scalars(select(PunchRecord).where(
                PunchRecord.employee_id == s.eid, PunchRecord.source_system == 'makeup_approval'
            ).order_by(PunchRecord.id))).all()
            assert len(cards) == 2 and {card.punch_type for card in cards} == {'punch_in', 'punch_out'}
            assert all(card.makeup_revocation is None for card in cards)
            first = next(card for card in cards if card.punch_type == 'punch_in')
            last = next(card for card in cards if card.punch_type == 'punch_out')
            return instance_id, first.id, PunchRecord, last.id
        model = OvertimeApprovalEffect if operation == 'overtime' else PublicOutingApprovalEffect
        effect = await db.get(model, instance_id)
        assert effect is not None and effect.cancelled_at is None
        row = await db.get(AttendanceSpecial, effect.special_record_id)
        assert row.employee_id == s.eid and row.status == 'approved'
        return instance_id, row.id, model, instance_id


async def snapshot(s):
    """隔离库本批全部相关表的每一列；不把预期角色更改混作业务差异。"""
    async with s.factory() as db:
        state = {}
        for model in MODELS:
            keys = list(model.__table__.primary_key.columns)
            rows = (await db.scalars(select(model).order_by(*keys))).all()
            state[model.__tablename__] = {
                tuple(getattr(row, key.name) for key in keys): {
                    column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns}
                for row in rows}
        return state


def assert_normal(s, operation, record_id, instance_id, before, after):
    expected = deepcopy(before)
    if operation == 'makeup':
        cards = [card for card in before['punch_record'].values()
                 if card['employee_id'] == s.eid and card['source_system'] == 'makeup_approval']
        assert len(cards) == 2
        revocations = []
        for original in cards:
            current = after['punch_record'][(original['id'],)]
            value = current['makeup_revocation']
            assert set(value) == {'actor_id', 'reason', 'at'}
            assert value['actor_id'] == s.cancellation_user_id and value['reason'] == REASON
            assert datetime.fromisoformat(value['at']).tzinfo is not None
            assert current['updated_at'] >= original['updated_at']
            expected['punch_record'][(original['id'],)].update(
                makeup_revocation=value, updated_at=current['updated_at'])
            revocations.append(value)
        assert revocations[0] == revocations[1]
    else:
        current = after['attendance_special'][(record_id,)]
        expected['attendance_special'][(record_id,)].update(status='cancelled', updated_at=current['updated_at'])
        assert current['updated_at'] >= before['attendance_special'][(record_id,)]['updated_at']
        table = 'overtime_approval_effect' if operation == 'overtime' else 'public_outing_approval_effect'
        current = after[table][(instance_id,)]
        assert isinstance(current['cancelled_at'], datetime)
        assert current['updated_at'] >= before[table][(instance_id,)]['updated_at']
        expected[table][(instance_id,)].update(cancelled_by=s.cancellation_user_id, cancel_reason=REASON,
            cancelled_at=current['cancelled_at'], updated_at=current['updated_at'])
        if operation == 'overtime':
            new_ids = set(after['attendance_change']) - set(before['attendance_change'])
            assert len(new_ids) == 1
            key = next(iter(new_ids))
            change = after['attendance_change'][key]
            original = before['attendance_special'][(record_id,)]
            assert change == dict(id=key[0], employee_id=s.eid, start_date=original['start_date'],
                end_date=original['end_date'], leave_record_id=None, special_record_id=record_id,
                reason='加班申请生效或取消，请核对考勤并重新计算',
                created_at=change['created_at'], updated_at=change['updated_at'])
            assert isinstance(change['created_at'], datetime) and isinstance(change['updated_at'], datetime)
            expected['attendance_change'][key] = change
    # 申请、批准、日志、来源原内容和其他所有相关表都须逐字段保持。
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ('makeup', 'overtime', 'outing'))
@pytest.mark.parametrize('change', ('none', 'permission', 'scope'))
async def test_attendance_cancellation_rechecks_real_role_after_late_wait(cancellation_writer, operation, change):
    s = cancellation_writer
    instance_id, record_id, blocker_model, blocker_id = await approved_source(s, operation)
    before = await snapshot(s)
    route = {'makeup': f'punch-records/{record_id}/revoke-makeup',
             'overtime': f'overtime-records/{record_id}/cancel',
             'outing': f'public-outing-records/{record_id}/cancel'}[operation]
    holder = s.factory()
    await holder.begin()
    key = next(iter(blocker_model.__table__.primary_key.columns))
    await holder.execute(select(key).where(key == blocker_id).with_for_update())
    pid = await holder.scalar(text('SELECT pg_backend_pid()'))
    # 补卡是末尾双卡 UPDATE 等待；加班、公出是目标行后更晚的来源凭据锁。
    pending = asyncio.create_task(s.cancellation_worker.post(
        '/api/v1/attendance/' + route, json=dict(reason=REASON)))
    try:
        await wait_for_holder(s, pid, pending)
        if change == 'permission':
            result = await patch_role(s.makeup_admin, s.cancellation_role_id,
                                      dict(permission_codes=['attendance:read']))
            assert result.status_code == 200
        elif change == 'scope':
            result = await patch_role(s.makeup_admin, s.cancellation_role_id, dict(data_scope_type='self'))
            assert result.status_code == 200
    finally:
        await holder.rollback()
        await holder.close()
        response = await asyncio.wait_for(pending, 30)
    after = await snapshot(s)
    print(json.dumps(dict(proof='ATTENDANCE_CANCELLATION_WAIT_ACCESS', operation=operation,
        change=change, waiting='second_card_update' if operation == 'makeup' else 'source_effect_lock',
        status=response.status_code, original_records_unchanged=after == before)))
    if change == 'none':
        assert response.status_code == 200 and response.json()['idempotent'] is False, response.text
        assert_normal(s, operation, record_id, instance_id, before, after)
    else:
        assert response.status_code in (401, 404), response.text
        assert after == before
