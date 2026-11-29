"""明确日期锁定的入口、回滚和跨夜保护，使用服务器隔离 PostgreSQL。"""
from datetime import date
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.attendance import DailyAttendance, ShiftSchedule
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from tests.test_attendance_freshness import basis
from tests.test_attendance_inputs import own_month_only, punch_body
from tests.test_makeup_transactions import makeup_transaction, concurrent_requests, accounts, both_punches, approve
from tests.test_overtime_transactions import observe_wait

BASE = '/api/v1/attendance/settings/period-locks'


@pytest_asyncio.fixture
async def locks(basis):
    s = basis
    created = []
    async def create(start='2026-10-21', end='2026-10-21'):
        r = await s.client.post(BASE, json=dict(name='期间测试-'+uuid4().hex, start_date=start,
            end_date=end, employee_ids=[s.eid], reason='隔离验证锁定期间'))
        assert r.status_code == 201, r.text
        created.append(r.json()['id'])
        return r.json()
    s.create_lock = create
    try:
        yield s
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id.in_(created)))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id.in_(created)))
        await s.db.commit()


def blocked(r):
    assert r.status_code == 409 and r.json()['code'] == 'ATTENDANCE_PERIOD_LOCKED', r.text


@pytest.mark.asyncio
async def test_batch_skips_locked_employee_and_preserves_manual_result(locks):
    s = locks
    await own_month_only(s)
    assert (await s.recalc()).status_code == 200
    row = await s.db.scalar(select(DailyAttendance).where(
        DailyAttendance.employee_id == s.eid, DailyAttendance.work_date == date(2026,10,21)))
    row.actual_minutes = 137
    row.late_minutes = 9
    row.exceptions = 'manual_check'
    await s.db.commit()
    await s.db.refresh(row)
    before = {c.name:getattr(row,c.name) for c in row.__table__.columns}
    other = s.other
    s.db.add(ShiftSchedule(employee_id=other, work_date=date(2026,10,21), shift_id=s.shiftid))
    await s.db.commit()
    await s.create_lock()
    response = await s.client.post('/api/v1/attendance/calculate', json=dict(
        employee_ids=[s.eid, other], start_date='2026-10-21', end_date='2026-10-21', use_schedule=True))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['computed_days'] == 1
    assert [r['employee_id'] for r in data['skipped_locked_employees']] == [s.eid]
    await s.db.refresh(row)
    assert before == {c.name:getattr(row,c.name) for c in row.__table__.columns}
    assert await s.db.scalar(select(DailyAttendance.id).where(
        DailyAttendance.employee_id==other, DailyAttendance.work_date==date(2026,10,21)))


