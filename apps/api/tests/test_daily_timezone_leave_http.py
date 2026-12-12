"""正常提交并由另人批准请假，再核对跨夜日报；不模拟审批身份或凭据。"""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import (ApprovalBusinessEffect, FlowActionLog, FlowCC, FlowInstance,
    FlowNodeInstance, FlowTemplate, FlowTemplateVersion)
from app.models.attendance import (AttendanceChange, AttendanceSpecial, LeaveRecord, LeaveType,
    LeaveUsage, ShiftSchedule, AttendanceShift)
from app.models.system import User
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_daily_timezone_http import timezone_daily, state  # noqa: F401


@pytest_asyncio.fixture
async def timezone_leave(timezone_daily, accounts):
    s, login = timezone_daily, accounts
    admin, response = await login.login(is_admin=True)
    assert response.status_code == 200
    tag = 'DL_' + uuid4().hex[:12]
    template_id = version_id = kind_id = rest_id = None
    try:
        async def approve(day, start_date, start_time, end_date, end_time, days):
            nonlocal template_id, version_id, kind_id, rest_id
            if template_id is None:
                async with s.factory.begin() as db:
                    user = await db.get(User, login.uid)
                    user.employee_id = s.ids[0]
                    kind = LeaveType(key=tag.lower(), name='合成时区请假', min_unit='hour',
                        allow_half_day=True, count_mode='workday', quota_mode='none', quota_calc_mode='none')
                    db.add(kind)
                    template = FlowTemplate(business_type='leave', name=tag, status='published')
                    db.add(template)
                    await db.flush()
                    template_id, kind_id = template.id, kind.id
                    version = FlowTemplateVersion(template_id=template.id, version=1, published=True,
                        definition={'nodes':[{'id':'review','type':'approval',
                            'approver_rule':{'type':'specified_user','user_ids':[login.aid]}},
                            {'id':'end','type':'end'}], 'config':{'auto_pass_same_person':False}}, variables=[])
                    db.add(version)
                    await db.flush()
                    template.current_version_id = version.id
                    version_id = version.id
                    rest = AttendanceShift(code=tag, name='请假相邻休息班', shift_kind='rest',
                        start_minute=0, end_minute=0, standard_minutes=0, status='active')
                    db.add(rest)
                    await db.flush()
                    rest_id = rest.id
                    for adjacent in (day-timedelta(days=1), day+timedelta(days=1)):
                        db.add(ShiftSchedule(employee_id=s.ids[0], work_date=adjacent, shift_id=rest_id))
                changed = await patch_role(admin, login.rid, {'permission_codes': [
                    'portal:access','attendance:read','attendance:write','attendance:calculate','attendance:import'],
                    'data_scope_type':'company'})
                assert changed.status_code == 200, changed.text
                s.leave_owner, logged = await login.login()
                assert logged.status_code == 200 and s.leave_owner.cookies.get('session_id')
            request = await s.leave_owner.post('/api/v1/my/requests', json=dict(request_type='leave',
                request_id=str(uuid4()), title='跨夜请假核对', detail=dict(leave_type=tag.lower(),
                start_date=str(start_date), end_date=str(end_date), start_time=start_time,
                end_time=end_time, days=days, note='真实提交并由另一人批准的合成申请')))
            assert request.status_code == 201 and request.json()['status'] == 'pending', request.text
            iid = request.json()['instance_id']
            async with s.factory() as db:
                node = await db.scalar(select(FlowNodeInstance).where(
                    FlowNodeInstance.instance_id == iid, FlowNodeInstance.status == 'pending'))
                node_id = node.id
            approved = await admin.post(f'/api/v1/my/todo/{node_id}/act', json={'action':'approve'})
            assert approved.status_code == 200 and approved.json()['status'] == 'approved', approved.text
            return iid
        s.approve_time_leave = approve
        yield s
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AttendanceChange).where(AttendanceChange.employee_id == s.ids[0]))
            if version_id is not None:
                instances = select(FlowInstance.id).where(FlowInstance.template_version_id == version_id)
                await db.execute(delete(LeaveUsage).where(LeaveUsage.instance_id.in_(instances)))
                await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id.in_(instances)))
                await db.execute(delete(LeaveRecord).where(LeaveRecord.approval_instance_id.in_(instances)))
                for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                    await db.execute(delete(model).where(model.instance_id.in_(instances)))
                await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id == version_id))
            if template_id is not None:
                template = await db.get(FlowTemplate, template_id)
                template.current_version_id = None
                await db.flush()
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == version_id))
                await db.delete(template)
            if kind_id is not None:
                await db.execute(delete(LeaveType).where(LeaveType.id == kind_id))
            if rest_id is not None:
                await db.execute(delete(ShiftSchedule).where(ShiftSchedule.shift_id == rest_id))
                await db.execute(delete(AttendanceShift).where(AttendanceShift.id == rest_id))
            user = await db.get(User, login.uid)
            user.employee_id = None


