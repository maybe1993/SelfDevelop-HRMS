"""AC-03 在服务器隔离库用真实登录核对薪资公式、发布及试算。"""

from decimal import Decimal as D
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.api.deps import get_current_principal
from app.main import app
from app.models.hr import SalaryProfile
from app.models.payroll import PayrollTask, SalaryItem
from tests.test_annual_payroll_api import december
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_tax import _lock
from tests.test_payroll_transactions import accounts, payroll_transactions, read_state


PAYROLL = '/api/v1/payroll'
SCHEMES = PAYROLL + '/schemes'
TRIAL_PERIOD = '2026-12'
GRANTS = ['payroll:read', 'payroll:write', 'payroll:calculate']
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}
UNKNOWN_FORMULA = 'base_salay + 1'
ZERO_FORMULA = 'base_salary/(2-2)'
VALID_FORMULA = 'base_salary/calendar_days'


def good(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def item(code, formula, order=1):
    return dict(code=code, name=f'合成核对 {code}', formula=formula, item_type='income',
                calc_order=order, taxable=True, allow_negative=False)


async def scheme_view(reader, scheme_id):
    listing = good(await reader.get(SCHEMES))
    [scheme] = [row for row in listing if row['id'] == scheme_id]
    return scheme, good(await reader.get(f'{SCHEMES}/{scheme_id}/items'))


async def independent_reader(s):
    assert get_current_principal not in app.dependency_overrides
    reader, response = await s.login(is_admin=True)
    good(response)
    assert reader.cookies['session_id'] != s.specialist.cookies['session_id']
    me = good(await reader.get('/api/v1/auth/me'))
    assert me['user_id'] == s.aid and me['is_super']
    return reader


async def assert_locked_unchanged(s, reader):
    assert good(await reader.get(s.locked_path)) == s.locked_view
    assert await read_state(s) == s.locked_state


async def candidate_readback(s, reader):
    return await scheme_view(reader, s.candidate_id)


async def assert_candidate_has_no_payroll(s):
    async with s.factory() as db:
        candidate_tasks = (await db.scalars(select(PayrollTask.id).where(
            PayrollTask.scheme_id == s.candidate_id,
        ))).all()
        assert candidate_tasks == []


@pytest_asyncio.fixture
async def formula_case(payroll_transactions):
    s = payroll_transactions
    async with s.factory.begin() as db:
        profile = (await db.scalars(select(SalaryProfile).where(SalaryProfile.employee_id == s.eid))).one()
        profile.monthly_salary = D(4650)
    locked_trial = good(await s.retrial(0))
    locked = await _lock(s, locked_trial['task_id'])
    assert locked.status == 'locked'
    s.locked_path = f'{PAYROLL}/details/{locked.id}'
    s.specialist = await role_login(s, GRANTS, VISIBLE)
    identity = good(await s.specialist.get('/api/v1/auth/me'))
    assert identity['user_id'] == s.uid and not identity['is_super']
    assert set(identity['permissions']) == set(GRANTS)
    assert identity['field_visibility']['payroll:view_amount']['payroll'] == 'visible'
    reader = await independent_reader(s)
    s.locked_view = good(await reader.get(s.locked_path))
    s.locked_state = await read_state(s)
    assert (s.locked_view['status'], D(s.locked_view['gross_pay'])) == ('locked', D(4650))

    candidate = good(await s.specialist.post(SCHEMES, json={
        'code': f'AC03-{uuid4().hex[:12]}', 'name': 'AC-03 合成公式方案', 'version': 'v1',
        'effective_from': '2026-12-01', 'day_count_mode': 'fixed_21_75',
    }), 201)
    s.candidate_id = candidate['id']
    # 让现成隔离夹具清理该方案及由它产生的试算记录。
    s.schemes.append(s.candidate_id)
    s.candidate_path = f'{SCHEMES}/{s.candidate_id}'
    assert candidate['status'] == 'draft'
    return s


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['create', 'update'])
@pytest.mark.parametrize('formula', [UNKNOWN_FORMULA, ZERO_FORMULA], ids=['unknown-field', 'static-division-by-zero'])
async def test_formula_save_rejects_invalid_new_or_changed_item_and_preserves_published_wage(
    formula_case, operation, formula,
):
    s = formula_case
    item_path = s.candidate_path + '/items'
    original = good(await s.specialist.post(item_path, json=item('BASE', 'base_salary')), 201)
    before = await candidate_readback(s, await independent_reader(s))
    if operation == 'create':
        response = await s.specialist.post(item_path, json=item('EXTRA', formula, order=2))
    else:
        response = await s.specialist.put(f'{item_path}/{original["id"]}', json={
            'formula': formula, 'name': '拒绝后应保留原标题', 'calc_order': 9,
        })

    reader = await independent_reader(s)
    after = await candidate_readback(s, reader)
    await assert_locked_unchanged(s, reader)
    await assert_candidate_has_no_payroll(s)
    assert response.status_code == 404, response.text
    error = response.json()
    assert error['code'] == 'NOT_FOUND'
    if formula == UNKNOWN_FORMULA:
        assert '公式' in error['message'] and 'base_salay' in error['message']
    else:
        assert '除' in error['message'] and '0' in error['message']
    assert after == before


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy', ['static-division-by-zero', 'cycle', 'bad-alternative'])
async def test_old_invalid_draft_cannot_be_published_and_locked_payroll_stays_intact(formula_case, legacy):
    s = formula_case
    if legacy == 'cycle':
        rows = [item('PART_A', 'PART_B + 1'), item('PART_B', 'PART_A + 1', order=2)]
    elif legacy == 'bad-alternative':
        rows = [item('BASE', 'COALESCE(base_salary, ABS())')]
    else:
        rows = [item('BASE', ZERO_FORMULA)]
    # 模拟早期已有的坏草稿。发布和所有回读走正式接口。
    async with s.factory.begin() as db:
        db.add_all([SalaryItem(scheme_id=s.candidate_id, **row) for row in rows])
    before = await candidate_readback(s, await independent_reader(s))
    validation = good(await s.specialist.post(s.candidate_path + '/validate', json={}))
    response = await s.specialist.post(s.candidate_path + '/publish', json={})

    reader = await independent_reader(s)
    after = await candidate_readback(s, reader)
    await assert_locked_unchanged(s, reader)
    await assert_candidate_has_no_payroll(s)
    assert response.status_code == 404, response.text
    error = response.json()
    assert error['code'] == 'NOT_FOUND' and '发布' in error['message']
    assert validation['valid'] is False and validation['problems']
    messages = [error['message'], *[value['message'] for value in validation['problems']]]
    if legacy == 'cycle':
        assert all('循环' in msg and 'PART_A' in msg and 'PART_B' in msg for msg in messages)
    elif legacy == 'bad-alternative':
        assert all('ABS' in msg and '括号' in msg for msg in messages)
    else:
        assert all('除' in msg and '0' in msg for msg in messages)
    assert after == before and after[0]['status'] == 'draft'


