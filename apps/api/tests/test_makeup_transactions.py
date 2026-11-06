"""补卡并发与数据库回滚，仅运行于隔离 PostgreSQL。"""
import asyncio
from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.models.approval import FlowActionLog, FlowCC, FlowInstance, FlowNodeInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import AttendanceImportBatch, AttendanceShift, MakeupRule, PunchRecord, ShiftSchedule
from app.models.day_policy import AttendanceDayEvent, AttendanceDayPlan, AttendanceDayVersion
from app.models.system import User
from app.services import makeup_completion
from app.services.day_policy_rules import DEFAULTS
from tests.test_hs02_sessions import accounts
from tests.test_overtime_transactions import observe_wait
from tests.test_request_contract import concurrent_requests

DAY = date(2026, 11, 2)
BASE = '/api/v1/attendance/settings/day-policies'


@pytest_asyncio.fixture
async def makeup_transaction(concurrent_requests):
    s = concurrent_requests
    name = '补卡事务-' + str(uuid4())
    async with s.factory() as db:
        user = await db.get(User, s.uid)
        eid = user.employee_id
        template = FlowTemplate(business_type='makeup', name=name, status='published')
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
        shift = await db.scalar(select(AttendanceShift).join(ShiftSchedule).where(
            ShiftSchedule.employee_id == eid, ShiftSchedule.work_date == DAY))
        shift.start_minute, shift.end_minute = 1320, 360
        shift.end_day_offset = 1
        shift.break_start_minute, shift.break_end_minute = 180, 210
        db.add(MakeupRule(name=name, scope_type='employee', scope_values=f'[{eid}]',
                          allow_both_punches=True, allow_punch_correction=True))
        await db.commit()
        tid, vid = template.id, version.id

    employee, employee_login = await s.login()
    admin, admin_login = await s.login(is_admin=True)
    other_admin, second_login = await s.login(is_admin=True)
    assert employee_login.status_code == admin_login.status_code == second_login.status_code == 200
    try:
        saved = await admin.post(BASE, json=dict(DEFAULTS, name=name, scenario='makeup',
            method='schedule_day', scope_type='employee', scope_values=[eid],
            effective_from=str(DAY), effective_to=str(DAY)))
        assert saved.status_code == 201, saved.text
        policy = saved.json()
        enabled = await admin.post(f"{BASE}/{policy['id']}/enabled", json={
            'expected_digest': policy['digest'], 'expected_event_id': policy['event_id']})
        assert enabled.status_code == 200, enabled.text

        async def submit(detail):
            r = await employee.post('/api/v1/my/requests', json={'request_type': 'makeup',
                'title': name, 'request_id': str(uuid4()), 'detail': detail})
            assert r.status_code == 201 and r.json()['status'] == 'pending', r.text
            iid = r.json()['instance_id']
            async with s.factory() as db:
                nid = await db.scalar(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id == iid))
            return iid, nid

        s.submit_makeup = submit
        s.makeup_admin, s.other_admin = admin, other_admin
        s.eid, s.makeup_name = eid, name
        yield s
    finally:
        async with s.factory() as db:
            ids = select(FlowInstance.id).where(FlowInstance.template_version_id == vid)
            for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(ids)))
            await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id == vid))
            await db.execute(delete(PunchRecord).where(PunchRecord.employee_id == eid))
            await db.execute(delete(AttendanceImportBatch).where(AttendanceImportBatch.batch_no == name))
            await db.execute(delete(MakeupRule).where(MakeupRule.name == name))
            plans = (await db.scalars(select(AttendanceDayVersion.plan_id).where(
                AttendanceDayVersion.snapshot['name'].as_string() == name))).all()
            versions = select(AttendanceDayVersion.id).where(AttendanceDayVersion.plan_id.in_(plans))
            await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id.in_(versions)))
            await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.plan_id.in_(plans)))
            await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id.in_(plans)))
            template = await db.get(FlowTemplate, tid)
            template.current_version_id = None
            await db.flush()
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.id == vid))
            await db.delete(template)
            await db.commit()


async def approve(client, node_id):
    return await client.post(f'/api/v1/my/todo/{node_id}/act', json={'action': 'approve'})


async def assert_pending(db, instance_id, node_id):
    instance = await db.get(FlowInstance, instance_id)
    node = await db.get(FlowNodeInstance, node_id)
    assert instance.status == node.status == 'pending'
    assert instance.action_count == 0 and '_makeup_result' not in instance.form_snapshot
    assert await db.scalar(select(FlowActionLog.id).where(
        FlowActionLog.instance_id == instance_id, FlowActionLog.action == 'approve')) is None


