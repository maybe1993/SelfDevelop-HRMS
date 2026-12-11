"""病假取数使用原审批凭据、净工作段和考勤日报。仅在服务器执行。"""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.approval import ApprovalBusinessEffect, FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import DailyAttendance, LeaveRecord, ShiftSchedule
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.services import attendance_freshness
from app.services import sick_leave_pay_attendance as attendance
from app.services.daily_time_intervals import POLICY as TIMEZONE_POLICY
from app.services.daily_time_intervals import scheduled_utc_intervals
from app.services.daily_timezone_leaves import LeaveSources
from app.services.request_contract import minute, normalize_detail, payload_hash
from app.services.shift_definition import shift_from_row
from app.services.sick_leave_pay import SickLeavePayConfigError
from tests.test_payroll_transactions import accounts, payroll_transactions  # noqa: F401

DAY = date(2026, 11, 10)
TOMORROW = DAY + timedelta(days=1)
EID = 3


def _approval(row_id, start='09:00', end='14:00', *, first=DAY, last=DAY, kind='sick', employee_id=EID):
    detail = normalize_detail('leave', dict(start_date=str(first), end_date=str(last), start_time=start,
        end_time=end, leave_type=kind, days='0.5'))
    sid = str(uuid4())
    checksum = payload_hash('leave', '合成请假', detail, employee_id)
    inst = dict(id=row_id + 100, business_type='leave', status='approved', business_id='myreq-' + sid,
        idempotency_key='myreq:v1:' + sid, form_snapshot=dict(detail, title='合成请假',
            applicant_employee_id=employee_id, _request=dict(version=1, owner_employee_id=employee_id,
                source_id=sid, payload_hash=checksum)))
    row = dict(id=row_id, employee_id=employee_id, leave_type=kind, start_date=first, end_date=last,
        start_minute=minute(start), end_minute=minute(end, True), leave_days=Decimal(detail['days']),
        reason=None, approval_instance_id=inst['id'], status='approved')
    effect = dict(leave_record_id=row_id, instance_id=inst['id'], source_id=sid, payload_hash=checksum)
    return row, effect, inst


def _sources(*approvals):
    rows, effects, instances = {}, {}, {}
    owned = []
    for row, effect, inst in approvals:
        rows[row['id']] = SimpleNamespace(**row)
        if effect is not None:
            effects[row['id']] = SimpleNamespace(**effect)
        if inst is not None:
            instance = instances[inst['id']] = SimpleNamespace(**inst)
            owned.append((instance, (row['start_date'], row['end_date'])))
    return LeaveSources({EID: list(rows.values())}, effects, instances, {EID: owned})


def _shifts(*days, zone=None):
    assignments, daily, histories = {}, {}, {}
    for index, (day, kind) in enumerate(days, 1):
        start, end, bs, be = {'fixed': (540, 1080, 720, 780), 'night': (1320, 360, None, None),
                              'rest': (0, 0, None, None)}[kind]
        raw = SimpleNamespace(id=40 + index, code=kind, name=kind, start_minute=start, end_minute=end,
            break_start_minute=bs, break_end_minute=be, status='active', punch_required=True,
            shift_kind='rest' if kind == 'rest' else 'fixed')
        assignments[day] = (SimpleNamespace(id=50 + index, source='manual'), raw)
        normal = None
        if zone:
            history = histories[EID, day] = SimpleNamespace(id=60, group_id=7, timezone=zone, effective_date=DAY)
            normal = dict(policy=TIMEZONE_POLICY, local_timezone=zone, group_timezone_history_id=history.id,
                planned_utc_intervals=[[a.isoformat(), b.isoformat()] for a, b in
                    scheduled_utc_intervals(day, shift_from_row(raw), zone)])
        daily[day] = SimpleNamespace(id=70 + index, shift_id=raw.id, basis_event_id=0,
            input_signature=chr(96 + index) * 64, standard_minutes=0 if kind == 'rest' else 480,
            normal_time_basis=normal, exempt_basis=None, public_basis=None, closing_basis=None)
    return attendance._ScheduleInputs(assignments, daily, {}, histories,
        lambda eid, day: shift_from_row(assignments[day][1]))


def _reader(monkeypatch, source, schedule):
    async def load(db, ids, start, end):
        assert ids == [EID]
        return source

    async def schedules(db, employee_id, start, end):
        assert schedule is not None, '没有病假时不应读取排班或日报'
        return schedule

    monkeypatch.setattr(attendance.daily_timezone_leaves, 'load', load)
    monkeypatch.setattr(attendance, '_load_schedule_inputs', schedules)

    async def read(first=DAY, last=DAY):
        return await attendance.load_sick_leave_pay_attendance(None, employee_id=EID, start=first, end=last)
    return read


