"""演示库真实调动。日报已核对部门、正在读取打卡时调动，不能再返回原范围的明细。"""
import asyncio
from datetime import date

import pytest
from sqlalchemy import delete, select, text

from app.models.attendance import DailyAttendance
from app.models.hr import LifecycleEvent, TransferRecord
from app.models.system import Employee, Department, DataScopeRule
from tests.rbac_client import patch_role
from uuid import uuid4
from tests.test_attendance_core_read_roles import login_reader
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer, wait_for_holder  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["dept_custom", "dept_and_children"])
@pytest.mark.parametrize("which", ["none", "actor", "target"])
async def test_daily_read_during_department_transfer(training_writer, which, scope):
    s = training_writer
    actor, target = s.people[:2]
    moving = target if which == 'target' else actor
    reason = '日报等待期间部门调动演示'
    async with s.factory.begin() as db:
        child = Department(code='TR-'+uuid4().hex[:12], name='调动核对下级部门',
                           status='active', level=2, parent_id=s.departments[0])
        db.add(child)
        await db.flush()
        child_id = child.id
        (await db.get(Employee,target)).department_id = child_id
        report = DailyAttendance(employee_id=target, work_date=date(2026,11,30),
                                 actual_minutes=437, standard_minutes=480)
        db.add(report)
        await db.flush()
        rid = report.id
    path = f'/api/v1/attendance/records/{rid}/detail'

    async def original():
        async with s.factory() as db:
            return (await db.execute(select(DailyAttendance.__table__).where(DailyAttendance.id == rid))).one()

    try:
        before = await original()
        allowed = which == 'none' or (which == 'actor' and scope == 'dept_custom')
        if scope == 'dept_custom':
            result = await patch_role(s.admin, s.rid, dict(permission_codes=['attendance:read'],
                data_scope_type=scope, department_ids=[child_id]))
            assert result.status_code == 200
            reader, logged = await s.login()
            assert logged.status_code == 200
        else:
            reader = await login_reader(s, ['attendance:read'], scope)
        me = await reader.get('/api/v1/auth/me')
        assert me.status_code == 200 and not me.json()['is_super']
        current = await reader.get(path)
        assert current.status_code == 200 and current.json()['record']['actual_minutes'] == 437
        cookie = reader.cookies['session_id']
        async with s.factory() as holder:
            await holder.execute(text("LOCK TABLE punch_record IN ACCESS EXCLUSIVE MODE"))
            pid = await holder.scalar(text("SELECT pg_backend_pid()"))
            pending = asyncio.create_task(reader.get(path))
            try:
                await wait_for_holder(s, pid, pending)
                if which != 'none':
                    moved = await asyncio.wait_for(s.admin.post(f'/api/v1/hr/employees/{moving}/lifecycle', json=dict(
                        action='transfer', effective_date='2026-12-01', department_id=s.departments[1], reason=reason)), 20)
                    assert moved.status_code == 200
                    async with s.factory() as db:
                        assert (await db.get(Employee, moving)).department_id == s.departments[1]
                assert not pending.done()
            finally:
                await holder.rollback()
                result = await asyncio.wait_for(pending, 30)
        assert reader.cookies['session_id'] == cookie
        assert (await reader.get('/api/v1/auth/me')).status_code == 200
        later = await reader.get(path)
        assert later.status_code == (200 if allowed else 404)
        admin, login = await s.login(is_admin=True)
        assert login.status_code == 200
        checked = await admin.get(path)
        assert checked.status_code == 200 and checked.json()['record']['actual_minutes'] == 437
        assert before == await original()
        print('DEPARTMENT_RECHECK', scope, which, current.status_code, result.status_code, later.status_code, checked.status_code)
        if allowed:
            assert result.status_code == 200 and result.json() == current.json()
        else:
            assert result.status_code == 404 and 'actual_minutes' not in result.text
    finally:
        async with s.factory.begin() as db:
            for model in (LifecycleEvent, TransferRecord):
                await db.execute(delete(model).where(model.employee_id == moving, model.reason == reason))
            await db.execute(delete(DataScopeRule).where(DataScopeRule.role_id==s.rid,
                DataScopeRule.target_department_id==child_id))
            (await db.get(Employee,target)).department_id=s.departments[0]
            await db.flush()
            await db.execute(delete(Department).where(Department.id==child_id))
            await db.execute(delete(DailyAttendance).where(DailyAttendance.id == rid))