async def leave_state(s):
    result = await state(s)
    async with s.factory() as db:
        for model in (LeaveRecord, LeaveUsage):
            rows = (await db.scalars(select(model).where(model.employee_id == s.ids[0]))).all()
            result[model.__tablename__] = {row.id: deepcopy({col.name:getattr(row,col.name)
                for col in model.__table__.columns}) for row in rows}
        iids = [row['approval_instance_id'] for row in result['leave_record'].values()]
        for model, condition in [(FlowInstance, FlowInstance.id.in_(iids)),
            (ApprovalBusinessEffect, ApprovalBusinessEffect.instance_id.in_(iids)),
            (FlowNodeInstance, FlowNodeInstance.instance_id.in_(iids)),
            (FlowActionLog, FlowActionLog.instance_id.in_(iids))]:
            rows = (await db.scalars(select(model).where(condition))).all()
            result[model.__tablename__] = {row.id if hasattr(row,'id') else row.instance_id:
                deepcopy({col.name:getattr(row,col.name) for col in model.__table__.columns}) for row in rows}
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize('day,offset,next_offset,mode,minutes,leave_minutes,missing', [
    (date(2026,3,7),'-05:00','-04:00','middle',180,300,False),
    (date(2026,10,31),'-04:00','-05:00','middle',180,300,False),
    (date(2026,3,7),'-05:00','-04:00','tail',300,120,False),
    (date(2026,7,15),'-04:00','-04:00','head',360,120,False),
    (date(2026,7,15),'-04:00','-04:00','full',0,480,False),
    (date(2026,7,15),'-04:00','-04:00','single',0,120,True),
])
async def test_real_approved_leave_crosses_clock_change_and_preserves_sources(timezone_leave, accounts, day, offset, next_offset, mode, minutes, leave_minutes, missing):
    s = timezone_leave
    tomorrow = day + timedelta(days=1)
    punches = [('punch_in',f'{day}T22:00:00{offset}'), ('punch_out',f'{tomorrow}T06:00:00{next_offset}')]
    first, start, last, end = day, '23:00', tomorrow, '04:00'
    if mode == 'tail':
        first, start, end = tomorrow, '04:00', '06:00'
        punches[-1] = ('punch_out',f'{tomorrow}T04:00:00{next_offset}')
    elif mode in ('head','single'):
        start, end = '22:00', '00:00'
        punches[0] = ('punch_in',f'{tomorrow}T00:00:00{next_offset}')
        if mode == 'single': punches = punches[1:]
    elif mode == 'full':
        start, end, punches = '22:00', '06:00', []
    await s.prepare(day, 'night', punches)
    await s.approve_time_leave(day, first, start, last, end, str(Decimal(leave_minutes)/480))
    before = await leave_state(s)
    for _ in range(2):
        response = await s.leave_owner.post('/api/v1/attendance/calculate',json=dict(
            employee_ids=s.ids[:2], start_date=str(day), end_date=str(day), use_schedule=True))
        assert response.status_code == 200, response.text
        after = await leave_state(s)
        for table in set(before)-{'daily_attendance'}:
            assert after[table] == before[table]
        for key, row in before['daily_attendance'].items():
            if row['employee_id'] != s.ids[0]: assert after['daily_attendance'][key] == row
        result, = [row for row in after['daily_attendance'].values() if row['employee_id'] == s.ids[0]]
        assert result['standard_minutes'] == 480 and result['leave_minutes'] == leave_minutes
        assert result['actual_minutes'] == minutes
        assert result['is_missing_punch'] is missing and not result['is_absent']
        assert result['late_minutes'] == result['early_leave_minutes'] == 0
        assert result['workday_ot_minutes'] == result['restday_ot_minutes'] == result['holiday_ot_minutes'] == 0

    path = f"/api/v1/attendance/records/{result['id']}/detail"
    raw = result['normal_time_basis']
    assert raw['approved_leave_utc_intervals'] and raw['approved_leave_basis']
    limited = await s.leave_owner.get(path)
    assert limited.status_code == 200 and limited.json()['leaves'] == []
    assert limited.json()['record']['normal_time_basis'] == {k: raw[k] for k in (
        'policy', 'attendance_source', 'local_timezone', 'standard_minutes', 'actual_minutes')}
    observer, logged = await accounts.login(is_admin=True)
    assert logged.status_code == 200
    detail = await observer.get(path)
    assert detail.status_code == 200 and detail.json()['record']['normal_time_basis'] == raw
    assert detail.json()['leaves']
    assert await leave_state(s) == after


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', ['receipt', 'content', 'ambiguous_boundary', 'next_day_public'])
async def test_bad_approved_leave_basis_keeps_target_and_locked_other_records(timezone_leave, bad):
    s = timezone_leave
    day, tomorrow = date(2026,10,31), date(2026,11,1)
    await s.prepare(day, 'night', [('punch_in',f'{day}T22:00:00-04:00'),
                                 ('punch_out',f'{tomorrow}T06:00:00-05:00')])
    iid = await s.approve_time_leave(day, tomorrow if bad == 'ambiguous_boundary' else day,
        '01:00' if bad == 'ambiguous_boundary' else '23:00', tomorrow,
        '03:00' if bad == 'ambiguous_boundary' else '04:00', '0.25' if bad == 'ambiguous_boundary' else '0.625')
    if bad in ('receipt', 'content'):
        async with s.factory.begin() as db:
            if bad == 'receipt':
                await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id == iid))
            else:
                row = await db.scalar(select(LeaveRecord).where(LeaveRecord.approval_instance_id == iid))
                row.end_minute -= 1
    elif bad == 'next_day_public':
        # 没有可信凭据的旧单只能阻断，不能借“下一日”漏过此前夜班。
        async with s.factory.begin() as db:
            db.add(AttendanceSpecial(employee_id=s.ids[0], special_type='outing', start_date=tomorrow,
                end_date=tomorrow, start_minute=180, end_minute=240, status='approved', reason='合成旧单待核对'))
    before = await leave_state(s)
    response = await s.leave_owner.post('/api/v1/attendance/calculate', json=dict(
        employee_ids=s.ids[:2],start_date=str(day),end_date=str(day),use_schedule=True))
    assert response.status_code == 404, response.text
    assert await leave_state(s) == before
