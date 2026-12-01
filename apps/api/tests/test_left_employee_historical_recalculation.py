"""真实离职手续后重算历史考勤，同时保留旧工资和另一位锁定员工。

本文件只准备服务器隔离库样本；不用伪造登录或审批记录。
"""
from copy import deepcopy
from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import (
    AttendanceChange, AttendanceImportBatch, AttendanceMonthSummary,
    DailyAttendance, PunchRecord, ShiftSchedule,
)
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.hr import LifecycleEvent, PersonnelProfile
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, TaxLedger
from app.models.system import Employee
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions

DAY = date(2026, 12, 1)
LOCKS = '/api/v1/attendance/settings/period-locks'


async def post_ok(s, path, body, status=200):
    response = await s.a.post(path, json=body)
    assert response.status_code == status, response.text
    return response.json()


async def daily(s, employee_id):
    async with s.factory() as db:
        row = await db.scalar(select(DailyAttendance).where(
            DailyAttendance.employee_id == employee_id, DailyAttendance.work_date == DAY))
        return None if row is None else deepcopy({c.name: getattr(row, c.name)
                                                  for c in DailyAttendance.__table__.columns})


async def protected(s):
    """按原字段逐项核对，不只比较总金额。"""
    async with s.factory() as db:
        wage_ids = select(PayrollDetail.id).where(PayrollDetail.employee_id == s.eid)
        clauses = {
            PayrollTask: PayrollTask.scheme_id.in_(s.schemes),
            PayrollDetail: PayrollDetail.employee_id == s.eid,
            PayrollDetailItem: PayrollDetailItem.detail_id.in_(wage_ids),
            TaxLedger: TaxLedger.employee_id == s.eid,
            AttendanceLock: AttendanceLock.id == s.left_history_lock,
            AttendanceLockEvent: AttendanceLockEvent.lock_id == s.left_history_lock,
            PunchRecord: PunchRecord.employee_id.in_([s.eid, s.left_history_sentinel]),
            ShiftSchedule: ShiftSchedule.employee_id.in_([s.eid, s.left_history_sentinel]),
            Employee: Employee.id.in_([s.eid, s.left_history_sentinel]),
            LifecycleEvent: LifecycleEvent.employee_id.in_([s.eid, s.left_history_sentinel]),
        }
        state = {}
        for model, condition in clauses.items():
            rows = (await db.scalars(select(model).where(condition)
                    .order_by(*model.__table__.primary_key.columns))).all()
            state[model.__tablename__] = [deepcopy({c.name: getattr(row, c.name)
                        for c in model.__table__.columns}) for row in rows]
        earlier = (await db.scalars(select(DailyAttendance).where(
            DailyAttendance.employee_id == s.eid, DailyAttendance.work_date < DAY)
            .order_by(DailyAttendance.id))).all()
        state['earlier_daily_attendance'] = [deepcopy({c.name: getattr(row, c.name)
                        for c in DailyAttendance.__table__.columns}) for row in earlier]
    state['locked_person_daily'] = await daily(s, s.left_history_sentinel)
    return state


