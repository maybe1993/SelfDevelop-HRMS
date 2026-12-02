"""员工收件、正式培训报名及应用定时检查，使用独立数据库和实际登录账号。"""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.models.employee_reminder import EmployeeReminder
from app.models.training import TrainingEnrollment, TrainingPlan
from app.services.employee_reminders import add_employee_reminder
from app.services.training_reminders import check_training_reminders
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import login_role, training_writer
from tests.training_approval_fixtures import training_flow_case
from tests.test_training_approval_flow import act, create

URL = '/api/v1/my/reminders'


async def start_day(s, plan):
    async with s.factory() as db:
        return (await db.get(TrainingPlan, plan)).training_date


async def deliver(s, day):
    async with s.factory.begin() as db:
        return await check_training_reminders(db, today=day)


async def inbox(client):
    reply = await client.get(URL)
    assert reply.status_code == 200, reply.text
    return reply.json()['rows']


@pytest.mark.asyncio
async def test_enrolled_person_gets_two_reminders_and_only_reads_own(training_writer):
    s = training_writer
    day = await start_day(s, s.plan)
    assert await deliver(s, day - timedelta(days=2)) == 0
    previous = day - timedelta(days=1)
    assert sum(await asyncio.gather(deliver(s, previous), deliver(s, previous))) == 2
    assert await deliver(s, previous) == 0
    first, = await inbox(s.worker)
    assert first['kind'] == 'training' and first['remind_on'] == previous.isoformat()
    assert '明天' in first['message'] and day.isoformat() in first['message']
    assert 'source_key' not in first and first['read_at'] is None
    seen = (await s.worker.post(f"{URL}/{first['id']}/read")).json()['read_at']
    assert seen and (await s.worker.post(f"{URL}/{first['id']}/read")).json()['read_at'] == seen
    assert await deliver(s, day) == 2
    second, old = await inbox(s.worker)
    assert old == {**first, 'read_at': seen}
    assert second['read_at'] is None and '今天' in second['message']
    async with s.factory() as db:
        other_id = await db.scalar(select(EmployeeReminder.id).where(EmployeeReminder.employee_id == s.people[2]))
    assert (await s.worker.post(f'{URL}/{other_id}/read')).status_code == 404
    assert await deliver(s, day + timedelta(days=1)) == 0
    no_portal = await login_role(s, ['training:read'])
    assert (await no_portal.get(URL)).status_code == 403
    assert (await no_portal.post(f"{URL}/{first['id']}/read")).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize('cancel_plan', [True, False], ids=['cancel-plan', 'cancel-enrollment'])
async def test_cancelled_plan_or_registration_skips_later_round(training_writer, cancel_plan):
    s = training_writer
    day = await start_day(s, s.plan)
    assert await deliver(s, day - timedelta(days=1)) == 2
    history, = await inbox(s.worker)
    if cancel_plan:
        cancelled = await s.admin.delete(f'/api/v1/training/plans/{s.plan}')
        assert cancelled.status_code == 200, cancelled.text
        async with s.factory() as db:
            assert (await db.get(TrainingPlan, s.plan)).status == 'cancelled'
        assert await deliver(s, day) == 0
    else:
        async with s.factory.begin() as db:
            await db.execute(delete(TrainingEnrollment).where(TrainingEnrollment.id == s.entry))
        assert await deliver(s, day) == 1
    assert await inbox(s.worker) == [history]


@pytest.mark.asyncio
async def test_only_approved_training_reaches_successful_applicant(training_flow_case):
    s = training_flow_case
    made, _ = await create(s)
    day = await start_day(s, s.tf_plans[0])
    await deliver(s, day - timedelta(days=1))
    assert await inbox(s.tf_worker) == []
    approved = await act(s, made.json()['instance_id'])
    assert approved.status_code == 200 and approved.json()['status'] == 'approved'
    await deliver(s, day - timedelta(days=1))
    only, = await inbox(s.tf_worker)
    assert '培训审批流程合成计划0' in only['message'] and '明天' in only['message']
    assert await inbox(s.tf_reviewer) == []


