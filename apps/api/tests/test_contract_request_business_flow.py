"""员工申请合同、指定经办人审批、HR回看合同。仅在服务器隔离库运行。"""
from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.contract_effect import ContractManualChange
from app.models.approval import (
    FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
)
from app.models.hr import Contract
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.training_approval_fixtures import definition, protected_state, same, training_flow_case  # noqa: F401


@pytest_asyncio.fixture
async def contract_case(training_flow_case):
    s = training_flow_case
    templates = await s.admin.get('/api/v1/flow/templates')
    assert templates.status_code == 200
    assert all(row['business_type'] != 'contract' for row in templates.json())
    created = await s.admin.post('/api/v1/flow/templates', json={
        'business_type': 'contract', 'name': '隔离库合同办理', 'definition': definition(s.tf_reviewer_id)})
    assert created.status_code == 201
    s.contract_template = created.json()['id']
    try:
        published = await s.admin.post(f'/api/v1/flow/templates/{s.contract_template}/publish', json={})
        assert published.status_code == 200
        yield s
    finally:
        # 仅移除本例模板的申请和这两名合成员工的合同，保留上层准备的工资和培训记录。
        async with s.factory() as db:
            versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == s.contract_template)
            instance_ids = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
            effect = Contract.metadata.tables['contract_approval_effect']
            await db.execute(delete(effect).where(effect.c.instance_id.in_(instance_ids)))
            for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                await db.execute(delete(model).where(model.instance_id.in_(instance_ids)))
            await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id.in_(versions)))
            template = await db.get(FlowTemplate, s.contract_template)
            template.current_version_id = None
            await db.flush()
            await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
            await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == s.contract_template))
            await db.delete(template)
            await db.execute(delete(ContractManualChange).where(ContractManualChange.contract_id.in_(select(Contract.id).where(Contract.employee_id.in_(s.people[:2])))))
            await db.execute(delete(Contract).where(Contract.employee_id.in_(s.people[:2])))
            await db.commit()


def day(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


def sign_terms():
    return {'contract_action': 'sign', 'contract_no': '签-' + uuid4().hex[:14],
            'start_date': day(-60), 'end_date': day(30), 'signed_date': day(-65),
            'contract_type': 'fixed_term', 'contract_category': 'labor', 'probation_months': 1}


async def direct_contract(s, employee_id, **original_terms):
    data = {**sign_terms(), **original_terms}
    data.pop('contract_action')
    made = await s.admin.post('/api/v1/hr/contracts', params={'employee_id': employee_id}, json=data)
    assert made.status_code == 201
    return made.json()['id']


async def contracts(client):
    result = await client.get('/api/v1/my/contracts')
    assert result.status_code == 200
    return {row['id']: row for row in result.json()}


async def stored_contracts(s):
    async with s.factory() as db:
        rows = (await db.execute(select(Contract.__table__).where(Contract.employee_id.in_(s.people[:2])))).mappings()
        return {row['id']: dict(row) for row in rows}


def use_contract(action, row, **terms):
    return {'contract_action': action, 'contract_id': row['id'],
            'expected_contract_version': row['contract_version'], **terms}


async def submit(s, details, request_id=None):
    return await s.tf_worker.post('/api/v1/my/requests', json={
        'request_type': 'contract', 'title': '办理我的劳动合同',
        'request_id': request_id or str(uuid4()), 'detail': details})


async def read_request(s, iid):
    response = await s.tf_worker.get(f'/api/v1/my/requests/{iid}')
    assert response.status_code == 200
    return response.json()


async def check_resubmit_views(s, iid, *, allowed):
    flat = await s.tf_worker.get('/api/v1/my/requests')
    paged = await s.tf_worker.get('/api/v1/my/requests/page')
    assert flat.status_code == paged.status_code == 200
    detail = await read_request(s, iid)
    assert detail['status'] == 'rejected' and detail['can_resubmit'] is allowed
    for items in (flat.json(), paged.json()['items']):
        row, = [item for item in items if item['instance_id'] == iid]
        assert row['can_resubmit'] is allowed and row.get('resubmit_message') == detail.get('resubmit_message')
    if not allowed:
        response = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={})
        assert response.status_code == 409 and detail['resubmit_message'] in response.text
        assert (await read_request(s, iid))['form'] == detail['form']