@pytest.mark.asyncio
async def test_lock_blocks_batch_inputs_reports_and_unlock_recovers(locks):
    s = locks
    await own_month_only(s)
    assert (await s.recalc()).status_code == 200
    before = [(r.id, r.actual_minutes, r.calculated_at) for r in (await s.db.scalars(
        select(DailyAttendance).where(DailyAttendance.employee_id == s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).all()]
    lock = await s.create_lock()
    skipped = await s.recalc()
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()['computed_days'] == 0
    assert [r['employee_id'] for r in skipped.json()['skipped_locked_employees']] == [s.eid]
    blocked(await s.client.post('/api/v1/attendance/schedule/assign', json={'items': [
        {'employee_id': s.eid, 'work_date': '2026-10-22', 'shift_id': s.shiftid},
        {'employee_id': s.eid, 'work_date': '2026-10-21', 'shift_id': s.shiftid}]}))
    blocked(await s.client.post('/api/v1/attendance/schedule/cycle', json=dict(employee_ids=[s.eid],
        anchor_date='2026-10-21', end_date='2026-10-22', pattern=[s.shiftid])))
    blocked(await s.client.delete('/api/v1/attendance/schedule', params=dict(employee_id=s.eid,
        start_date='2026-10-21', end_date='2026-10-21')))
    blocked(await s.leave())
    blocked(await s.client.post('/api/v1/attendance/monthly-report/generate?period=2026-10', json={}))
    from app.models.system import Employee
    number = (await s.db.get(Employee, s.eid)).employee_no
    blocked(await s.client.post('/api/v1/attendance/import/punches', json=punch_body(number)))
    after = [(r.id, r.actual_minutes, r.calculated_at) for r in (await s.db.scalars(
        select(DailyAttendance).where(DailyAttendance.employee_id == s.eid).order_by(
            DailyAttendance.id).execution_options(populate_existing=True))).all()]
    assert before == after
    assert (await s.recalc('2026-10-22','2026-10-22')).status_code == 200
    assert (await s.client.post(BASE, json=dict(name='重叠', start_date='2026-10-21',
        end_date='2026-10-21', employee_ids=[s.eid], reason='不应重复'))).status_code == 409
    r = await s.client.post(f"{BASE}/{lock['id']}/unlock", json=dict(
        expected_event_id=lock['event_id'], reason='核对后恢复'))
    assert r.status_code == 200 and len(r.json()['history']) == 2, r.text
    assert (await s.recalc()).status_code == 200


@pytest.mark.asyncio
async def test_lock_permissions_and_required_unlock_reason(locks):
    s = locks
    lock = await s.create_lock()
    assert (await s.client.post(f"{BASE}/{lock['id']}/unlock",
        json=dict(expected_event_id=lock['event_id'], reason='  '))).status_code == 404
    s.set_scope('self', permissions=frozenset({'portal:access','attendance:read'}))
    assert (await s.client.get(BASE)).status_code in (403,404)
    assert (await s.client.post(BASE,json=dict(name='越权',start_date='2026-10-21',
        end_date='2026-10-21',employee_ids=[s.eid],reason='不能创建'))).status_code in (403,404)


@pytest.mark.asyncio
async def test_locked_night_rejects_next_day_leave(locks):
    s = locks
    from app.models.attendance import AttendanceShift
    shift = await s.db.get(AttendanceShift, s.shiftid)
    shift.start_minute, shift.end_minute, shift.end_day_offset = 1320, 360, 1
    shift.break_start_minute, shift.break_end_minute = 180, 210
    await s.db.commit()
    await s.create_lock()
    blocked(await s.client.post('/api/v1/attendance/leaves', json=dict(employee_id=s.eid,
        leave_type='personal', start_date='2026-10-22', end_date='2026-10-22',
        start_minute=0,end_minute=360,leave_days=1)))


@pytest.mark.asyncio
async def test_pending_makeup_cannot_complete_while_locked(makeup_transaction):
    s = makeup_transaction
    _, nid = await s.submit_makeup(both_punches())
    r = await s.makeup_admin.post(BASE,json=dict(name='批准前锁定-'+uuid4().hex,
        employee_ids=[s.eid],start_date='2026-11-02',end_date='2026-11-02',reason='隔离核对'))
    assert r.status_code == 201,r.text
    lock = r.json()
    try:
        blocked(await approve(s.makeup_admin,nid))
        from tests.test_makeup_transactions import assert_pending
        from app.models.approval import FlowNodeInstance
        async with s.factory() as db:
            node=await db.get(FlowNodeInstance,nid)
            await assert_pending(db,node.instance_id,nid)
        assert (await s.makeup_admin.post(f"{BASE}/{lock['id']}/unlock",
            json=dict(expected_event_id=lock['event_id'],reason='恢复批准'))).status_code==200
        assert (await approve(s.makeup_admin,nid)).status_code==200
    finally:
        async with s.factory() as db:
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock['id']))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock['id']))
            await db.commit()


@pytest.mark.asyncio
async def test_lock_preserves_approved_leave_on_cancellation(locks):
    s = locks
    r = await s.leave()
    assert r.status_code == 201,r.text
    lid = r.json()['id']
    await s.create_lock()
    blocked(await s.client.patch(f'/api/v1/attendance/leaves/{lid}',json={'status':'cancelled'}))
    from app.models.attendance import LeaveRecord
    row = await s.db.get(LeaveRecord,lid,populate_existing=True)
    assert row.status=='approved'