@pytest.mark.asyncio
async def test_half_day_excludes_break_and_merges_duplicate_approvals(monkeypatch):
    first = _approval(1)
    repeat = _approval(2, '09:30', '12:00')
    source = _sources(first, repeat)
    read = _reader(monkeypatch, source, _shifts((DAY, 'fixed')))
    result = await read()
    day, = result.days
    assert (day.scheduled_minutes, day.sick_minutes) == (480, 240)
    proof, = result.basis['days']
    assert proof['sick_work_segments'] == [[540, 720], [780, 840]]
    assert [entry['leave_record_id'] for entry in proof['leaves']] == [1, 2]
    assert proof['leaves'][0]['approval_instance_id'] == 101
    assert proof['leaves'][0]['approval_status'] == 'approved'
    assert proof['leaves'][0]['payload_hash'] == first[1]['payload_hash']
    assert [(item['schedule_id'], item['shift_id'], item['daily_attendance_id']) for item in proof['schedules']] == [(51, 41, 71)]
    assert day.attendance_ref == proof['attendance_ref']
    assert await read() == result
    source.records[EID].reverse()
    assert await read() == result


@pytest.mark.asyncio
@pytest.mark.parametrize('source_kind', ['empty', 'personal', 'pending_sick'])
async def test_no_approved_sick_leave_returns_empty_without_schedule(monkeypatch, source_kind):
    cases = {'empty': (), 'personal': (_approval(1, kind='personal'),),
             'pending_sick': ((_approval(2)[0] | {'status': 'pending'}, None, None),)}
    read = _reader(monkeypatch, _sources(*cases[source_kind]), None)
    result = await read()
    assert result.days == () and result.basis['days'] == []
    assert result.basis['digest'] == (await read()).basis['digest']


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['old_unlinked', 'receipt', 'record'])
async def test_old_or_missing_approval_evidence_blocks_payroll(monkeypatch, missing):
    row, effect, inst = _approval(1)
    if missing == 'old_unlinked':
        source = _sources((row | {'approval_instance_id': None}, None, None))
    elif missing == 'receipt':
        source = _sources((row, None, inst))
    else:
        source = _sources((row, effect, inst))
        source.records[EID].clear()
    read = _reader(monkeypatch, source, _shifts((DAY, 'fixed')))
    with pytest.raises(SickLeavePayConfigError, match='批准.*无法对应.*薪资专员'):
        await read()


@pytest.mark.asyncio
async def test_night_work_uses_actual_local_days_and_previous_shift_in_second_window(monkeypatch):
    read = _reader(monkeypatch, _sources(_approval(1, '23:00', '03:00', last=TOMORROW)),
        _shifts((DAY, 'night'), (TOMORROW, 'fixed'), zone='America/New_York'))
    result = await read(DAY, TOMORROW)
    assert [(d.sick_day, d.scheduled_minutes, d.sick_minutes) for d in result.days] == [
        (DAY, 120, 60), (TOMORROW, 840, 180)]
    assert [s['schedule_date'] for s in result.basis['days'][1]['schedules']] == [str(DAY), str(TOMORROW)]
    assert result.basis['days'][1]['local_timezone'] == 'America/New_York'
    assert (await read(TOMORROW, TOMORROW)).days == result.days[1:]


@pytest.mark.asyncio
@pytest.mark.parametrize('problem,message', [
    ('other', '另一种已批准请假'), ('exempt', '豁免'), ('stale', '重新计算'),
    ('timezone_change', '另一个时区'), ('clock_change', '时钟跳时、重复'),
])
async def test_uncertain_coverage_stops_for_review(monkeypatch, problem, message):
    first, last = (date(2026, 10, 31), date(2026, 11, 1)) if problem == 'clock_change' else (DAY, TOMORROW)
    zone = 'America/New_York' if problem in ('timezone_change', 'clock_change') else None
    if zone:
        schedule = _shifts((first, 'night'), (last, 'rest'), zone=zone)
        approvals = [_approval(1, '23:00', '01:30' if problem == 'clock_change' else '04:00',
                               first=first, last=last)]
        if problem == 'timezone_change':
            schedule.histories[EID, last] = SimpleNamespace(timezone='Asia/Shanghai')
    else:
        last = first
        schedule = _shifts((first, 'fixed'))
        approvals = [_approval(1)]
        if problem == 'other':
            approvals.append(_approval(2, '10:00', '11:00', kind='annual'))
        elif problem == 'exempt':
            schedule.daily[first].exempt_basis = dict(parameters={'punch_exempt': False},
                coverage={'intervals': {'exempt_leave': [[540, 600]]}})
        else:
            schedule.pending[EID, first] = '当天日报来源已变化'
    read = _reader(monkeypatch, _sources(*approvals), schedule)
    with pytest.raises(SickLeavePayConfigError, match=message):
        await read(first, last)


@pytest.mark.asyncio
async def test_daylight_saving_with_clear_boundaries_uses_local_schedule_minutes(monkeypatch):
    first, last = date(2026, 3, 7), date(2026, 3, 8)
    read = _reader(monkeypatch, _sources(_approval(1, '23:00', '04:00', first=first, last=last)),
        _shifts((first, 'night'), (last, 'rest'), zone='America/New_York'))
    result = await read(first, last)
    assert [(day.scheduled_minutes, day.sick_minutes) for day in result.days] == [(120, 60), (360, 240)]