async def assigned_node(s, iid):
    response = await s.tf_reviewer.get('/api/v1/my/todo')
    assert response.status_code == 200
    row = next(row for row in response.json() if row['instance_id'] == iid)
    assert row['can_act']
    return row['node_id']


async def handle(s, node, action='approve'):
    return await s.tf_reviewer.post(f'/api/v1/my/todo/{node}/act', json={'action': action, 'comment': '已核对合同'})


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['sign', 'renew', 'amend', 'terminate'])
async def test_contract_approval_records_the_selected_action_once(contract_case, action):
    s = contract_case
    protected = await protected_state(s)
    source = None
    if action == 'sign':
        details = sign_terms()
    else:
        source = await direct_contract(s, s.people[0])
        original = (await contracts(s.tf_worker))[source]
        assert len(original['contract_version']) == 64
        changes = {'renew': {'start_date': day(31), 'end_date': day(390)},
                   'amend': {'probation_months': 2, 'remark': '双方确认补充条款'},
                   'terminate': {'remark': '双方确认解除'}}[action]
        details = use_contract(action, original, **changes)
    before = await stored_contracts(s)
    request_id = str(uuid4())
    made = await submit(s, details, request_id)
    assert made.status_code == 201
    iid = made.json()['instance_id']
    repeated = await submit(s, details, request_id)
    assert repeated.status_code == 201 and repeated.json()['instance_id'] == iid
    assert repeated.json()['idempotent']
    assert (await read_request(s, iid))['contract_effect'] is None
    same(await stored_contracts(s), before)
    node = await assigned_node(s, iid)
    done = await handle(s, node)
    assert done.status_code == 200 and done.json()['status'] == 'approved'
    request = await read_request(s, iid)
    effect = request['contract_effect']
    assert request['status'] == 'approved' and effect['operation'] == action
    after = await stored_contracts(s)
    result, = [row for row in after.values() if row['contract_no'] == effect['result_contract_no']]
    assert result['employee_id'] == s.people[0]
    assert effect['after_terms']['contract_no'] == result['contract_no']
    assert result['id'] in await contracts(s.tf_worker)
    if action == 'sign':
        assert len(after) == len(before) + 1 and result['contract_no'] == details['contract_no']
        assert result['start_date'].isoformat() == details['start_date']
        assert effect['before_terms'] is None
    else:
        assert effect['source_contract_no'] == before[source]['contract_no']
        assert effect['before_terms']['probation_months'] == 1 and not effect['before_terms']['terminated']
        if action == 'renew':
            same(after[source], before[source])
            assert len(after) == len(before) + 1 and result['id'] != source
            assert result['renewal_count'] == before[source]['renewal_count'] + 1
            assert effect['after_terms']['start_date'] == details['start_date']
            assert result['start_date'].isoformat() == details['start_date']
        else:
            assert len(after) == len(before) and result['id'] == source
            assert request['form']['remark'] == result['remark'] == details['remark']
            assert 'remark' not in effect['before_terms'] and 'remark' not in effect['after_terms']
            if action == 'amend':
                assert result['probation_months'] == effect['after_terms']['probation_months'] == 2
                later = await s.admin.put(f'/api/v1/hr/contracts/{source}', json={'probation_months': 3})
                assert later.status_code == 200
                assert (await read_request(s, iid))['contract_effect'] == effect
                after = await stored_contracts(s)
                assert after[source]['probation_months'] == 3
            else:
                assert result['terminated'] and result['terminated_date'] and effect['after_terms']['terminated']
    assert (await handle(s, node)).status_code == 404
    same(await stored_contracts(s), after)
    same((await read_request(s, iid))['contract_effect'], effect)
    same(await protected_state(s), protected)