@pytest.mark.asyncio
async def test_lock_waits_for_approval_then_prevents_revocation(makeup_transaction,monkeypatch):
    import asyncio
    from app.services import makeup_completion
    s = makeup_transaction
    _, nid = await s.submit_makeup(both_punches())
    entered, release = asyncio.Event(), asyncio.Event()
    original = makeup_completion.complete_makeup
    holder = []
    async def hold(db,inst):
        result = await original(db,inst)
        from sqlalchemy import text
        holder.append(await db.scalar(text('select pg_backend_pid()')))
        entered.set()
        await release.wait()
        return result
    monkeypatch.setattr(makeup_completion,'complete_makeup',hold)
    approval = asyncio.create_task(approve(s.makeup_admin,nid))
    locking = None
    try:
        await asyncio.wait_for(entered.wait(),15)
        locking = asyncio.create_task(s.other_admin.post(BASE,json=dict(
            name='并发期间锁定-'+uuid4().hex,employee_ids=[s.eid],
            start_date='2026-11-02',end_date='2026-11-02',reason='等待已有事务完成')))
        await observe_wait(s,holder[0])
    finally:
        release.set()
    approved, locked = await asyncio.gather(approval,locking)
    assert approved.status_code==200 and locked.status_code==201,(approved.text,locked.text)
    lock=locked.json()
    try:
        from app.models.attendance import PunchRecord
        async with s.factory() as db:
            card=await db.scalar(select(PunchRecord.id).where(PunchRecord.employee_id==s.eid,
                PunchRecord.source_system=='makeup_approval'))
        blocked(await s.makeup_admin.post(f'/api/v1/attendance/punch-records/{card}/revoke-makeup',
            json={'reason':'应被期间锁定阻止'}))
    finally:
        async with s.factory() as db:
            await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock['id']))
            await db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock['id']))
            await db.commit()


from tests.test_overtime_intervals import approved


@pytest.mark.asyncio
async def test_locked_overtime_cannot_be_cancelled(approved):
    s = approved
    iid = await s.create()
    from app.models.attendance import AttendanceSpecial
    row = await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))
    oid = row.id
    r = await s.client.post(BASE,json=dict(name='加班期间-'+uuid4().hex,employee_ids=[s.eid],
        start_date='2026-10-20',end_date='2026-10-20',reason='核对已批准来源'))
    assert r.status_code==201,r.text
    lock=r.json()
    try:
        blocked(await s.client.post(f'/api/v1/attendance/overtime-records/{oid}/cancel',
            json={'reason':'锁定期间不得取消'}))
        row=await s.db.get(AttendanceSpecial,oid,populate_existing=True)
        assert row.status=='approved'
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock['id']))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock['id']))
        await s.db.commit()


@pytest.mark.asyncio
async def test_start_day_overtime_does_not_lock_unrelated_next_day(approved):
    s = approved
    from tests.test_day_policies import prepare
    await prepare(s)
    iid = await s.create('22:00','02:00','4')
    from app.models.attendance import AttendanceSpecial
    row = await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))
    oid = row.id
    r = await s.client.post(BASE,json=dict(name='只锁次日-'+uuid4().hex,employee_ids=[s.eid],
        start_date='2026-10-21',end_date='2026-10-21',reason='次日独立班次核对'))
    assert r.status_code==201,r.text
    lock=r.json()
    try:
        r=await s.client.post(f'/api/v1/attendance/overtime-records/{oid}/cancel',
            json={'reason':'开始日加班不归次日班次'})
        assert r.status_code==200,r.text
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock['id']))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock['id']))
        await s.db.commit()


