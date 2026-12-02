"""在服务器上由真实员工提交培训申请，逐步核对条件、并行办理与最终报名。"""
import pytest
from sqlalchemy import select

from app.models.approval import FlowInstance, FlowNodeInstance
from app.services.approval_canvas_runtime import previous_approval_groups
from app.services.approval_template import validate_definition
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer
from tests.test_training_approval_flow import assert_approved, body, create
from tests.training_approval_fixtures import (
    definition, flow_state, protected_state, publish_definition, same, training_flow_case,
)


def review(key, reviewer):
    return {'id': key, 'name': '审批-' + key, 'type': 'approval',
            'approver_rule': {'type': 'specified_user', 'user_ids': [reviewer]}}


def condition(key, cases, *, parallel=False, fallback=()):
    return {'id': key, 'name': '条件-' + key, 'type': 'condition',
            'branches': {'cases': [{'expr': expr, 'targets': targets} for expr, targets in cases],
                         'else': list(fallback), 'parallel': parallel}}


def canvas(*nodes):
    return {'nodes': list(nodes), 'config': {'routing_version': 2, 'auto_pass_same_person': False,
                                              'auto_pass_approved': True}}


def end(key):
    return {'id': key, 'name': '结束', 'type': 'end'}


async def pending(s, iid, *expected):
    async with s.factory() as db:
        rows = (await db.scalars(select(FlowNodeInstance).where(
            FlowNodeInstance.instance_id == iid, FlowNodeInstance.status == 'pending'))).all()
    assert sorted(n.node_key for n in rows) == sorted(expected)
    return {row.node_key: row.id for row in rows}


async def approve(s, node_id):
    response = await s.tf_reviewer.post(f'/api/v1/my/todo/{node_id}/act', json={'action': 'approve'})
    assert response.status_code == 200, response.text
    return response.json()['status']


@pytest.mark.asyncio
async def test_nested_parallel_review_joins_once_with_only_the_actual_steps(training_flow_case):
    s = training_flow_case
    original = await protected_state(s)
    outer = condition('outer', [('true', ['a', 'inner', 'after_inner']), ('true', ['b']),
                                ('false', ['never'])], parallel=True, fallback=['fallback'])
    inner = condition('inner', [('true', ['c', 'stop', 'past_end']), ('true', ['never_inner'])])
    keys = ['a', 'b', 'after_inner', 'c', 'never', 'fallback', 'past_end', 'never_inner', 'join']
    value = canvas(outer, inner, end('stop'), *[review(k, s.tf_reviewer_id) for k in keys], end('end'))
    await publish_definition(s, value)
    created, _ = await create(s)
    iid = created.json()['instance_id']
    first = await pending(s, iid, 'a', 'b')
    assert await approve(s, first['b']) == 'pending'
    await pending(s, iid, 'a')
    assert await approve(s, first['a']) == 'pending'
    middle = await pending(s, iid, 'c')
    assert await approve(s, middle['c']) == 'pending'
    later = await pending(s, iid, 'after_inner')
    assert await approve(s, later['after_inner']) == 'pending'
    last = await pending(s, iid, 'join')
    async with s.factory() as db:
        inst = await db.get(FlowInstance, iid)
        groups = await previous_approval_groups(db, inst, await db.get(FlowNodeInstance, last['join']), value)
        assert sorted([n.node_key for n in group] for group in groups) == [['after_inner'], ['b']]
    assert await approve(s, last['join']) == 'approved'
    await pending(s, iid)
    state = await assert_approved(s, iid, s.tf_plans[0])
    assert sorted(n['node_key'] for n in state['flow_node_instance'].values() if n['instance_id'] == iid) == [
        'a', 'after_inner', 'b', 'c', 'join']
    same(await protected_state(s), original)


@pytest.mark.asyncio
@pytest.mark.parametrize('expr,expects_fallback', [('true', False), ('false', True)])
async def test_empty_selected_branch_and_fallback(training_flow_case, expr, expects_fallback):
    s = training_flow_case
    value = canvas(condition('branch', [(expr, [])], fallback=['other']),
                   review('other', s.tf_reviewer_id), review('main', s.tf_reviewer_id), end('end'))
    await publish_definition(s, value)
    created, _ = await create(s)
    iid = created.json()['instance_id']
    if expects_fallback:
        first = await pending(s, iid, 'other')
        assert await approve(s, first['other']) == 'pending'
    common = await pending(s, iid, 'main')
    assert await approve(s, common['main']) == 'approved'
    await assert_approved(s, iid, s.tf_plans[0])