@pytest.mark.asyncio
async def test_variable_division_publishes_and_uses_the_real_payroll_field_in_trial(formula_case):
    s = formula_case
    await december(s)
    row = good(await s.specialist.post(s.candidate_path + '/items', json=item('BASE', VALID_FORMULA)), 201)
    validation = good(await s.specialist.post(s.candidate_path + '/validate', json={}))
    assert validation['valid'] and validation['calc_order'] == ['BASE']
    released = good(await s.specialist.post(s.candidate_path + '/publish', json={}))
    assert (released['scheme_id'], released['status'], released['idempotent']) == (s.candidate_id, 'published', False)
    trial = good(await s.specialist.post(PAYROLL + '/calculate', json={
        'scheme_id': s.candidate_id, 'period': TRIAL_PERIOD, 'employee_ids': [s.eid],
    }))
    assert D(trial['total_net']) == D(150)

    reader = await independent_reader(s)
    scheme, [published_item] = await candidate_readback(s, reader)
    assert scheme['status'] == 'published'
    assert (published_item['id'], published_item['formula']) == (row['id'], VALID_FORMULA)
    result = good(await reader.get(f'{PAYROLL}/tasks/{trial["task_id"]}/details'))
    [person] = result['items']
    assert person['employee_id'] == s.eid and person['period'] == TRIAL_PERIOD
    salary = good(await reader.get(f'{PAYROLL}/details/{person["id"]}'))
    assert salary['status'] == 'draft'
    # 夹具月薪 4650，12 月 31 天。未锁定的新试算只有这项收入。
    [pay_item] = [value for value in salary['items'] if value['code'] == 'BASE']
    assert pay_item['formula'] == VALID_FORMULA and D(pay_item['amount']) == D(150)
    assert (D(salary['gross_pay']), D(salary['tax']), D(salary['final_net_pay'])) == (D(150), D(0), D(150))
    await assert_locked_unchanged(s, reader)


@pytest.mark.asyncio
async def test_sick_difference_negative_option_readback_and_locked_payroll(formula_case):
    s = formula_case
    path = s.candidate_path + '/items'
    good(await s.specialist.post(path, json=item('BASE', 'base_salary')), 201)
    adjustment = item('SICK', 'sick_leave_adjustment', order=2)
    adjustment['allow_negative'] = True
    row = good(await s.specialist.post(path, json=adjustment), 201)
    edit = f"{path}/{row['id']}"
    for allowed in [True, False, True]:
        good(await s.specialist.put(edit, json={'allow_negative': allowed}))
        reader = await independent_reader(s)
        scheme, rows = await candidate_readback(s, reader)
        saved = {entry['code']: entry for entry in rows}
        assert saved['BASE']['allow_negative'] is False
        assert saved['SICK']['allow_negative'] is allowed
        assert saved['SICK']['taxable'] is True
        assert saved['SICK']['item_type'] == 'income'
        assert saved['SICK']['formula'] == 'sick_leave_adjustment'
        validation = good(await s.specialist.post(s.candidate_path + '/validate', json={}))
        assert validation['valid'] is allowed
        if not allowed:
            denied = await s.specialist.post(s.candidate_path + '/publish', json={})
            assert denied.status_code == 404 and '允许负数' in denied.json()['message']
            assert await candidate_readback(s, await independent_reader(s)) == (scheme, rows)
        await assert_locked_unchanged(s, reader)
    assert good(await s.specialist.post(s.candidate_path + '/publish', json={}))['status'] == 'published'
    await assert_locked_unchanged(s, await independent_reader(s))
    await assert_candidate_has_no_payroll(s)