@pytest.mark.asyncio
async def test_new_policy_scope_cannot_remove_locked_old_scope(locks):
    s = locks
    from app.services.day_policy_rules import DEFAULTS
    path='/api/v1/attendance/settings/day-policies'
    body=dict(DEFAULTS,name='锁定版本保护-'+uuid4().hex,scenario='schedule',method='schedule_day',
        scope_type='employee',scope_values=[s.eid],effective_from='2026-10-01',effective_to='2026-10-31')
    r=await s.client.post(path,json=body)
    assert r.status_code==201,r.text
    old=r.json()
    assert (await s.client.post(f"{path}/{old['id']}/enabled",json=dict(
        expected_digest=old['digest'],expected_event_id=old['event_id']))).status_code==200
    await s.create_lock()
    body.update(plan_id=old['plan_id'],scope_values=[s.other],effective_from='2026-10-20',effective_to='2026-10-20')
    r=await s.client.post(path,json=body)
    assert r.status_code==201,r.text
    new=r.json()
    blocked(await s.client.post(f"{path}/{new['id']}/enabled",json=dict(
        expected_digest=new['digest'],expected_event_id=new['event_id'])))


@pytest.mark.asyncio
async def test_unlocked_staff_keep_existing_ownership_behavior(locks,monkeypatch):
    from types import SimpleNamespace
    from app.services import day_policies, shift_definition
    from app.services.attendance_locks import protect_leave, protect_overtime
    s=locks
    def unexpected(*args,**kwargs):
        raise AssertionError('没有锁定时不额外核对原有业务资料')
    monkeypatch.setattr(day_policies,'active',unexpected)
    monkeypatch.setattr(shift_definition,'shift_from_row',unexpected)
    row=SimpleNamespace(employee_id=s.eid,start_date=date(2026,10,21),end_date=date(2026,10,21),
        start_minute=0,end_minute=1440)
    await protect_leave(s.db,row)
    await protect_overtime(s.db,row)


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['unsupported_shift','missing_schedule'])
async def test_locked_legacy_previous_shift_needs_review(locks,damage):
    s=locks
    from app.models.attendance import AttendanceShift,LeaveRecord
    from sqlalchemy import func
    if damage=='unsupported_shift':
        shift=await s.db.get(AttendanceShift,s.shiftid)
        shift.shift_kind='flexible'
    else:
        await s.db.execute(delete(ShiftSchedule).where(
            ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==date(2026,10,21)))
    await s.db.commit()
    await s.create_lock()
    count=await s.db.scalar(select(func.count()).select_from(LeaveRecord).where(LeaveRecord.employee_id==s.eid))
    blocked(await s.client.post('/api/v1/attendance/leaves',json=dict(employee_id=s.eid,
        leave_type='personal',start_date='2026-10-22',end_date='2026-10-22',
        start_minute=0,end_minute=360,leave_days=1)))
    assert await s.db.scalar(select(func.count()).select_from(LeaveRecord).where(LeaveRecord.employee_id==s.eid))==count


@pytest.mark.asyncio
async def test_locked_legacy_overtime_ownership_error_preserves_source(approved,monkeypatch):
    s=approved
    iid=await s.create()
    from app.models.attendance import AttendanceSpecial
    from app.services import day_policy_rules
    row=await s.db.scalar(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))
    oid=row.id
    r=await s.client.post(BASE,json=dict(name='归属无法核对-'+uuid4().hex,employee_ids=[s.eid],
        start_date='2026-10-20',end_date='2026-10-20',reason='核对异常资料保护'))
    assert r.status_code==201,r.text
    lock=r.json()
    def conflict(*args,**kwargs):
        raise ValueError('历史归属资料冲突')
    monkeypatch.setattr(day_policy_rules,'choose',conflict)
    try:
        blocked(await s.client.post(f'/api/v1/attendance/overtime-records/{oid}/cancel',
            json={'reason':'归属不明时暂停取消'}))
        row=await s.db.get(AttendanceSpecial,oid,populate_existing=True)
        assert row.status=='approved'
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==lock['id']))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id==lock['id']))
        await s.db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize('scope',['self','company'])
