"""只在独立演示库核对。读取期间撤去查看权，不能在撤权后继续返回旧明细。"""
import asyncio

import pytest
from sqlalchemy import select, text

from app.models.attendance import AttendanceMonthSummary, AttendanceSpecial, DailyAttendance, LeaveRecord
from tests.rbac_client import patch_role
from tests.test_attendance_core_read_roles import login_reader
from tests.test_attendance_waiting_access import DAY, PERIOD, attendance_writer, snapshot  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer, wait_for_holder  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["none", "permission", "scope"])
@pytest.mark.parametrize("view", ["daily", "monthly", "leave", "compensatory"])
async def test_waiting_report_rechecks_access_before_returning(attendance_writer, view, change):
    s = attendance_writer
    target = s.attendance_target
    note = "等待期间的合成请假事由"
    async with s.factory.begin() as db:
        rid = (await db.scalars(select(DailyAttendance.id).where(
            DailyAttendance.employee_id == target, DailyAttendance.work_date == DAY))).one()
        month = (await db.scalars(select(AttendanceMonthSummary).where(
            AttendanceMonthSummary.employee_id == target, AttendanceMonthSummary.period == PERIOD))).one()
        month.leave_days_by_type = '{"personal": 0.5}'
        leave = LeaveRecord(employee_id=target, leave_type="personal", start_date=DAY, end_date=DAY,
                            start_minute=540, end_minute=600, reason=note, status="pending")
        old = AttendanceSpecial(employee_id=target, special_type="compensatory", start_date=DAY, end_date=DAY,
                                start_minute=600, end_minute=660, hours=1, reason=note, status="approved")
        db.add_all([leave, old])
        await db.flush()
        ids = [(LeaveRecord, leave.id), (AttendanceSpecial, old.id)]

    async def original():
        async with s.factory() as db:
            return [(await db.execute(select(model.__table__).where(model.id == pk))).one()
                    for model, pk in ids]

    filters = dict(start_date=str(DAY), end_date=str(DAY), employee_id=target)
    route, params, table = {
        "daily": (f"records/{rid}/detail", {}, "daily_attendance"),
        "monthly": ("monthly-report", dict(period=PERIOD), "attendance_month_summary"),
        "leave": ("leaves", filters, "leave_record"),
        "compensatory": ("special-records", dict(**filters, special_type="compensatory"), "attendance_special"),
    }[view]
    path = "/api/v1/attendance/" + route

    def check_visible(response):
        assert response.status_code == 200
        if view == "monthly":
            row, = response.json()["items"]
            assert row["employee_id"] == target and row["leave_days_by_type"] == {"personal": 0.5}
        elif view == "daily":
            row = response.json()
            assert row["leaves"][0]["reason"] == note
            assert row["specials_by_type"]["compensatory"][0]["reason"] == note
            assert row["specials"][0]["reason"] == note
        else:
            assert response.json()["items"][0]["reason"] == note

    try:
        before, sources = await snapshot(s), await original()
        reader = await login_reader(s, ["attendance:read", "leave:read"])
        check_visible(await reader.get(path, params=params))
        # 同一测试库中的独立连接模拟查询等待，不占用员工、账号或角色表。
        async with s.factory() as holder:
            await holder.execute(text(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE"))
            pid = await holder.scalar(text("SELECT pg_backend_pid()"))
            pending = asyncio.create_task(reader.get(path, params=params))
            try:
                await wait_for_holder(s, pid, pending)
                if change != "none":
                    fields = dict(permission_codes=["attendance:read"]) if change == "permission" else dict(data_scope_type="self")
                    changed = await asyncio.wait_for(patch_role(s.admin, s.rid, fields), timeout=15)
                    assert changed.status_code == 200 and not pending.done()
            finally:
                await holder.rollback()
                result = await asyncio.wait_for(pending, timeout=30)
        if change != "none":
            # 先检查未重新登录的同一客户端，再按新权限登录。
            assert (await reader.get(path, params=params)).status_code == 401
            limited, login = await s.login()
            assert login.status_code == 200
            hidden = await limited.get(path, params=params)
            assert note not in hidden.text and "leave_days_by_type" not in hidden.text
            if change == "scope":
                if view == "daily":
                    assert hidden.status_code == 404
                else:
                    assert hidden.status_code == 200 and hidden.json()["items"] == []
            elif view in ("leave", "compensatory"):
                assert hidden.status_code == 403
            else:
                assert hidden.status_code == 200
        observer, login = await s.login(is_admin=True)
        assert login.status_code == 200
        check_visible(await observer.get(path, params=params))
        assert await snapshot(s) == before and await original() == sources
        if change == "none":
            check_visible(result)
        else:
            assert result.status_code == 401
            assert note not in result.text and "leave_days_by_type" not in result.text
    finally:
        async with s.factory.begin() as db:
            for model, pk in ids:
                await db.delete(await db.get(model, pk))