@pytest.mark.asyncio
async def test_parallel_correction_applies_only_one(makeup_transaction, monkeypatch):
    s = makeup_transaction
    async with s.factory() as db:
        batch = AttendanceImportBatch(batch_no=s.makeup_name, source_system='synthetic-device',
                                      authenticated_device=True)
        db.add(batch)
        await db.flush()
        original = PunchRecord(employee_id=s.eid, work_date=DAY, punch_type='punch_in', punch_minute=1350,
            source_system=batch.source_system, external_id=s.makeup_name, content_hash='a' * 64,
            import_batch_id=batch.id)
        db.add(original)
        await db.commit()
        original_id = original.id

    detail = {'work_date': str(DAY), 'date': str(DAY), 'time': '22:00',
              'punch_type': 'punch_in', 'correct_existing': True, 'note': '隔离原卡时刻核对'}
    iid1, nid1 = await s.submit_makeup(detail)
    iid2, nid2 = await s.submit_makeup(dict(detail, time='22:05'))
    entered, release = asyncio.Event(), asyncio.Event()
    complete = makeup_completion.complete_makeup
    holder_pid = None

    async def pause_after_write(db, inst):
        nonlocal holder_pid
        result = await complete(db, inst)
        if inst.id == iid1:
            holder_pid = await db.scalar(text('SELECT pg_backend_pid()'))
            entered.set()
            await release.wait()
        return result

    monkeypatch.setattr(makeup_completion, 'complete_makeup', pause_after_write)
    first = asyncio.create_task(approve(s.makeup_admin, nid1))
    second = None
    try:
        await asyncio.wait_for(entered.wait(), 10)
        second = asyncio.create_task(approve(s.other_admin, nid2))
        await observe_wait(s, holder_pid)
    finally:
        release.set()
        responses = await asyncio.wait_for(asyncio.gather(
            *(task for task in (first, second) if task is not None), return_exceptions=True), 15)
    accepted, denied = responses
    assert accepted.status_code == 200 and denied.status_code == 409, [r.text for r in responses]
    async with s.factory() as db:
        original = await db.get(PunchRecord, original_id)
        corrected = (await db.scalars(select(PunchRecord).where(
            PunchRecord.employee_id == s.eid, PunchRecord.source_system == makeup_completion.SOURCE))).one()
        assert (original.punch_minute, original.replacement_punch_id, corrected.punch_minute) == (1350, corrected.id, 1320)
        assert (await db.get(FlowInstance, iid1)).form_snapshot['_makeup_result']['punch_id'] == corrected.id
        await assert_pending(db, iid2, nid2)


@pytest.mark.asyncio
async def test_second_punch_constraint_failure_rolls_back_and_retries(makeup_transaction):
    s = makeup_transaction
    iid, nid = await s.submit_makeup({'work_date': str(DAY), 'date': str(DAY), 'time': '22:00',
        'punch_type': 'punch_in', 'out_date': '2026-11-03', 'out_time': '06:00'})
    constraint = 'test_reject_second_makeup_card'
    async with s.factory() as db:
        await db.execute(text(f"ALTER TABLE punch_record ADD CONSTRAINT {constraint} "
            f"CHECK (employee_id <> {int(s.eid)} OR source_system <> 'makeup_approval' OR punch_type <> 'punch_out')"))
        await db.commit()
    try:
        with pytest.raises(IntegrityError, match=constraint):
            await approve(s.makeup_admin, nid)
        async with s.factory() as db:
            await assert_pending(db, iid, nid)
            assert await db.scalar(select(PunchRecord.id).where(PunchRecord.employee_id == s.eid)) is None
    finally:
        async with s.factory() as db:
            await db.execute(text(f'ALTER TABLE punch_record DROP CONSTRAINT {constraint}'))
            await db.commit()
    accepted = await approve(s.other_admin, nid)
    assert accepted.status_code == 200 and accepted.json()['status'] == 'approved', accepted.text
    async with s.factory() as db:
        cards = (await db.scalars(select(PunchRecord).where(
            PunchRecord.employee_id == s.eid).order_by(PunchRecord.punch_minute))).all()
        assert [(p.work_date, p.punch_minute) for p in cards] == [(DAY, 1320), (DAY, 1800)]
        result = (await db.get(FlowInstance, iid)).form_snapshot['_makeup_result']
        assert result == {'punch_id': cards[0].id, 'out_punch_id': cards[1].id}