@pytest.mark.asyncio
async def test_failed_transaction_retries_and_training_date_changes_preserve_history(training_writer):
    s = training_writer
    day = await start_day(s, s.plan)
    async with s.factory() as db:
        assert await check_training_reminders(db, today=day) == 2
        await db.rollback()
    assert await inbox(s.worker) == []
    assert await deliver(s, day) == 2
    async with s.factory.begin() as db:
        plan = await db.get(TrainingPlan, s.plan)
        plan.training_date = day + timedelta(days=5)
    assert await deliver(s, day + timedelta(days=4)) == 2
    current, old = await inbox(s.worker)
    assert day.isoformat() in old['message'] and (day + timedelta(days=5)).isoformat() in current['message']


@pytest.mark.asyncio
async def test_shared_inbox_paginates_and_retains_first_message(training_writer):
    s = training_writer
    day = await start_day(s, s.plan)
    async with s.factory.begin() as db:
        for offset in range(51):
            work_day = day - timedelta(days=offset)
            assert await add_employee_reminder(db, employee_id=s.people[0], kind='missing_punch',
                source_key=work_day.isoformat(), remind_on=day, message=f'请核对{work_day}的打卡。')
        assert not await add_employee_reminder(db, employee_id=s.people[0], kind='missing_punch',
            source_key=day.isoformat(), remind_on=day + timedelta(days=1), message='重复内容')
    first = (await s.worker.get(URL)).json()
    assert len(first['rows']) == 50 and first['next_before_id'] == first['rows'][-1]['id']
    last = (await s.worker.get(URL, params={'before_id': first['next_before_id']})).json()
    item, = last['rows']
    assert last['next_before_id'] is None and item['message'] == f'请核对{day}的打卡。'
    assert item['kind'] == 'missing_punch' and item['remind_on'] == day.isoformat()


@pytest.mark.asyncio
async def test_app_clock_delivers_on_start_and_does_not_resend_on_restart(training_writer, monkeypatch):
    from app.main import app
    from app.services import personnel_effect_clock, training_reminders

    s = training_writer
    day = await start_day(s, s.plan)
    monkeypatch.setattr(personnel_effect_clock, 'get_sessionmaker', lambda: s.factory)
    monkeypatch.setattr(training_reminders, 'shanghai_today', lambda: day)
    original = training_reminders.process_due_training_reminders
    for expected in (2, 0):
        finished = asyncio.Event()
        counts = []

        async def observe(factory):
            counts.append(await original(factory))
            finished.set()

        monkeypatch.setattr(training_reminders, 'process_due_training_reminders', observe)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(finished.wait(), 60)
        assert counts == [expected]
    only, = await inbox(s.worker)
    assert '今天' in only['message']


@pytest.mark.asyncio
async def test_two_app_processes_deliver_one_copy_per_employee(training_writer):
    import sys

    s = training_writer
    day = await start_day(s, s.plan)
    workers = []
    try:
        async with asyncio.timeout(90):
            for _ in range(2):
                workers.append(await asyncio.create_subprocess_exec(
                    sys.executable, '-m', 'tests.diagnostics.training_reminder_worker', day.isoformat(),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE))
            assert workers[0].pid != workers[1].pid
            assert await asyncio.gather(*(p.stdout.readline() for p in workers)) == [b'ready\n', b'ready\n']
            outputs = await asyncio.gather(*(p.communicate(b'start\n') for p in workers))
            assert all(p.returncode == 0 for p in workers)
            assert sum(int(out) for out, _ in outputs) == 2
    finally:
        for proc in workers:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    async with s.factory() as db:
        recipients = (await db.scalars(select(EmployeeReminder.employee_id).where(
            EmployeeReminder.employee_id.in_(s.people)))).all()
    assert sorted(recipients) == sorted([s.people[0], s.people[2]])
