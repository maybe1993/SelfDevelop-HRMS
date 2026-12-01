"""原工资清单正式只读入口：正常登录、实际计划和工资、敏感原件边界。"""
from decimal import Decimal
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.api.annual_payments import _signed, _values
from app.models.annual_payment import AnnualPaymentPlan
from app.models.hr import PersonnelProfile
from app.models.payroll import PayrollDetail
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_annual_opening_native_sources import native_wages, normal_lock, sources  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login

FULL = {'payroll:view_amount': {'payroll': 'visible'}}
FORBIDDEN = {'snapshot', 'formula', 'formula_used', 'rule_snapshot', 'variables', 'tax_snapshot',
    'annual_payroll_basis', 'basis', 'salary_profiles', 'birth_date', 'hire_date', 'leave_date',
    'reason', 'reference', 'employee_name', 'employee_no', 'original_identity', 'item_code',
    'created_at', 'updated_at', 'created_by', 'tax_source_token', 'original_detail_id'}


async def append_plan(s, *, ratios=None, through='2026-11'):
    path = f'/api/v1/hr/employees/{s.eid}/annual-payment-plans'
    old = await s.a.get(path, params={'year': 2026})
    assert old.status_code == 200
    response = await s.a.post(path, params={'year': 2026}, json=dict(
        expected_configuration_token=old.json()['configuration_token'],
        month_ratios=ratios or [dict(month=12, ratio='1')], reason='隔离原工资来源核对计划',
        opening_balance=dict(through_period=through, paid_annual='0', pending_deductions=[])))
    assert response.status_code == 201
    return response.json()['id']


@pytest_asyncio.fixture
async def native_api(native_wages):
    s = native_wages
    try:
        await normal_lock(s)
        salary = await s.a.get(f'/api/v1/hr/employees/{s.eid}/salary-profiles')
        assert salary.status_code == 200
        changed = await s.a.put(f'/api/v1/hr/employees/{s.eid}/salary-profile', json=dict(
            expected_configuration_token=salary.json()['configuration_token'], effective_from='2026-01-01',
            monthly_salary=None, annual_salary='120000', annual_payout_mode='quarterly', monthly_payout_ratio='1'))
        assert changed.status_code == 200
        s.native_api_plan = await append_plan(s)
        s.native_api_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/native'
        # 实际人员私密资料仅用于证明不会被原工资读取接口附带返回。
        profile = await s.a.put(f'/api/v1/hr/employees/{s.eid}/profile', json=dict(
            birth_date='1990-02-03', phone='13812345678', email='native-private@example.test',
            remark='原工资读取不得附带的人员私密说明'))
        assert profile.status_code == 200
        other = await s.a.post('/api/v1/hr/employees', json=dict(employee_no='NA-' + uuid4().hex[:12],
            name='原工资接口另一个实际员工', hire_date='2026-11-01'))
        assert other.status_code == 201
        s.native_api_other = other.json()['id']; s.native_people.append(s.native_api_other)
        yield s
    finally:
        assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200
        async with s.factory() as db:
            await db.execute(delete(AnnualPaymentPlan).where(AnnualPaymentPlan.employee_id == s.eid))
            await db.execute(delete(PersonnelProfile).where(PersonnelProfile.employee_id == s.eid))
            await db.commit()


async def reader(s, mode):
    assert (await patch_user(s.a, s.uid, {'employee_id': s.native_api_other if mode == 'outside' else s.eid})).status_code == 200
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'self' if mode in ('self', 'outside') else 'company'})).status_code == 200
    permissions = ['salary:write'] if mode == 'no_read' else [] if mode == 'only_display' else ['payroll:read']
    policy = {} if mode == 'hidden' else {'payroll:view_amount': {'approval': 'visible'}} if mode == 'wrong_context' else FULL
    actor = await role_login(s, permissions, policy)
    me = await actor.get('/api/v1/auth/me')
    assert me.status_code == 200 and me.json()['user_id'] == s.uid and not me.json()['is_super']
    assert actor.cookies.get('session_id')
    return actor