@pytest.mark.asyncio
async def test_each_employee_selects_their_own_original_contract(contract_case):
    s = contract_case
    mine = await direct_contract(s, s.people[0])
    theirs = await direct_contract(s, s.people[1])
    assert set(await contracts(s.tf_worker)) == {mine}
    assert set(await contracts(s.tf_reviewer)) == {theirs}
    assert len(await stored_contracts(s)) == 2


@pytest.mark.asyncio
async def test_contract_changed_by_hr_requires_rechecking_before_new_approval(contract_case):
    s = contract_case
    cid = await direct_contract(s, s.people[0])
    row = (await contracts(s.tf_worker))[cid]
    data = use_contract('amend', row, probation_months=2)
    made = await submit(s, data)
    assert made.status_code == 201
    iid = made.json()['instance_id']
    changed = await s.admin.put(f'/api/v1/hr/contracts/{cid}', json={'remark': 'HR 已核对的补充说明'})
    assert changed.status_code == 200
    current = await stored_contracts(s)
    node = await assigned_node(s, iid)
    denied = await handle(s, node)
    assert denied.status_code == 409
    still_pending = await read_request(s, iid)
    assert still_pending['status'] == 'pending' and still_pending['contract_effect'] is None
    same(await stored_contracts(s), current)
    assert (await handle(s, node, 'reject')).status_code == 200
    updated = (await contracts(s.tf_worker))[cid]
    assert updated['contract_version'] != row['contract_version']
    retried = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={
        'detail': use_contract('amend', updated, probation_months=2)})
    assert retried.status_code == 200 and retried.json()['status'] == 'pending'
    assert (await handle(s, await assigned_node(s, iid))).status_code == 200
    terms = (await read_request(s, iid))['contract_effect']
    assert 'remark' not in terms['before_terms'] and 'remark' not in terms['after_terms']
    assert 'remark' not in (await contracts(s.tf_worker))[cid]
    async with s.factory() as db:
        effect = Contract.metadata.tables['contract_approval_effect']
        stored = (await db.execute(select(effect).where(effect.c.instance_id == iid))).mappings().one()
        assert stored['before_terms']['remark'] == stored['after_terms']['remark'] == 'HR 已核对的补充说明'
    assert (await stored_contracts(s))[cid]['probation_months'] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('end', ['reject', 'withdraw'])
async def test_unapproved_contract_does_not_change_terms(contract_case, end):
    s = contract_case
    cid = await direct_contract(s, s.people[0])
    data = use_contract('terminate', (await contracts(s.tf_worker))[cid])
    before = await stored_contracts(s)
    made = await submit(s, data)
    assert made.status_code == 201
    iid = made.json()['instance_id']
    if end == 'reject':
        done = await handle(s, await assigned_node(s, iid), 'reject')
    else:
        done = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/withdraw', json={'comment': '暂不办理'})
    assert done.status_code == 200
    request = await read_request(s, iid)
    assert request['status'] == {'reject': 'rejected', 'withdraw': 'withdrawn'}[end]
    assert request['contract_effect'] is None
    same(await stored_contracts(s), before)


