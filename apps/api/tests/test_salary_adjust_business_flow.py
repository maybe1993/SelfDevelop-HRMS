"""员工申请调薪，指定经办人审批，按日期采用薪资档案；仅在服务器隔离库执行。"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.annual_payment import AnnualPaymentPlan
from app.models.approval import (
    FlowActionLog, FlowCC, FlowInstance, FlowNodeDef, FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
)
from app.models.hr import SalaryProfile
from app.models.system import Employee
from app.services.annual_payment_projection import year_entitlement
from tests.rbac_client import patch_user
from tests.test_contract_request_business_flow import assigned_node, check_resubmit_views, handle, read_request
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_training_write_access import training_writer  # noqa: F401
from tests.training_approval_fixtures import definition, protected_state, same, training_flow_case  # noqa: F401


visible_salary = pytest.mark.parametrize('training_flow_case', [
    {'payroll:view_amount': {'approval': 'visible'}},
], indirect=True)
MONTHS = [{'month': 3, 'ratio': '0.2'}, {'month': 7, 'ratio': '0.3'}, {'month': 11, 'ratio': '0.5'}]


@pytest_asyncio.fixture
async def salary_case(training_flow_case):
    s = training_flow_case
    # 使用已有锁定工资和个税的员工，另一个普通账号仍为实际指定审批人。
    original_employee = s.people[0]
    assert (await patch_user(s.admin, s.uid, {'employee_id': s.eid})).status_code == 200
    try:
        s.tf_worker, reply = await s.login()
        assert reply.status_code == 200
        me = await s.tf_worker.get('/api/v1/auth/me')
        assert me.status_code == 200 and me.json()['employee_id'] == s.eid and not me.json()['is_super']
        templates = await s.admin.get('/api/v1/flow/templates')
        assert templates.status_code == 200 and all(t['business_type'] != 'salary_adjust' for t in templates.json())
        created = await s.admin.post('/api/v1/flow/templates', json={
            'business_type': 'salary_adjust', 'name': '逐人调薪审批', 'definition': definition(s.tf_reviewer_id)})
        assert created.status_code == 201
        s.salary_template = created.json()['id']
        s.year = max(date.today().year + 1, 2027)
        s.effective = date(s.year, 7, 1).isoformat()
        try:
            assert (await s.admin.post(f'/api/v1/flow/templates/{s.salary_template}/publish', json={})).status_code == 200
            yield s
        finally:
            async with s.factory() as db:
                versions = select(FlowTemplateVersion.id).where(FlowTemplateVersion.template_id == s.salary_template)
                instances = select(FlowInstance.id).where(FlowInstance.template_version_id.in_(versions))
                effect = SalaryProfile.metadata.tables['salary_adjust_approval_effect']
                await db.execute(delete(effect).where(effect.c.instance_id.in_(instances)))
                for model in (FlowActionLog, FlowCC, FlowNodeInstance):
                    await db.execute(delete(model).where(model.instance_id.in_(instances)))
                await db.execute(delete(FlowInstance).where(FlowInstance.template_version_id.in_(versions)))
                template = await db.get(FlowTemplate, s.salary_template)
                template.current_version_id = None
                await db.flush()
                await db.execute(delete(FlowNodeDef).where(FlowNodeDef.version_id.in_(versions)))
                await db.execute(delete(FlowTemplateVersion).where(FlowTemplateVersion.template_id == s.salary_template))
                await db.delete(template)
                await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == s.eid,
                                                                AnnualPaymentPlan.year == s.year))
                await db.commit()
    finally:
        assert (await patch_user(s.admin, s.uid, {'employee_id': original_employee})).status_code == 200


async def old_wages(s):
    result = await protected_state(s)
    result.pop('salary_profile')
    assert result['payroll_task'][(s.tids[0],)]['status'] == 'locked'
    assert any(item['employee_id'] == s.eid and item['task_id'] == s.tids[0]
               for item in result['payroll_detail'].values()) and result['tax_ledger']
    return result


async def profiles(s):
    async with s.factory() as db:
        result = await db.execute(select(SalaryProfile.__table__).where(SalaryProfile.employee_id == s.eid))
        return {row['id']: dict(row) for row in result.mappings()}


async def save_profile(s, kind, amount, when):
    path = f'/api/v1/hr/employees/{s.eid}/salary-profile'
    history = await s.admin.get(path + 's')
    assert history.status_code == 200
    values = {'monthly_salary': amount} if kind == 'monthly' else {
        'annual_salary': amount, 'annual_payout_mode': 'bimonthly', 'monthly_payout_ratio': '0.375'}
    saved = await s.admin.put(path, json={'expected_configuration_token': history.json()['configuration_token'],
                                          'effective_from': when, **values})
    assert saved.status_code == 200


async def plans(s):
    response = await s.admin.get(f'/api/v1/hr/employees/{s.eid}/annual-payment-plans', params={'year': s.year})
    assert response.status_code == 200
    return response.json()


async def saved_plan_rows(s):
    async with s.factory() as db:
        rows = await db.execute(select(AnnualPaymentPlan.__table__).where(
            AnnualPaymentPlan.employee_id == s.eid, AnnualPaymentPlan.year == s.year))
        return {row['id']: dict(row) for row in rows.mappings()}


async def save_plan(s, ratios):
    original = await plans(s)
    response = await s.admin.post(f'/api/v1/hr/employees/{s.eid}/annual-payment-plans', params={'year': s.year},
        json={'expected_configuration_token': original['configuration_token'], 'month_ratios': ratios,
              'reason': '按本人约定的月份和比例安排'})
    assert response.status_code == 201


async def basis(s):
    response = await s.tf_worker.get('/api/v1/my/salary-adjust-basis', params={'effective_date': s.effective})
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {'effective_date', 'salary_kind', 'expected_salary_version'}
    assert data['effective_date'] == s.effective and len(data['expected_salary_version']) == 64
    return data


async def submit(s, detail, key=None):
    return await s.tf_worker.post('/api/v1/my/requests', json={
        'request_type': 'salary_adjust', 'request_id': key or str(uuid4()),
        'title': '核对并调整本人约定工资', 'detail': detail})


async def todo(s, iid):
    result = await s.tf_reviewer.get('/api/v1/my/todo')
    assert result.status_code == 200
    return next(row for row in result.json() if row['instance_id'] == iid)


@pytest.mark.asyncio
@visible_salary
@pytest.mark.parametrize('kind,amount', [('monthly', '11543.21'), ('annual', '234567.89')])
async def test_salary_approval_keeps_previous_wages_and_applies_one_new_dated_profile(salary_case, kind, amount):
    s = salary_case
    if kind == 'annual':
        await save_profile(s, kind, '180000', f'{s.year}-01-01')
        await save_plan(s, MONTHS)
    original_wages = await old_wages(s)
    before = await profiles(s)
    prior_plans = await plans(s)
    stored_before = await saved_plan_rows(s)
    source = max(before.values(), key=lambda row: (row['effective_from'], row['id']))
    data = await basis(s)
    assert data['salary_kind'] == kind
    detail = {**data, 'new_amount': amount}
    key = str(uuid4())
    submitted = await submit(s, detail, key)
    assert submitted.status_code == 201
    iid = submitted.json()['instance_id']
    duplicate = await submit(s, detail, key)
    assert duplicate.status_code == 201 and duplicate.json()['instance_id'] == iid and duplicate.json()['idempotent']
    assert (await read_request(s, iid))['salary_adjust_effect'] is None
    same(await profiles(s), before)
    entry = await todo(s, iid)
    assert entry['can_act'] and Decimal(str(entry['form']['new_amount'])) == Decimal(amount)
    node = entry['node_id']
    done = await handle(s, node)
    assert done.status_code == 200 and done.json()['status'] == 'approved'
    result = (await read_request(s, iid))['salary_adjust_effect']
    assert result['effective_date'] == s.effective and result['salary_kind'] == kind
    assert Decimal(str(result['new_amount'])) == Decimal(amount)
    after = await profiles(s)
    new = after[result['profile_id']]
    assert new['effective_from'].isoformat() == s.effective
    assert new['monthly_salary' if kind == 'monthly' else 'annual_salary'] == Decimal(amount)
    assert new['annual_payout_mode'] == source['annual_payout_mode']
    assert new['monthly_payout_ratio'] == source['monthly_payout_ratio']
    same({k:v for k,v in after.items() if k != new['id']}, before)
    assert (await handle(s, node)).status_code == 404
    same(await profiles(s), after)
    updated = await plans(s)
    if kind == 'annual':
        assert updated['total'] == prior_plans['total'] + 1
        assert updated['items'][0]['month_ratios'] == prior_plans['items'][0]['month_ratios'] == MONTHS
        assert updated['items'][0]['opening_balance'] == prior_plans['items'][0]['opening_balance']
        old_view, = prior_plans['items']
        old_after, = updated['items'][1:]
        assert old_view['salary_source_changed'] is False and old_after['salary_source_changed'] is True
        assert updated['items'][0]['salary_source_changed'] is False
        same(old_after, {**old_view, 'salary_source_changed': True})
        persisted_after = await saved_plan_rows(s)
        assert len(persisted_after) == len(stored_before) + 1
        same({k: persisted_after[k] for k in stored_before}, stored_before)
        async with s.factory() as db:
            employee = await db.get(Employee, s.eid)
            rows = list((await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))).all())
            projection = year_entitlement(employee, rows, s.year)
        assert [(part['profile_id'], part['start'], part['end_exclusive']) for part in projection['sources']] == [
            (source['id'], f'{s.year}-01-01', s.effective), (new['id'], s.effective, f'{s.year+1}-01-01')]
        assert projection['months'][6]['annual'] == Decimal('15000')
        assert projection['months'][7]['annual'] == (Decimal(amount) / 12).quantize(Decimal('.01'))
    else:
        assert updated['items'] == prior_plans['items'] == []
    same(await old_wages(s), original_wages)


@pytest.mark.asyncio
@visible_salary
@pytest.mark.parametrize('change', ['salary-profile', 'payment-plan'])
async def test_changed_salary_or_plan_requires_a_fresh_request_review(salary_case, change):
    s = salary_case
    if change == 'payment-plan':
        await save_profile(s, 'annual', '180000', f'{s.year}-01-01')
        await save_plan(s, MONTHS)
    wages = await old_wages(s)
    original = await basis(s)
    amount = '225600' if change == 'payment-plan' else '12600'
    submitted = await submit(s, {**original, 'new_amount': amount})
    assert submitted.status_code == 201
    iid = submitted.json()['instance_id']
    if change == 'salary-profile':
        await save_profile(s, 'monthly', '10999', f'{s.year}-04-01')
    else:
        await save_plan(s, [{'month': 4, 'ratio': '1'}])
    current = await profiles(s)
    current_plans = await plans(s)
    node = await assigned_node(s, iid)
    assert (await handle(s, node)).status_code == 409
    assert (await read_request(s, iid))['status'] == 'pending'
    same(await profiles(s), current)
    same((await plans(s))['items'], current_plans['items'])
    assert (await handle(s, node, 'reject')).status_code == 200
    latest = await basis(s)
    assert original['expected_salary_version'] != latest['expected_salary_version']
    retried = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/resubmit', json={
        'detail': {**latest, 'new_amount': amount}})
    assert retried.status_code == 200 and retried.json()['status'] == 'pending'
    assert (await handle(s, await assigned_node(s, iid))).status_code == 200
    assert Decimal(str((await read_request(s, iid))['salary_adjust_effect']['new_amount'])) == Decimal(amount)
    if change == 'payment-plan':
        assert (await plans(s))['items'][0]['month_ratios'] == [{'month': 4, 'ratio': '1'}]
    same(await old_wages(s), wages)


@pytest.mark.asyncio
async def test_plain_reviewer_cannot_read_hidden_salary_amount_or_handle_request(salary_case):
    s = salary_case
    wages = await old_wages(s)
    before = await profiles(s)
    submitted = await submit(s, {**await basis(s), 'new_amount': '14876.45'})
    assert submitted.status_code == 201
    iid = submitted.json()['instance_id']
    row = await todo(s, iid)
    assert row['form']['new_amount'] == '***' and '14876.45' not in str(row)
    assert not row['can_act'] and row['content_hidden']
    own = await read_request(s, iid)
    assert Decimal(str(own['form']['new_amount'])) == Decimal('14876.45')
    assert own['status'] == 'pending' and own['salary_adjust_effect'] is None
    same(await profiles(s), before)
    same(await old_wages(s), wages)


@pytest.mark.asyncio
@visible_salary
@pytest.mark.parametrize('action', ['reject', 'withdraw'])
async def test_unapproved_salary_request_preserves_profile_and_locked_pay(salary_case, action):
    s = salary_case
    wages = await old_wages(s)
    original = await profiles(s)
    submitted = await submit(s, {**await basis(s), 'new_amount': '12800'})
    assert submitted.status_code == 201
    iid = submitted.json()['instance_id']
    if action == 'withdraw':
        result = await s.tf_worker.post(f'/api/v1/my/requests/{iid}/withdraw', json={'comment': '暂不办理'})
    else:
        result = await handle(s, await assigned_node(s, iid), action)
    assert result.status_code == 200
    assert (await read_request(s, iid))['salary_adjust_effect'] is None
    same(await profiles(s), original)
    same(await old_wages(s), wages)


@pytest.mark.asyncio
@visible_salary
async def test_old_generic_salary_request_has_no_effect_on_pay(salary_case):
    s = salary_case
    wages = await old_wages(s)
    before = await profiles(s)
    key = 'legacy-salary-' + uuid4().hex
    async with s.factory() as db:
        template = await db.get(FlowTemplate, s.salary_template)
        instance = FlowInstance(business_type='salary_adjust', business_id=key, applicant_id=s.uid,
            template_version_id=template.current_version_id, status='pending', current_node_key='review',
            idempotency_key=key, form_snapshot={'title':'历史调薪记录', 'note':'旧单未确认薪资依据',
                                                'applicant_employee_id':s.eid})
        db.add(instance)
        await db.flush()
        iid = instance.id
        db.add(FlowNodeInstance(instance_id=iid, node_key='review', node_type='approval', name='原经办人',
                                assignee_id=s.tf_reviewer_id, status='pending', dedup_key=key + ':0'))
        await db.commit()
    original = await read_request(s, iid)
    node = await assigned_node(s, iid)
    assert (await handle(s, node)).status_code == 409
    assert (await read_request(s, iid))['status'] == 'pending'
    assert (await handle(s, node, 'reject')).status_code == 200
    await check_resubmit_views(s, iid, allowed=False)
    assert original['salary_adjust_effect'] is None
    same(await profiles(s), before)
    same(await old_wages(s), wages)


@pytest.mark.asyncio
@visible_salary
async def test_employee_receives_same_submission_notice_for_equal_and_changed_test_salary(salary_case):
    s = salary_case
    original = await profiles(s)
    assert len(original) == 1 and next(iter(original.values()))['monthly_salary'] == Decimal('100000')
    wages = await old_wages(s)
    notices = []
    for amount in ('100000', '104000'):
        submitted = await submit(s, {**await basis(s), 'new_amount': amount})
        assert submitted.status_code == 201
        response = submitted.json()
        assert response['status'] == 'pending'
        notices.append(response['message'])
        cancel = await s.tf_worker.post(f"/api/v1/my/requests/{response['instance_id']}/withdraw", json={'comment':'取消本次申请'})
        assert cancel.status_code == 200
    assert notices[0] == notices[1]
    same(await profiles(s), original)
    same(await old_wages(s), wages)