def keys(value):
    result = set()
    if isinstance(value, dict):
        result.update(value)
        for item in value.values(): result.update(keys(item))
    elif isinstance(value, list):
        for item in value: result.update(keys(item))
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['company', 'self', 'outside', 'no_read', 'only_display', 'hidden', 'wrong_context'])
async def test_real_readonly_role_actual_resource_scope_and_amount_gate(native_api, mode):
    s = native_api
    normal = await s.a.get(s.native_api_path, params={'year': 2026})
    assert normal.status_code == 200 and normal.json()['wage_count'] == 1
    actor = await reader(s, mode)
    before = await sources(s)
    response = await actor.get(s.native_api_path, params={'year': 2026})
    expected = 404 if mode == 'outside' else 403 if mode in ('no_read', 'only_display', 'hidden', 'wrong_context') else 200
    print(json.dumps(dict(proof='ANNUAL_OPENING_NATIVE_ACTUAL_ROLE', mode=mode, actual_resource_confirmed=True,
        status=response.status_code, expected=expected)))
    assert response.status_code == expected
    if expected == 200:
        value = response.json()
        assert value['plan_id'] == s.native_api_plan and value['read_only'] and not value['confirmation_saved']
        assert value['opening']['through_period'] == '2026-11'
        assert value['months'][0]['period'] == '2026-11'
        wage, = value['months'][0]['wages']
        assert wage['status_label'] == '已锁定' and wage['can_confirm_no_annual_income']
        assert wage['no_annual_income'] is None and wage['candidate_annual_amount'] is None
        original, = [row for row in before['payroll_detail'] if row['task_id'] == s.tids[0]]
        assert wage['detail_id'] == original['id'] and Decimal(wage['gross_pay']) == original['gross_pay']
        assert Decimal(wage['original_tax']['income_tax']) == original['tax']
        assert wage['items'] and all(row['item_type_label'] in ('收入', '扣款') for row in wage['items'])
        assert not keys(value) & FORBIDDEN
        raw = response.text
        assert all(text not in raw for text in ('base_salary', 'si_employee + hf_employee',
            '1990-02-03', '13812345678', 'native-private@example.test', '原工资读取不得附带的人员私密说明'))
        assert len(value['native_read_revision']) == len(wage['native_snapshot_digest']) == 64
    else:
        assert 'months' not in response.json() and 'native_read_revision' not in response.json() and 'plan_digest' not in response.json()
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_current_verified_plan_used_even_when_old_plan_or_cutoff_is_requested(native_api):
    s = native_api
    first = await s.a.get(s.native_api_path, params={'year': 2026})
    assert first.status_code == 200
    current = await append_plan(s, ratios=[dict(month=11, ratio='0.5'), dict(month=12, ratio='0.5')])
    before = await sources(s)
    response = await s.a.get(s.native_api_path, params={'year': 2026, 'plan_id': s.native_api_plan, 'through_period': '2026-10'})
    assert response.status_code == 200
    value = response.json()
    assert value['plan_id'] == current and value['plan_version'] == 2
    assert value['opening']['through_period'] == '2026-11' and value['wage_count'] == 1
    assert value['native_read_revision'] == first.json()['native_read_revision']
    assert await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('damage', ['current_signature', 'old_signature', 'missing_current_opening', 'invalid_legacy_opening', 'legacy_signature'])
async def test_plan_history_and_opening_are_checked_without_rewriting_old_data(native_api, damage):
    s = native_api
    current = await append_plan(s)
    async with s.factory() as db:
        first = await db.get(AnnualPaymentPlan, s.native_api_plan)
        latest = await db.get(AnnualPaymentPlan, current)
        # 旧格式/损坏记录是明确诊断夹具，不冒称新保存接口接受不一致计划。
        if damage == 'current_signature': latest.reason = '模拟当前原资料改变而未重签'
        if damage == 'old_signature': first.reason = '模拟旧原资料改变而未重签'
        if damage == 'missing_current_opening':
            latest.opening_balance = None; latest.digest = _signed(_values(latest))
        if damage == 'invalid_legacy_opening':
            latest.opening_balance = dict(through_period='2025-12', paid_annual='1.00', pending_deductions=[])
            latest.digest = _signed(_values(latest))
        if damage == 'legacy_signature':
            first.opening_balance = None
            first.digest = _signed({key: value for key, value in _values(first).items() if key != 'opening_balance'})
        await db.commit()
    before = await sources(s)
    response = await s.a.get(s.native_api_path, params={'year': 2026})
    assert response.status_code == (200 if damage == 'legacy_signature' else 409)
    if damage == 'legacy_signature':
        assert response.json()['plan_id'] == current and response.json()['wage_count'] == 1
    else:
        assert '核对' in response.json()['message'] or '上年12月' in response.json()['message']
        assert 'months' not in response.json()
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_missing_opening_and_unknown_original_details_have_plain_messages(native_api):
    s = native_api
    response = await s.a.get(f'/api/v1/hr/employees/{s.native_api_other}/annual-opening-sources/native', params={'year': 2026})
    assert response.status_code == 409 and '年度发放计划' in response.json()['message']
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
        detail.tax_snapshot = None  # 明确模拟旧资料缺原税费，不修改原金额。
        await db.commit()
    before = await sources(s)
    response = await s.a.get(s.native_api_path, params={'year': 2026})
    assert response.status_code == 200
    value = response.json(); wage = value['months'][0]['wages'][0]
    assert value['status'] == 'NEEDS_REVIEW' and '补齐资料' in value['message']
    assert not wage['can_select_for_opening'] and wage['issues'] and not keys(value) & FORBIDDEN
    assert any('个税、个人社保或公积金' in row['message'] for row in wage['issues'])
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_no_native_wages_does_not_confirm_zero_or_invent_external_sources(native_api):
    s = native_api
    async with s.factory() as db:
        plan = await db.get(AnnualPaymentPlan, s.native_api_plan)
        # 明确表示旧计划的接续窗口；不通过新接口保存早于已锁工资的截止月份。
        plan.opening_balance = dict(through_period='2026-10', paid_annual='100.00', pending_deductions=[])
        plan.digest = _signed(_values(plan))
        await db.commit()
    before = await sources(s)
    response = await s.a.get(s.native_api_path, params={'year': 2026})
    assert response.status_code == 200
    value = response.json()
    assert value['wage_count'] == 0 and value['months'] == [] and not value['confirmation_saved']
    assert '外部历史工资资料' in value['message'] and '不能据此认定没有年度款' in value['message']
    assert not keys(value) & FORBIDDEN and await sources(s) == before
