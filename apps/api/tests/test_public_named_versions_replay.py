"""真实登录的核对重试、暂停与重复动作；不改原20项等待基线。"""
from copy import deepcopy

import pytest

from tests.named_version_waiting_helpers import (
    accounts, payroll_transactions, day_period_writer, named_version_writer,  # noqa: F401
    add_expected_version_row, named_version_state,
)
from tests.test_public_named_versions_waiting_access import (
    public_named_writer, EXECUTIONS, public_named_command, public_named_normal_effect,
)


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ('public_review_create', 'exempt_review_create'))
async def test_real_review_replay_keeps_same_snapshot_without_extra_version(public_named_writer, operation):
    s = public_named_writer
    (path, body, expected_status), _ = await public_named_command(s, operation)
    before = await named_version_state(s)
    saved = await s.dp_worker.post(path, json=body)
    assert saved.status_code == expected_status == 201, saved.text
    after = await named_version_state(s)
    public_named_normal_effect(s, operation, saved, before, after)
    repeated = await s.dp_worker.post(path, json=body)
    assert repeated.status_code == 201, repeated.text
    assert repeated.json()['id'] == saved.json()['id'] and repeated.json()['idempotent'] is True
    assert await named_version_state(s) == after


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ('outing', 'trip', 'exempt', 'public'))
async def test_real_execution_stop_and_repeated_actions_preserve_source_and_old_records(public_named_writer, kind):
    s = public_named_writer
    operation = kind + '_action'
    (path, body, expected_status), _ = await public_named_command(s, operation)
    before = await named_version_state(s)
    enabled = await s.dp_worker.post(path, json=body)
    assert enabled.status_code == expected_status == 200, enabled.text
    after_enable = await named_version_state(s)
    public_named_normal_effect(s, operation, enabled, before, after_enable)
    current = enabled.json()
    repeated = await s.dp_worker.post(path, json=dict(body, expected_event_id=current['last_event_id']))
    assert repeated.status_code == 200 and repeated.json()['idempotent'] is True, repeated.text
    assert repeated.json()['last_event_id'] == current['last_event_id']
    assert await named_version_state(s) == after_enable

    stop_body = dict(checksum=current['digest'], expected_event_id=current['last_event_id'],
        action='stopped', reason='真实账号核对后暂停合成方案')
    stopped = await s.dp_worker.post(path, json=stop_body)
    assert stopped.status_code == 200, stopped.text
    result = stopped.json()
    assert result['state'] == 'stopped' and result['idempotent'] is False
    after_stop = await named_version_state(s)
    expected = deepcopy(after_enable)
    event = add_expected_version_row(after_enable, after_stop, expected, EXECUTIONS[kind][2], result['last_event_id'])
    assert event['version_id'] == current['id'] and event['actor_id'] == s.uid
    assert event['action'] == 'stopped' and event['reason'] == stop_body['reason']
    assert after_stop == expected
    repeated_stop = await s.dp_worker.post(path, json=dict(stop_body, expected_event_id=result['last_event_id']))
    assert repeated_stop.status_code == 200 and repeated_stop.json()['idempotent'] is True, repeated_stop.text
    assert repeated_stop.json()['last_event_id'] == result['last_event_id']
    assert await named_version_state(s) == after_stop