@pytest.mark.asyncio
async def test_unavailable_condition_does_not_submit_or_reserve(training_flow_case):
    s = training_flow_case
    await publish_definition(s, canvas(condition('check', [('missing_hours > 0', ['a'])]),
                                      review('a', s.tf_reviewer_id), end('end')))
    before = await flow_state(s)
    reply = await s.tf_worker.post('/api/v1/my/requests', json=body(s))
    assert reply.status_code == 404 and '无法判断' in reply.text
    same(await flow_state(s), before)


@pytest.mark.asyncio
async def test_current_legacy_training_is_unchanged_when_new_canvas_is_published(training_flow_case):
    s = training_flow_case
    await publish_definition(s, definition(s.tf_reviewer_id))
    old, _ = await create(s)
    iid = old.json()['instance_id']
    await publish_definition(s, canvas(review('new', s.tf_reviewer_id), end('end')))
    old_task = await pending(s, iid, 'review')
    assert await approve(s, old_task['review']) == 'approved'
    state = await assert_approved(s, iid, s.tf_plans[0])
    assert state['flow_instance'][iid]['canvas_progress'] is None


@pytest.mark.parametrize('nodes,notice', [
    ([condition('a', [('true', ['x'])], fallback=['x']), review('x', 1)], '重复使用'),
    ([condition('a', [('true', ['b'])]), condition('b', [('true', ['a'])])], '循环'),
    ([condition('a', [('true', ['missing'])])], '不存在'),
])
def test_invalid_canvas_explains_shared_steps_cycles_and_missing_steps(nodes, notice):
    assert any(notice in item for item in validate_definition(canvas(*nodes)))


@pytest.mark.asyncio
@pytest.mark.parametrize('mode,manual', [('any', False), ('all', True), ('count', True)])
async def test_applicant_auto_vote_counts_only_for_current_step(training_flow_case, mode, manual):
    s = training_flow_case
    step = review('group', s.tf_reviewer_id)
    step.update(need_all_or=mode, min_approvals=2 if mode == 'count' else 1)
    step['approver_rule']['user_ids'].append(s.uid)
    value = canvas(step, end('end'))
    value['config']['auto_pass_same_person'] = True
    await publish_definition(s, value)
    created, _ = await create(s)
    iid = created.json()['instance_id']
    if manual:
        tasks = await pending(s, iid, 'group')
        assert await approve(s, tasks['group']) == 'approved'
    else:
        assert created.json()['status'] == 'approved'
        await pending(s, iid)
    await assert_approved(s, iid, s.tf_plans[0])


@pytest.mark.asyncio
async def test_old_template_cannot_save_shared_targets_as_a_new_canvas(training_flow_case):
    s = training_flow_case
    path = f'/api/v1/flow/templates/{s.tf_template}'
    before = (await s.admin.get(path)).json()
    shared = canvas(condition('split', [('true', ['one'])], fallback=['one']),
                    review('one', s.tf_reviewer_id), end('end'))
    response = await s.admin.put(path, json={'definition': shared})
    assert response.status_code == 404 and '放到分支汇合后' in response.text
    assert (await s.admin.get(path)).json() == before


@pytest.mark.asyncio
async def test_two_approvers_finishing_together_open_one_shared_step(training_flow_case):
    import asyncio
    s = training_flow_case
    value = canvas(condition('split', [('true', ['first']), ('true', ['second'])], parallel=True),
                   review('first', s.tf_reviewer_id), review('second', s.aid),
                   review('joined', s.tf_reviewer_id), end('end'))
    await publish_definition(s, value)
    created, _ = await create(s)
    iid = created.json()['instance_id']
    tasks = await pending(s, iid, 'first', 'second')
    replies = await asyncio.gather(*[
        client.post(f'/api/v1/my/todo/{tasks[key]}/act', json={'action': 'approve'})
        for client, key in [(s.tf_reviewer, 'first'), (s.admin, 'second')]
    ])
    assert all(r.status_code == 200 and r.json()['status'] == 'pending' for r in replies)
    common = await pending(s, iid, 'joined')
    assert await approve(s, common['joined']) == 'approved'
    state = await assert_approved(s, iid, s.tf_plans[0])
    assert len([r for r in state['flow_node_instance'].values() if r['instance_id'] == iid]) == 3
