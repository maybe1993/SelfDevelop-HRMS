"""用正常账号核对超时提醒与真实待办流转。"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.models.approval import FlowInstance, FlowNodeInstance
from app.services.approval_due_reminders import check_due_flow_reminders, process_due_flow_reminders
from tests.rbac_client import patch_role
from tests.test_approval_admin_handling import admin_action
from tests.test_canvas_approval_rework import apply, check_held, flow, pending, step, vote
from tests.test_flow_inbox import INBOX, detail, inbox
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import flow_state, publish_definition, training_flow_case

POLICY = {'after_minutes': 17, 'interval_minutes': 3, 'max_count': 2}


def approval(key, *people, **kwargs):
    return {**step(key, *people, **kwargs), 'due_reminder': POLICY.copy()}


async def scan(s, now):
    async with s.factory.begin() as db:
        return await check_due_flow_reminders(db, now=now)


async def due_at(s, task_id):
    async with s.factory() as db:
        task = await db.get(FlowNodeInstance, task_id)
        assert task.due_reminder == POLICY and task.due_reminder_at is not None
        return task.due_reminder_at


async def assert_rows(client, count):
    rows = await inbox(client)
    assert len(rows) == count and all(row['kind'] == 'approval_due' for row in rows)
    return rows


@pytest.mark.asyncio
async def test_due_time_interval_limit_idempotency_and_frozen_version(training_flow_case):
    s = training_flow_case
    iid = await apply(s, flow(approval('审批一', s.tf_reviewer_id)))
    task = (await pending(s, iid))['审批一', s.tf_reviewer_id]
    due = await due_at(s, task)
    async with s.factory() as db:
        original = await db.get(FlowNodeInstance, task)
        assert abs(due - original.created_at - timedelta(minutes=17)) < timedelta(seconds=10)
    other = {**approval('审批一', s.tf_reviewer_id), 'due_reminder': {**POLICY, 'interval_minutes': 90}}
    await publish_definition(s, flow(other))
    initial = await flow_state(s)
    assert await scan(s, due-timedelta(microseconds=1)) == 0
    assert sorted(await asyncio.gather(scan(s, due), scan(s, due))) == [0, 1]
    first, = await assert_rows(s.tf_reviewer, 1)
    seen = await detail(s.tf_reviewer, first['id'])
    assert seen['pending'] is True and seen['fields'] == []
    assert (await s.tf_worker.get(f'{INBOX}/{first["id"]}')).status_code == 404
    assert (await s.admin.get(f'{INBOX}/{first["id"]}')).status_code == 404
    assert (await s.tf_worker.post(f'{INBOX}/{first["id"]}/read')).status_code == 404
    assert (await s.tf_reviewer.post(f'{INBOX}/{first["id"]}/read')).json() == {'is_read': True}
    repeated = due + timedelta(minutes=3)
    assert await scan(s, repeated-timedelta(seconds=1)) == 0
    changed = await patch_role(s.admin, s.tf_reviewer_role, {'permission_codes': ['flow:read', 'flow:write']})
    assert changed.status_code == 200, changed.text
    await s.tf_relogin()
    assert await scan(s, repeated) == 0
    assert (await s.tf_reviewer.get(INBOX)).status_code == 403
    changed = await patch_role(s.admin, s.tf_reviewer_role, {'permission_codes': ['portal:access', 'flow:read', 'flow:write']})
    assert changed.status_code == 200, changed.text
    await s.tf_relogin()
    assert await scan(s, repeated) == 1
    assert await scan(s, repeated+timedelta(days=7)) == 0
    records = await assert_rows(s.tf_reviewer, 2)
    assert records[0]['id'] != first['id'] and records[1]['is_read'] is True
    state = await flow_state(s)
    assert state['flow_instance'] == initial['flow_instance']
    assert state['flow_action_log'] == initial['flow_action_log']
    assert state['training_enrollment'] == initial['training_enrollment']
    await check_held(s, iid)
    await vote(s, iid, '审批一', s.tf_reviewer_id, 'approve', 'approved')
    assert (await detail(s.tf_reviewer, records[0]['id']))['pending'] is False


@pytest.mark.parametrize('action', ['transfer', 'add_before', 'add_after'])
@pytest.mark.asyncio
async def test_replaced_task_stops_and_only_actual_signature_recipient_is_notified(training_flow_case, action):
    s = training_flow_case
    iid = await apply(s, flow(approval('当前', s.tf_reviewer_id)))
    old = (await pending(s, iid))['当前', s.tf_reviewer_id]
    old_due = await due_at(s, old)
    assert await scan(s, old_due) == 1
    prior, = await assert_rows(s.tf_reviewer, 1)
    response = await admin_action(s, iid, old, action, target=s.aid)
    assert response.status_code == 200, response.text
    active = s.tf_reviewer_id if action == 'add_after' else s.aid
    current = (await pending(s, iid))['当前', active]
    assert current != old
    assert (await detail(s.tf_reviewer, prior['id']))['pending'] is False
    assert await scan(s, await due_at(s, current)) == 1
    await assert_rows(s.admin, 0 if action == 'add_after' else 1)
    await assert_rows(s.tf_reviewer, 2 if action == 'add_after' else 1)
    if action != 'transfer':
        await vote(s, iid, '当前', active, 'approve', 'pending')
        following_actor = s.aid if active == s.tf_reviewer_id else s.tf_reviewer_id
        following = (await pending(s, iid))['当前', following_actor]
        assert await scan(s, await due_at(s, following)) == 1
        await assert_rows(s.admin, 1)
        await assert_rows(s.tf_reviewer, 2)
        active = following_actor
    finished = await vote(s, iid, '当前', active, 'approve', 'approved')
    assert await scan(s, old_due+timedelta(days=7)) == 0
    async with s.factory() as db:
        state = await db.get(FlowNodeInstance, finished)
        assert state.approved_count == 1


@pytest.mark.asyncio
async def test_return_and_human_termination_stop_earlier_waits(training_flow_case):
    s = training_flow_case
    iid = await apply(s, flow(approval('初审', s.tf_reviewer_id), approval('终审', s.aid)))
    initial = (await pending(s, iid))['初审', s.tf_reviewer_id]
    await vote(s, iid, '初审', s.tf_reviewer_id, 'approve', 'pending')
    final = (await pending(s, iid))['终审', s.aid]
    assert await scan(s, await due_at(s, final)) == 1
    old, = await assert_rows(s.admin, 1)
    returned = await admin_action(s, iid, final, 'return')
    assert returned.status_code == 200 and returned.json()['status'] == 'pending', returned.text
    reopened = (await pending(s, iid))['初审', s.tf_reviewer_id]
    assert reopened != initial
    assert await scan(s, await due_at(s, reopened)) == 1
    await assert_rows(s.tf_reviewer, 1)
    await assert_rows(s.admin, 1)
    assert (await detail(s.admin, old['id']))['pending'] is False
    await vote(s, iid, '初审', s.tf_reviewer_id, 'approve', 'pending')
    last = (await pending(s, iid))['终审', s.aid]
    assert last != final
    assert await scan(s, await due_at(s, last)) == 1
    await vote(s, iid, '终审', s.aid, 'approve', 'approved')
    assert await scan(s, datetime.now(timezone.utc)+timedelta(days=7)) == 0
    async with s.factory() as db:
        assert (await db.get(FlowInstance, iid)).status == 'approved'


@pytest.mark.asyncio
async def test_runtime_job_skips_unconfigured_version_and_uses_current_task(training_flow_case):
    s = training_flow_case
    original = await apply(s, flow(step('原无提醒', s.tf_reviewer_id)))
    current = await apply(s, flow(approval('有提醒', s.tf_reviewer_id)), plan=s.tf_plans[1])
    original_task = (await pending(s, original))['原无提醒', s.tf_reviewer_id]
    task = (await pending(s, current))['有提醒', s.tf_reviewer_id]
    async with s.factory.begin() as db:
        old = await db.get(FlowNodeInstance, original_task)
        active = await db.get(FlowNodeInstance, task)
        assert old.due_reminder_at is None and active.due_reminder_at is not None
        active.due_reminder_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert await process_due_flow_reminders(s.factory) == 1
    assert await process_due_flow_reminders(s.factory) == 0
    await assert_rows(s.tf_reviewer, 1)
    await check_held(s, original)
    await check_held(s, current)


@pytest.mark.asyncio
async def test_application_lifespan_sends_due_notification_to_normal_account(training_flow_case):
    from app.main import app

    s = training_flow_case
    iid = await apply(s, flow(approval('到期审批', s.tf_reviewer_id)))
    task = (await pending(s, iid))['到期审批', s.tf_reviewer_id]
    async with s.factory.begin() as db:
        active = await db.get(FlowNodeInstance, task)
        assert active.due_reminder_at is not None
        active.due_reminder_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(45):
            while not (rows := await inbox(s.tf_reviewer)):
                await asyncio.sleep(0.25)
        assert len(rows) == 1 and rows[0]['kind'] == 'approval_due'
        assert (await detail(s.tf_reviewer, rows[0]['id']))['pending'] is True
    await check_held(s, iid)
    assert (await pending(s, iid))['到期审批', s.tf_reviewer_id] == task


@pytest.mark.asyncio
async def test_due_queue_prioritizes_oldest_due_time_when_one_batch_is_full(training_flow_case):
    s = training_flow_case
    early = await apply(s, flow(approval('早提交', s.tf_reviewer_id)))
    later = await apply(s, flow(approval('晚提交', s.tf_reviewer_id)), plan=s.tf_plans[1])
    early_id = (await pending(s, early))['早提交', s.tf_reviewer_id]
    later_id = (await pending(s, later))['晚提交', s.tf_reviewer_id]
    now = datetime.now(timezone.utc)
    async with s.factory.begin() as db:
        (await db.get(FlowNodeInstance, early_id)).due_reminder_at = now-timedelta(minutes=1)
        (await db.get(FlowNodeInstance, later_id)).due_reminder_at = now-timedelta(minutes=2)
    async with s.factory.begin() as db:
        assert await check_due_flow_reminders(db, now=now, limit=1) == 1
    async with s.factory() as db:
        assert (await db.get(FlowNodeInstance, early_id)).due_reminders_sent == 0
        assert (await db.get(FlowNodeInstance, later_id)).due_reminders_sent == 1


@pytest.mark.asyncio
async def test_save_rejects_bad_and_non_approval_reminder_configuration(training_flow_case):
    s = training_flow_case
    path = f'/api/v1/flow/templates/{s.tf_template}'
    for value in ({**POLICY, 'after_minutes': True}, {**POLICY, 'max_count': 0}, {'after_minutes': 8},
                  {**POLICY, 'automatic_result': 'approved'}):
        invalid = {**approval('错误配置', s.tf_reviewer_id), 'due_reminder': value}
        response = await s.admin.put(path, json={'definition': flow(invalid)})
        assert response.status_code == 404 and '超时提醒' in response.text
    response = await s.admin.put(path, json={'definition': flow({'id': '结束', 'type':'notify',
        'name':'错误步骤', 'approver_rule': {'type':'specified_user', 'user_ids':[s.tf_reviewer_id]},
        'due_reminder': POLICY})})
    assert response.status_code == 404 and '只有审批节点' in response.text