@pytest_asyncio.fixture
async def historical_employee(payroll_transactions, monkeypatch):
    # 这些旧用例检查离职后的历史重算，模拟经办人在两个最后日期之后补录已结束的任职。
    from app.services import personnel_approval_effects
    monkeypatch.setattr(personnel_approval_effects, 'shanghai_today', lambda: date(2027, 1, 1))
    s = payroll_transactions
    prefix = 'LH-' + uuid4().hex[:12]
    s.left_history_prefix = prefix
    s.left_history_sentinel = None
    s.left_history_lock = None
    try:
        # 先按正常工资接口锁定旧月份，之后不允许考勤重算改写这份工资及税费。
        await post_ok(s, f'/api/v1/payroll/tasks/{s.tids[0]}/lock', {})
        person = await post_ok(s, '/api/v1/hr/employees', dict(
            employee_no=prefix, name='离职历史重算锁定对照员工', hire_date=str(DAY)), 201)
        s.left_history_sentinel = person['id']
        async with s.factory() as db:
            target = await db.get(Employee, s.eid)
            number = target.employee_no
            shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(
                ShiftSchedule.employee_id == s.eid).limit(1))
        await post_ok(s, '/api/v1/attendance/schedule/assign', dict(items=[
            dict(employee_id=eid, work_date=str(DAY), shift_id=shift_id)
            for eid in [s.eid, s.left_history_sentinel]]))
        records = [dict(external_id=f'{prefix}-{eid}-{side}', employee_no=no,
                        work_date=str(DAY), punch_type=side, punch_minute=clock)
                   for eid, no in [(s.eid, number), (s.left_history_sentinel, prefix)]
                   for side, clock in [('punch_in', '09:05'), ('punch_out', '18:00')]]
        result = await post_ok(s, '/api/v1/attendance/import/punches', dict(
            source_system=prefix, client_batch_no=prefix + '-first',
            mapping_version='v1', records=records))
        assert result['success_rows'] == 4
        initial = await post_ok(s, '/api/v1/attendance/calculate', dict(
            employee_ids=[s.eid, s.left_history_sentinel], start_date=str(DAY), end_date=str(DAY)))
        assert initial['computed_days'] == 2
        assert (await daily(s, s.eid))['actual_minutes'] == 475
        async with s.factory() as db:
            row = await db.scalar(select(DailyAttendance).where(
                DailyAttendance.employee_id == s.left_history_sentinel, DailyAttendance.work_date == DAY))
            row.actual_minutes, row.late_minutes = 137, 9
            row.exceptions = '管理员手工核对的锁定对照，请保留原结果'
            await db.commit()
        locked = await post_ok(s, LOCKS, dict(name=prefix + '-KEEP',
            start_date=str(DAY), end_date=str(DAY), employee_ids=[s.left_history_sentinel],
            reason='保留已核对的另一人手工结果'), 201)
        s.left_history_lock = locked['id']
        # 设备晚到的正常上班卡通过导入接口进入，旧日报应从475分钟更新为480分钟。
        late = await post_ok(s, '/api/v1/attendance/import/punches', dict(
            source_system=prefix, client_batch_no=prefix + '-later', mapping_version='v1',
            records=[dict(external_id=prefix + '-ontime', employee_no=number,
                          work_date=str(DAY), punch_type='punch_in', punch_minute='09:00')]))
        assert late['success_rows'] == 1
        yield s
    finally:
        async with s.factory() as db:
            if s.left_history_lock is not None:
                await db.execute(delete(AttendanceLockEvent).where(
                    AttendanceLockEvent.lock_id == s.left_history_lock))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == s.left_history_lock))
            if s.left_history_sentinel is not None:
                for model in (AttendanceMonthSummary, AttendanceChange, DailyAttendance,
                              ShiftSchedule, PunchRecord, LifecycleEvent, PersonnelProfile):
                    await db.execute(delete(model).where(model.employee_id == s.left_history_sentinel))
                await db.execute(delete(Employee).where(Employee.id == s.left_history_sentinel))
            # 上层工资夹具负责目标员工；本层只清理自己新建的离职手续及导入批次。
            await db.execute(delete(LifecycleEvent).where(
                LifecycleEvent.employee_id == s.eid, LifecycleEvent.reason == prefix))
            await db.execute(delete(PunchRecord).where(PunchRecord.source_system == prefix))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.source_system == prefix))
            await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize('leave', [False, True], ids=['active-control', 'left-historical'])
async def test_historical_recalculation_keeps_locked_person_and_old_wages(historical_employee, leave):
    s = historical_employee
    if leave:
        # 通过真实人事手续离职；所重算日期在离职日前，不涉及离职后的出勤。
        result = await post_ok(s, f'/api/v1/hr/employees/{s.eid}/lifecycle', dict(
            action='resign', effective_date='2026-12-02', last_pay_date='2026-12-02', reason=s.left_history_prefix))
        assert result['status_after'] == 'left'
    before = await protected(s)
    old_daily = await daily(s, s.eid)
    response = await s.a.post('/api/v1/attendance/calculate', json=dict(
        employee_ids=[s.eid, s.left_history_sentinel], start_date=str(DAY), end_date=str(DAY)))
    assert response.status_code == 200, response.text
    result = response.json()
    after_daily = await daily(s, s.eid)
    # 在结果断言前核对保护范围，原工资、税费及已锁手工结果不得变化。
    assert await protected(s) == before
    assert old_daily['actual_minutes'] == 475
    print({'proof': 'LEFT_HISTORICAL_RECALCULATION', 'left': leave,
           'computed_days': result['computed_days'],
           'target_minutes_before': old_daily['actual_minutes'],
           'target_minutes_after': after_daily['actual_minutes'],
           'locked_person_and_old_wages_unchanged': True})
    assert result['computed_days'] == result['scheduled_employees_days'] == 1
    assert [item['employee_id'] for item in result['skipped_locked_employees']] == [s.left_history_sentinel]
    assert after_daily['actual_minutes'] == after_daily['standard_minutes'] == 480
    assert after_daily['late_minutes'] == 0 and not after_daily['is_missing_punch']