@pytest.mark.asyncio
@pytest.mark.parametrize('private_remark', [False, True], ids=['only-known-fields', 'old-unconfirmed-remark'])
async def test_legacy_free_text_contract_request_stays_readable_and_leaves_contract_untouched(contract_case, private_remark):
    s = contract_case
    await direct_contract(s, s.people[0])
    before = await stored_contracts(s)
    # 旧资料模拟升级前的申请，正常登录的员工回看、指定审批人办理。
    key = 'legacy-contract-' + uuid4().hex
    async with s.factory() as db:
        template = await db.get(FlowTemplate, s.contract_template)
        old_form = {'title': '原合同事项', 'note': '历史自由填写',
                    'applicant_employee_id': s.people[0], 'applicant_name': s.tf_applicant_name}
        if private_remark:
            old_form['remark'] = '未经核实的旧事项说明'
        instance = FlowInstance(business_type='contract', business_id=key, template_version_id=template.current_version_id,
            applicant_id=s.uid, status='pending', current_node_key='review', idempotency_key=key,
            form_snapshot=old_form)
        db.add(instance)
        await db.flush()
        iid = instance.id
        db.add(FlowNodeInstance(instance_id=iid, node_key='review', node_type='approval', name='旧合同待办',
            assignee_id=s.tf_reviewer_id, status='pending', dedup_key=key + ':0'))
        await db.commit()
    initial = await read_request(s, iid)
    assert initial['form']['note'] == '历史自由填写' and initial['contract_effect'] is None
    if private_remark:
        assert initial['form']['remark'] == old_form['remark']
        todo = await s.tf_reviewer.get('/api/v1/my/todo')
        assert todo.status_code == 200
        assigned = next(row for row in todo.json() if row['instance_id'] == iid)
        assert 'remark' not in assigned['form'] and old_form['remark'] not in str(assigned)
        assert assigned['can_act'] is False and assigned['content_hidden']
    else:
        node = await assigned_node(s, iid)
        assert (await handle(s, node)).status_code == 409
    assert (await read_request(s, iid))['status'] == 'pending'
    if not private_remark:
        assert (await handle(s, node, 'reject')).status_code == 200
        await check_resubmit_views(s, iid, allowed=False)
    same(await stored_contracts(s), before)


@pytest.mark.asyncio
async def test_switching_contract_term_types_requires_an_end_date_only_for_fixed_terms(contract_case):
    s = contract_case
    cid = await direct_contract(s, s.people[0])
    original = (await contracts(s.tf_worker))[cid]
    made = await submit(s, use_contract('amend', original, contract_type='open_ended'))
    assert made.status_code == 201
    iid = made.json()['instance_id']
    assert (await handle(s, await assigned_node(s, iid))).status_code == 200
    open_ended = (await contracts(s.tf_worker))[cid]
    assert open_ended['contract_type'] == 'open_ended' and open_ended['end_date'] is None
    first_effect = (await read_request(s, iid))['contract_effect']
    assert first_effect['before_terms']['end_date'] == original['end_date']
    assert first_effect['after_terms']['end_date'] is None

    before = await stored_contracts(s)
    incomplete = await submit(s, use_contract('amend', open_ended, contract_type='fixed_term'))
    assert incomplete.status_code in (409, 422)
    same(await stored_contracts(s), before)
    end = day(365)
    made = await submit(s, use_contract('amend', open_ended, contract_type='fixed_term', end_date=end))
    assert made.status_code == 201
    iid = made.json()['instance_id']
    assert (await handle(s, await assigned_node(s, iid))).status_code == 200
    fixed = (await contracts(s.tf_worker))[cid]
    assert fixed['contract_type'] == 'fixed_term' and fixed['end_date'] == end
    last_effect = (await read_request(s, iid))['contract_effect']
    assert last_effect['before_terms']['end_date'] is None and last_effect['after_terms']['end_date'] == end


@pytest.mark.asyncio
async def test_unrelated_change_preserves_legacy_term_type_and_missing_end_date(contract_case):
    s = contract_case
    cid = await direct_contract(s, s.people[0], contract_type='fixed_term', end_date=None)
    original = (await contracts(s.tf_worker))[cid]
    assert original['contract_type'] == 'fixed_term' and original['end_date'] is None
    made = await submit(s, use_contract('amend', original, probation_months=2))
    assert made.status_code == 201
    iid = made.json()['instance_id']
    assert (await handle(s, await assigned_node(s, iid))).status_code == 200
    record = (await stored_contracts(s))[cid]
    assert record['probation_months'] == 2 and record['contract_type'] == 'fixed_term'
    assert record['end_date'] is None
    effect = (await read_request(s, iid))['contract_effect']
    assert effect['before_terms']['contract_type'] == effect['after_terms']['contract_type'] == 'fixed_term'
    assert effect['before_terms']['end_date'] is effect['after_terms']['end_date'] is None
