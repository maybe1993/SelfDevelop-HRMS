"""仅在隔离演示库使用。由普通考勤角色读取和尝试撤销，重新登录核对原申请、审批及考勤。"""
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import (
    FlowActionLog, FlowCC, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
    PublicOutingApprovalEffect,
)
from app.models.attendance import AttendanceChange, AttendanceSpecial, DailyAttendance
from tests.rbac_client import patch_user
from tests.test_hs02_sessions import accounts
from tests.test_request_contract import concurrent_requests, DETAILS
from tests.test_makeup_transactions import DAY, makeup_transaction
from tests.test_overtime_transactions import overtime_transactions
from tests.test_attendance_cancellation_waiting_access import (
    cancellation_writer, approved_source, snapshot,
)
from tests.test_attendance_core_read_roles import login_reader


@pytest_asyncio.fixture
async def public_outing_transactions(concurrent_requests, kind):
    # 沿用真实申请及审批的准备方式，分别建外出和出差流程。
    s = concurrent_requests
    category = 'business_trip' if kind == 'business_trip' else 'outing'
    async with s.factory.begin() as db:
        template = FlowTemplate(business_type=category, name='合成考勤撤销-' + uuid4().hex[:12], status='published')
        db.add(template)
        await db.flush()
        version = FlowTemplateVersion(template_id=template.id, version=1, variables=[], definition={
            'nodes': [{'id': 'review', 'type': 'approval',
                       'approver_rule': {'type': 'specified_user', 'user_ids': [s.aid]}},
                      {'id': 'end', 'type': 'end'}],
            'config': {'auto_pass_same_person': False},
        })
        db.add(version)
        await db.flush()
        template.current_version_id = version.id
        tid, vid = template.id, version.id

    async def submit():
        employee, response = await s.login()
        assert response.status_code == 200
        result = await employee.post('/api/v1/my/requests', json={
            'request_type': category, 'title': '合成核对', 'request_id': str(uuid4()), 'detail': DETAILS[category],
        })
        assert result.status_code == 201
        iid = result.json()['instance_id']
        async with s.factory() as db:
            node = (await db.scalars(select(FlowNodeInstance).where(FlowNodeInstance.instance_id == iid))).one()
            return s.makeup_admin, s.other_admin, iid, node.id
    s.create_public_outing = submit
    try:
        yield s
    finally:
        async with s.factory.begin() as db:
            ids = select(FlowInstance.id).where(FlowInstance.template_version_id == vid)
            records = select(AttendanceSpecial.id).where(AttendanceSpecial.approval_instance_id.in_(ids))
            await db.execute(delete(AttendanceChange).where(AttendanceChange.special_record_id.in_(records)))
            await db.execute(delete(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.instance_id.in_(ids)))
            await db.execute(delete(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id.in_(ids)))
            for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(ids)))
            await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id == vid))
            template = await db.get(FlowTemplate, tid)
            template.current_version_id = None
            await db.flush()
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == vid))
            await db.delete(template)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['makeup', 'overtime', 'outing', 'business_trip'])
async def test_reader_cannot_cancel_and_restricted_writer_cannot_see_or_change(cancellation_writer, kind):
    s = cancellation_writer
    admin = s.makeup_admin
    op = 'outing' if kind == 'business_trip' else kind
    iid, rid, _, _ = await approved_source(s, op)
    root = '/api/v1/attendance/'
    if kind == 'makeup':
        result = await admin.post(root+'calculate', json={
            'employee_ids': [s.eid], 'start_date': str(DAY), 'end_date': str(DAY)})
        assert result.status_code == 200
        async with s.factory() as db:
            daily = (await db.scalars(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.eid, DailyAttendance.work_date == DAY))).one()
            assert daily.actual_minutes == 450
            path = root+f'records/{daily.id}/detail'
        cancel = root+f'punch-records/{rid}/revoke-makeup'
    else:
        table = 'overtime-records' if kind == 'overtime' else 'public-outing-records'
        path = root+f'{table}/{rid}/source'
        cancel = root+f'{table}/{rid}/cancel'
    initial = await snapshot(s)

    async def read(client, allowed):
        response = await client.get(path)
        assert response.status_code == 200
        body = response.json()
        if kind == 'makeup':
            assert len(body['punches']) == 2
            assert all(p['source_system'] == 'makeup_approval' and p['can_revoke'] is allowed for p in body['punches'])
        else:
            assert body['verified'] and body['instance_id'] == iid and body['status'] == 'approved'
            assert body['can_cancel'] is allowed
            if op == 'outing':
                assert body['kind'] == kind
        return body

    original = await read(s.cancellation_worker, True)

    async def check_unchanged():
        fresh, result = await s.login(is_admin=True)
        assert result.status_code == 200
        assert fresh.cookies['session_id'] != admin.cookies['session_id']
        assert await read(fresh, True) == original
        assert await snapshot(s) == initial

    reason = {'reason': '演示核对'}
    reader = await login_reader(s, ['attendance:read'], 'company', admin)
    await read(reader, False)
    assert (await reader.post(cancel, json=reason)).status_code == 403
    await check_unchanged()
    try:
        assert (await patch_user(admin, s.uid, dict(clear_employee=True))).status_code == 200
        outsider = await login_reader(s, ['attendance:read', 'attendance:write'], 'self', admin)
        assert (await outsider.get(path)).status_code == 404
        assert (await outsider.post(cancel, json=reason)).status_code == 404
        await check_unchanged()
    finally:
        assert (await patch_user(admin, s.uid, dict(employee_id=s.eid))).status_code == 200
    print(json.dumps(dict(proof='ATTENDANCE_READER_RECHECK', kind=kind, readonly=403, outside=404,
                          fresh_logins=2, approvals_and_records_unchanged=True)))
