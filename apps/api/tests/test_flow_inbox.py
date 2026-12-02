"""员工中心按实际分支送达，抄送按发送内容、人员范围和步骤设置展示。"""
import pytest

from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import publish_definition, training_flow_case
from tests.test_approval_canvas_runtime import approve, canvas, condition, end, pending, review
from tests.test_training_approval_flow import act, create
from app.services.approval_template import validate_definition

INBOX = '/api/v1/my/flow-inbox'


def send(key, kind, who, *, fields=None):
    node = {'id': key, 'type': kind, 'name': key, 'approver_rule': {'type': 'specified_user', 'user_ids': [who]}}
    if fields is not None:
        node['field_access'] = {f: {'mode': 'readonly', 'required': False} for f in fields}
    return node


async def inbox(client):
    response = await client.get(INBOX)
    assert response.status_code == 200, response.text
    return response.json()['rows']


async def detail(client, rid):
    response = await client.get(f'{INBOX}/{rid}')
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_parallel_receipt_and_reminder_follow_actual_join(training_flow_case):
    s = training_flow_case
    uid = s.tf_reviewer_id
    value = canvas(condition('split', [('true', ['a', 'n']), ('true', ['b']), ('false', ['skip'])], parallel=True),
                   review('a', uid), review('b', uid), send('n', 'notify', uid), send('skip', 'notify', uid),
                   send('joined', 'cc_or', uid, fields=['note']), end('end'))
    await publish_definition(s, value)
    made, payload = await create(s)
    iid = made.json()['instance_id']
    duplicate, _ = await create(s, request=payload)
    assert duplicate.json()['idempotent']
    waits = await pending(s, iid, 'a', 'b')
    assert await inbox(s.tf_reviewer) == []
    assert await approve(s, waits['a']) == 'pending'
    row, = await inbox(s.tf_reviewer)
    assert row['kind'] == 'notice' and 'fields' not in row and not row['is_read']
    assert (await detail(s.tf_reviewer, row['id']))['fields'] == []
    assert await approve(s, waits['b']) == 'approved'
    copy, reminder = await inbox(s.tf_reviewer)
    assert copy['kind'] == 'copy' and reminder == row
    fields = (await detail(s.tf_reviewer, copy['id']))['fields']
    assert [(f['key'], f['value']) for f in fields] == [('note', payload['detail']['note'])]
    for _ in range(2):
        assert (await s.tf_reviewer.post(f'{INBOX}/{copy["id"]}/read')).json() == {'is_read': True}
    assert [r['is_read'] for r in await inbox(s.tf_reviewer)] == [True, False]
    assert await inbox(s.tf_worker) == []


@pytest.mark.asyncio
async def test_resubmission_sends_new_copy_and_keeps_prior_content(training_flow_case):
    s = training_flow_case
    uid = s.tf_reviewer_id
    check = review('review', uid)
    check['reject_strategy'] = 'to_applicant'
    await publish_definition(s, canvas(send('copy', 'cc_or', uid, fields=['note']), check, end('end')))
    made, original = await create(s)
    iid = made.json()['instance_id']
    old, = await inbox(s.tf_reviewer)
    assert (await act(s, iid, 'reject')).json()['status'] == 'rejected'
    new_note = '重新提交后的培训说明'
    reply = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={
        'detail': {'training_plan_id': s.tf_plans[0], 'note': new_note}})
    assert reply.status_code == 200, reply.text
    updated, prior = await inbox(s.tf_reviewer)
    assert prior == old and updated['id'] != old['id']
    for rid, expected in [(prior['id'], original['detail']['note']), (updated['id'], new_note)]:
        assert (await detail(s.tf_reviewer, rid))['fields'][0]['value'] == expected


@pytest.mark.asyncio
async def test_previous_step_reapproval_does_not_resend_finished_copy(training_flow_case):
    s = training_flow_case
    uid = s.tf_reviewer_id
    later = review('last', uid)
    later['reject_strategy'] = 'to_previous'
    await publish_definition(s, canvas(review('first', uid), send('copy', 'cc_or', uid, fields=['note']),
                                      later, send('finish', 'notify', uid), end('end')))
    made, _ = await create(s)
    iid = made.json()['instance_id']
    assert (await act(s, iid)).status_code == 200
    prior, = await inbox(s.tf_reviewer)
    back = await act(s, iid, 'reject')
    assert back.status_code == 200, back.text
    await pending(s, iid, 'first')
    assert (await act(s, iid)).status_code == 200
    await pending(s, iid, 'last')
    assert await inbox(s.tf_reviewer) == [prior]
    assert (await act(s, iid)).json()['status'] == 'approved'
    assert [r['kind'] for r in await inbox(s.tf_reviewer)] == ['notice', 'copy']


def test_new_notice_requires_explicit_distinct_recipients():
    for ids in ([], [1, 1], [0]):
        step = send('notice', 'notify', 1)
        step['approver_rule']['user_ids'] = ids
        assert any('通知收件人' in e for e in validate_definition(canvas(step, end('end'))))
    assert validate_definition(canvas(send('notice', 'notify', 1), end('end'))) == []


@pytest.mark.asyncio
async def test_current_scope_and_role_apply_even_to_read_copy(training_flow_case):
    s = training_flow_case
    uid = s.tf_reviewer_id
    await publish_definition(s, canvas(send('copy', 'cc_or', uid, fields=['note']), review('review', uid), end('end')))
    await create(s)
    row, = await inbox(s.tf_reviewer)
    assert (await detail(s.tf_reviewer, row['id']))['fields'][0]['key'] == 'note'
    assert (await s.tf_reviewer.post(f'{INBOX}/{row["id"]}/read')).status_code == 200
    for changes in [
        {'data_scope_type': 'self'},
        {'data_scope_type': 'company', 'field_visibility': {'flow:view_other_sensitive': {'approval': 'hidden'}}},
    ]:
        saved = await patch_role(s.admin, s.tf_reviewer_role, changes)
        assert saved.status_code == 200, saved.text
        await s.tf_relogin()
        visible = await detail(s.tf_reviewer, row['id'])
        assert visible['fields'] == [] and visible['is_read'] is True


@pytest.mark.asyncio
async def test_history_copy_without_sent_content_never_uses_current_form(training_flow_case):
    from datetime import datetime, timezone
    from app.models.approval import FlowCC

    s = training_flow_case
    uid = s.tf_reviewer_id
    # 旧记录仅有收件人和步骤，申请目前可能已经重填。保留收件记录，但不拼出抄送原文。
    await publish_definition(s, canvas(review('review', uid), send('copy', 'cc_or', uid), end('end')))
    made, _ = await create(s)
    async with s.factory() as db:
        item = FlowCC(instance_id=made.json()['instance_id'], receiver_id=uid, node_key='copy',
                      created_at=datetime.now(timezone.utc))
        db.add(item)
        await db.commit()
    old, = await inbox(s.tf_reviewer)
    assert old['kind'] == 'copy'
    assert (await detail(s.tf_reviewer, old['id']))['fields'] == []
    assert (await s.tf_reviewer.post(f'{INBOX}/{old["id"]}/read')).status_code == 200