async def test_portal_lock_dates_are_own_only_and_audit_is_private(locks,scope):
    s=locks
    lock=await s.create_lock()
    r=await s.client.post(BASE,json=dict(name='其他员工内部名称',start_date='2026-10-22',
        end_date='2026-10-22',employee_ids=[s.other],reason='其他员工内部原因'))
    assert r.status_code==201,r.text
    other=r.json()['id']
    try:
        s.set_scope(scope,permissions=frozenset({'portal:access'}))
        r=await s.client.get('/api/v1/my/attendance/summary',params=dict(period='2026-10',employee_id=s.other))
        assert r.status_code==200,r.text
        assert r.json()['locked_periods']==[dict(start_date='2026-10-21',end_date='2026-10-21')]
        assert lock['name'] not in r.text and lock['reason'] not in r.text
        assert '其他员工内部' not in r.text
    finally:
        await s.db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id==other))
        await s.db.execute(delete(AttendanceLock).where(AttendanceLock.id==other))
        await s.db.commit()


@pytest.mark.asyncio
async def test_portal_lock_month_edges_and_unlock_refresh(locks):
    s=locks
    previous=await s.create_lock('2026-09-30','2026-09-30')
    await s.create_lock('2026-11-01','2026-11-01')
    await s.create_lock('2026-09-28','2026-09-29')
    async def dates(period):
        r=await s.client.get('/api/v1/my/attendance/summary',params={'period':period})
        assert r.status_code==200,r.text
        return r.json()['locked_periods']
    assert await dates('2026-10')==[
        dict(start_date='2026-09-30',end_date='2026-09-30'),
        dict(start_date='2026-11-01',end_date='2026-11-01')]
    r=await s.client.post(f"{BASE}/{previous['id']}/unlock",json=dict(
        expected_event_id=previous['event_id'],reason='核对后恢复'))
    assert r.status_code==200,r.text
    assert await dates('2026-10')==[dict(start_date='2026-11-01',end_date='2026-11-01')]
    assert await dates('2026-12')==[]


@pytest.mark.asyncio
@pytest.mark.parametrize('permission,own',[(False,True),(True,False)])
async def test_portal_lock_dates_require_portal_and_employee(locks,permission,own):
    s=locks
    await s.create_lock()
    s.set_scope('company',own=own,permissions=frozenset({'portal:access'} if permission else {'attendance:read'}))
    r=await s.client.get('/api/v1/my/attendance/summary?period=2026-10')
    assert r.status_code==403,r.text
    assert 'locked_periods' not in r.json()


@pytest.mark.asyncio
async def test_partial_lock_skips_whole_employee_even_without_schedule(locks):
    s = locks
    await own_month_only(s)
    assert (await s.recalc()).status_code == 200
    before = [{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in (await s.db.scalars(
        select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).all()]
    lock = await s.create_lock()
    await s.db.execute(delete(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid))
    await s.db.commit()
    response = await s.recalc()
    assert response.status_code == 200, response.text
    assert response.json()['computed_days'] == 0
    assert response.json()['skipped_locked_employees'][0]['locked_periods'] == [dict(
        start_date='2026-10-21',end_date='2026-10-21',reason='该期间已锁定，保留原考勤结果')]
    after = [{c.name:getattr(r,c.name) for c in r.__table__.columns} for r in (await s.db.scalars(
        select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).all()]
    assert before == after
    # 解锁之后恢复原有排班校验，不能继续假报成功。
    assert (await s.client.post(f"{BASE}/{lock['id']}/unlock",json=dict(
        expected_event_id=lock['event_id'],reason='恢复重算核对'))).status_code == 200
    assert (await s.recalc()).status_code == 404


@pytest.mark.asyncio
async def test_skip_still_checks_access_and_schedule_mode(locks):
    s=locks
    await s.create_lock()
    r=await s.client.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid],
        start_date='2026-10-21',end_date='2026-10-21',use_schedule=False))
    assert r.status_code == 404,r.text
    s.set_scope('self',permissions=frozenset({'attendance:calculate'}))
    r=await s.client.post('/api/v1/attendance/calculate',json=dict(employee_ids=[s.eid,s.other],
        start_date='2026-10-21',end_date='2026-10-21'))
    assert r.status_code == 404,r.text
    assert 'skipped_locked_employees' not in r.json()