@pytest.mark.asyncio
async def test_reads_persisted_approval_assignment_and_fresh_daily_snapshot(payroll_transactions):
    case = payroll_transactions
    row, effect, inst = _approval(1, employee_id=case.eid)
    row.pop('id')
    inst.pop('id')
    template_id = version_id = instance_id = leave_id = lock_id = None
    lock_path = '/api/v1/attendance/settings/period-locks'
    try:
        async with case.factory.begin() as db:
            template = await db.scalar(select(FlowTemplate).where(FlowTemplate.business_type == 'leave'))
            if template is None:
                template = FlowTemplate(business_type='leave', name='合成病假工资凭据', status='published')
                db.add(template)
                await db.flush()
                template_id = template.id
            version = await db.scalar(select(FlowTemplateVersion).where(
                FlowTemplateVersion.template_id == template.id).order_by(FlowTemplateVersion.version.desc()).limit(1))
            if version is None:
                version = FlowTemplateVersion(template_id=template.id, version=1, published=True,
                    definition={'nodes': [{'id': 'end', 'type': 'end'}]}, variables=[])
                db.add(version)
                await db.flush()
                version_id = version.id
            approved = FlowInstance(**inst, template_version_id=version.id, applicant_id=case.aid)
            db.add(approved)
            await db.flush()
            instance_id = approved.id
            row['approval_instance_id'] = approved.id
            stored = LeaveRecord(**row)
            db.add(stored)
            await db.flush()
            leave_id = stored.id
            db.add(ApprovalBusinessEffect(**(effect | {'instance_id': approved.id, 'leave_record_id': stored.id})))
        assert (await case.a.post('/api/v1/attendance/calculate', json={'start_date': str(DAY),
            'end_date': str(DAY), 'employee_ids': [case.eid], 'use_schedule': True})).status_code == 200
        async with case.factory.begin() as db:
            await attendance_freshness.lock_sources(db)
            schedule = await db.scalar(select(ShiftSchedule).where(ShiftSchedule.employee_id == case.eid,
                ShiftSchedule.work_date == DAY))
            result = await attendance.load_sick_leave_pay_attendance(db, employee_id=case.eid, start=DAY, end=DAY)
            day, = result.days
            assert (day.scheduled_minutes, day.sick_minutes) == (480, 240)
            proof, = result.basis['days']
            assert proof['leaves'][0]['leave_record_id'] == leave_id
            assert proof['leaves'][0]['approval_instance_id'] == instance_id
            assert proof['schedules'][0]['schedule_id'] == schedule.id
            assert proof['schedules'][0]['input_signature']
        lock_body = {'employee_ids': [case.eid], 'start_date': str(DAY), 'end_date': str(DAY)}
        preview = await case.a.post(lock_path + '/preview', json=lock_body)
        assert preview.status_code == 200, preview.text
        confirmed = await case.a.post(lock_path, json=lock_body | dict(name='病假净分钟核对',
            reason='核对已有病假和考勤结果', preview_token=preview.json()['preview_token']))
        assert confirmed.status_code == 201, confirmed.text
        lock_id = confirmed.json()['id']
        async with case.factory.begin() as db:
            await attendance_freshness.lock_sources(db)
            locked = await attendance.load_sick_leave_pay_attendance(db, employee_id=case.eid, start=DAY, end=DAY)
            daily = await db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == case.eid,
                DailyAttendance.work_date == DAY))
            assert (locked.days[0].scheduled_minutes, locked.days[0].sick_minutes) == (480, 240)
            assert locked.basis['days'][0]['schedules'][0]['closing_digest'] == daily.closing_basis['digest']
            assert locked.days[0].attendance_ref != day.attendance_ref
        async with case.factory.begin() as db:
            await attendance_freshness.lock_sources(db)
            assert await attendance.load_sick_leave_pay_attendance(db, employee_id=case.eid, start=DAY, end=DAY) == locked
    finally:
        async with case.factory.begin() as db:
            if lock_id is not None:
                await db.execute(delete(AttendanceLockEvent).where(AttendanceLockEvent.lock_id == lock_id))
                await db.execute(delete(AttendanceLock).where(AttendanceLock.id == lock_id))
            if instance_id is not None:
                await db.execute(delete(ApprovalBusinessEffect).where(ApprovalBusinessEffect.instance_id == instance_id))
            if leave_id is not None:
                await db.execute(delete(LeaveRecord).where(LeaveRecord.id == leave_id))
            if instance_id is not None:
                await db.execute(delete(FlowInstance).where(FlowInstance.id == instance_id))
            if version_id is not None:
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == version_id))
            if template_id is not None:
                await db.execute(delete(FlowTemplate).where(FlowTemplate.id == template_id))
