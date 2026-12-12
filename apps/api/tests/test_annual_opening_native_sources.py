"""系统内旧工资读取：正常API工资原件、真实数据库和明确旧资料缺损反例。"""
from copy import deepcopy
from decimal import Decimal
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.annual_payment import AnnualPaymentPlan, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.hr import LifecycleEvent, PersonnelProfile
from app.models.payroll import (
    PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue,
    SalaryItem, SalaryScheme, TaxLedger,
)
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import Employee
from app.services.annual_opening_native_sources import NativeOpeningSourceError, read_native_opening_wages
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_annual_payroll_api import annual_api, plan, trial, lock  # noqa: F401
from tests.test_payroll_remaining_waiting_access import payroll_writer  # noqa: F401

ROOT = '/api/v1/payroll'
MODELS = (PayrollTask, PayrollDetail, PayrollDetailItem, PayrollAdjustment, PayslipIssue,
          SalaryScheme, SalaryItem, TaxLedger, PayrollTaxInput, PayrollTaxPolicy,
          AnnualPaymentPlan, AnnualPayrollRecord, AnnualRecoveryRegistration, AnnualRecoveryEvent)


async def sources(s):
    async with s.factory() as db:
        return {model.__tablename__: [{column.name: deepcopy(getattr(row, column.name))
            for column in model.__table__.columns} for row in
            (await db.scalars(select(model).order_by(model.id))).all()] for model in MODELS}


async def read(s, through='2026-11', year=2026, employee_id=None):
    async with s.factory() as db:
        value = await read_native_opening_wages(db, s.eid if employee_id is None else employee_id, year, through)
        assert not db.new and not db.dirty and not db.deleted
        return value


@pytest_asyncio.fixture
async def native_wages(payroll_transactions):
    s = payroll_transactions
    s.native_people = []
    try:
        yield s
    finally:
        async with s.factory() as db:
            task_ids = select(PayrollTask.id).where(PayrollTask.scheme_id.in_(s.schemes))
            details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(task_ids))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(details)))
            for model in (PersonnelProfile, LifecycleEvent):
                await db.execute(delete(model).where(model.employee_id.in_(s.native_people)))
            await db.execute(delete(Employee).where(Employee.id.in_(s.native_people)))
            await db.commit()


async def normal_lock(s, index=0):
    response = await s.a.post(f'{ROOT}/tasks/{s.tids[index]}/lock', json={})
    assert response.status_code == 200
    return s.tids[index]


@pytest.mark.asyncio
async def test_actual_locked_wage_keeps_every_original_item_tax_and_explicit_zero_review(native_wages):
    s = native_wages
    await normal_lock(s)
    before = await sources(s)
    result = await read(s)
    assert result['read_only'] and not result['confirmation_saved'] and result['status'] == 'REVIEW_REQUIRED'
    wage, = result['wages']
    assert wage['task_id'] == s.tids[0] and wage['can_select_for_opening']
    assert wage['no_annual_income'] is None and wage['can_confirm_no_annual_income']
    assert wage['candidate_annual_amount'] is None and wage['annual_item_candidate_ids'] == []
    original, = [row for row in before['payroll_detail'] if row['task_id'] == s.tids[0]]
    expected_items = [row for row in before['payroll_detail_item'] if row['detail_id'] == original['id']]
    assert {row['id'] for row in wage['snapshot']['items']} == {row['id'] for row in expected_items}
    assert {row['item_code'] for row in wage['items']} == {'BASE', 'SIHF'}
    assert wage['original_tax']['income_tax'] == str(original['tax'])
    assert wage['original_tax']['si_employee'] == str(original['si_employee'])
    assert wage['snapshot']['detail']['tax_snapshot'] == original['tax_snapshot']
    assert wage['snapshot']['task']['rule_snapshot'] == next(row['rule_snapshot'] for row in before['payroll_task'] if row['id'] == s.tids[0])
    assert not {'total_net', 'total_tax', 'employee_count'} & wage['snapshot']['task'].keys()
    assert result['excluded_wages'] == [dict(detail_id=next(row['id'] for row in before['payroll_detail'] if row['task_id'] == s.tids[1]),
        task_id=s.tids[1], period='2026-11', reason='NOT_LOCKED', message='此工资尚未锁定，不能作为已发来源')]
    assert await read(s) == result and await sources(s) == before
    result['wages'][0]['snapshot']['items'][0]['amount'] = '0.00'
    assert (await read(s))['wages'][0]['snapshot']['items'][0]['amount'] != '0.00'


@pytest.mark.asyncio
async def test_adjustments_are_separate_original_records_and_do_not_reduce_gross_annual_sources(native_wages):
    s = native_wages
    await normal_lock(s)
    initial = await read(s)
    detail_id = initial['wages'][0]['detail_id']
    previous = 0
    for kind, amount in [('supplement', '20'), ('reversal', '-5')]:
        response = await s.a.post(f'{ROOT}/details/{detail_id}/adjustments', json=dict(
            adjust_type=kind, amount=amount, reason='隔离原调整单分别保留', expected_last_adjustment_id=previous))
        assert response.status_code == 201
        previous = response.json()['id']
    before = await sources(s)
    value = (await read(s))['wages'][0]
    assert value['snapshot']['detail']['status'] == 'adjusted'
    assert [row['amount'] for row in value['snapshot']['adjustments']] == ['20.0000', '-5.0000']
    assert value['snapshot']['detail']['gross_pay'] == initial['wages'][0]['snapshot']['detail']['gross_pay']
    assert value['original_tax'] == initial['wages'][0]['original_tax']
    assert value['candidate_annual_amount'] is None and value['no_annual_income'] is None
    assert value['original_wage_digest'] != initial['wages'][0]['original_wage_digest']
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_same_month_multiple_real_wages_and_distinct_income_items_are_not_collapsed(native_wages):
    s = native_wages
    await normal_lock(s)
    response = await s.a.post(ROOT + '/schemes', json=dict(code='NATIVE-' + uuid4().hex[:10],
        name='原工资来源多项核对', effective_from='2026-01-01'))
    assert response.status_code == 201
    scheme = response.json()['id']; s.schemes.append(scheme)
    for code, name, formula, kind in [('BASE', '常规工资', 'base_salary', 'income'),
        ('X', '年薪历史待核对第一项', '100', 'income'), ('Y', '年薪历史待核对第二项', '50', 'income'),
        ('SIHF', '个人缴费', 'si_employee + hf_employee', 'deduction')]:
        response = await s.a.post(f'{ROOT}/schemes/{scheme}/items', json=dict(
            code=code, name=name, formula=formula, item_type=kind))
        assert response.status_code == 201
    assert (await s.a.post(f'{ROOT}/schemes/{scheme}/publish', json={})).status_code == 200
    response = await s.a.post(ROOT + '/calculate', json=dict(period='2026-11', scheme_id=scheme, employee_ids=[s.eid]))
    assert response.status_code == 200
    assert (await s.a.post(f'{ROOT}/tasks/{response.json()["task_id"]}/lock', json={})).status_code == 200
    before = await sources(s)
    value = await read(s)
    assert len(value['wages']) == 2 and {row['period'] for row in value['wages']} == {'2026-11'}
    second = next(row for row in value['wages'] if row['task_id'] != s.tids[0])
    assert {row['item_code'] for row in second['items']} == {'BASE', 'X', 'Y', 'SIHF'}
    assert len({row['item_key'] for wage in value['wages'] for row in wage['items']}) == 6
    assert all(row['classification'] == 'hr_review_required' for row in second['items'] if row['item_type'] == 'income')
    assert second['candidate_annual_amount'] is None, '名称含年薪和固定金额不能自动证明年度款'
    assert second['no_annual_income'] is None and second['can_confirm_no_annual_income']
    assert await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('payment_month', [11, 12])
async def test_normal_annual_adoption_including_zero_is_not_reused_as_legacy_income(annual_api, payment_month):
    s = annual_api
    await plan(s, [dict(month=payment_month, ratio='1')])
    response = await trial(s)
    assert response.status_code == 200
    assert (await lock(s, response.json()['task_id'])).status_code == 200
    before = await sources(s)
    result = await read(s)
    wage, = result['wages']
    record, = wage['annual_adoptions']
    assert record['snapshot_matches'] and record['detail_id'] == wage['detail_id']
    assert (Decimal(record['concentrated_amount']) > 0) == (payment_month == 11)
    assert not wage['can_select_for_opening'] and not wage['can_confirm_no_annual_income']
    assert wage['annual_item_candidate_ids'] == [] and wage['candidate_annual_amount'] is None
    assert any(row['classification'] == 'annual_candidate' for row in wage['items'])
    assert wage['snapshot']['annual_adoptions'][0]['id'] == record['id']
    assert await sources(s) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('damage', ['task_formula', 'item_formula', 'tax_snapshot', 'income_item', 'annual_basis', 'task_period', 'late_detail', 'next_year_detail', 'mixed_annual_formula'])
async def test_explicit_legacy_missing_original_data_is_pending_and_never_default_zero(native_wages, damage):
    s = native_wages
    await normal_lock(s)
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
        task = await db.get(PayrollTask, s.tids[0])
        item = await db.scalar(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id,
            PayrollDetailItem.item_type == 'income'))
        # 明确模拟旧资料缺损；正常工资由API锁定后才改这项测试准备，不冒充新接口能保存缺损。
        if damage == 'task_formula': task.rule_snapshot = None
        if damage == 'item_formula': item.formula_used = None
        if damage == 'tax_snapshot': detail.tax_snapshot = None
        if damage == 'income_item': await db.delete(item)
        if damage == 'annual_basis': detail.annual_payroll_basis = {'unverified_old_basis': True}
        if damage == 'task_period': task.period = '2026-10'
        if damage == 'late_detail': detail.period = '2026-12'
        if damage == 'next_year_detail': detail.period = '2027-01'
        if damage == 'mixed_annual_formula':
            item.formula_used = 'base_salary + annual_payment'
            snapshot = json.loads(task.rule_snapshot)
            next(row for row in snapshot['items'] if row['code'] == item.item_code)['formula'] = item.formula_used
            task.rule_snapshot = json.dumps(snapshot)
        await db.commit()
    before = await sources(s)
    value = await read(s)
    wage, = value['wages']
    assert value['status'] == 'NEEDS_REVIEW' and wage['issues']
    if damage in ('late_detail', 'next_year_detail', 'task_period'):
        assert 'TASK_PERIOD_MISMATCH' in {issue['code'] for issue in wage['issues']}
    assert not wage['can_select_for_opening'] and not wage['can_confirm_no_annual_income']
    assert wage['no_annual_income'] is None and wage['candidate_annual_amount'] is None
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_explicit_legacy_direct_annual_snapshot_remains_candidate_until_hr_confirmation(native_wages):
    s = native_wages
    await normal_lock(s)
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
        task = await db.get(PayrollTask, s.tids[0])
        item = await db.scalar(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == detail.id,
            PayrollDetailItem.item_type == 'income'))
        # 只为表示旧版存量格式构造对应原公式；不称新API曾允许漏记年度采用。
        item.formula_used = 'annual_payment'
        snapshot = json.loads(task.rule_snapshot)
        next(row for row in snapshot['items'] if row['code'] == item.item_code)['formula'] = item.formula_used
        task.rule_snapshot = json.dumps(snapshot)
        await db.commit()
        item_id = item.id
    before = await sources(s)
    wage, = (await read(s))['wages']
    assert wage['annual_item_candidate_ids'] == [item_id] and wage['candidate_annual_amount'] == '100000.00'
    assert wage['can_select_for_opening'] and wage['no_annual_income'] is None
    assert not wage['can_confirm_no_annual_income'] and wage['annual_adoptions'] == []
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_original_formula_is_read_without_current_scheme_items_or_profile_inference(native_wages):
    s = native_wages
    await normal_lock(s)
    first = await read(s)
    async with s.factory() as db:
        # 明确模拟之后的配置变化，不能据现行配置改写旧工资解释。
        item = await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == s.schemes[0], SalaryItem.code == 'BASE'))
        item.formula = 'annual_payment'; item.name = '后来的方案项目'
        await db.commit()
    before = await sources(s)
    assert await read(s) == first
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_only_requested_employee_year_and_through_period_are_read(native_wages):
    s = native_wages
    await normal_lock(s)
    response = await s.a.post('/api/v1/hr/employees', json=dict(employee_no='NS-' + uuid4().hex[:12],
        name='原工资读取另一个实际员工', hire_date='2026-11-01'))
    assert response.status_code == 201
    other_id = response.json()['id']; s.native_people.append(other_id)
    before = await sources(s)
    for result in [await read(s, employee_id=other_id), await read(s, through='2026-10'),
                   await read(s, through='2025-12'), await read(s, through='2025-12', year=2025)]:
        assert result['wages'] == [] and result['confirmation_saved'] is False
    assert len((await read(s))['wages']) == 1 and await sources(s) == before


@pytest.mark.asyncio
async def test_real_two_employee_task_does_not_return_the_other_wage_or_company_totals(payroll_writer):
    s = payroll_writer
    before = await sources(s)
    original_task = next(row for row in before['payroll_task'] if row['id'] == s.payroll_task)
    assert original_task['employee_count'] == 2 and original_task['total_net'] > 0
    first, second = await read(s), await read(s, employee_id=s.payroll_other)
    for value, employee_id, other_id in [(first, s.eid, s.payroll_other), (second, s.payroll_other, s.eid)]:
        wage, = value['wages']
        assert wage['employee_id'] == employee_id and wage['snapshot']['detail']['employee_id'] == employee_id
        assert not {'total_net', 'total_tax', 'employee_count'} & wage['snapshot']['task'].keys()
        assert all(row['employee_id'] != other_id for row in value['wages'])
    assert first['wages'][0]['detail_id'] != second['wages'][0]['detail_id']
    assert await sources(s) == before


@pytest.mark.asyncio
async def test_pending_local_changes_are_not_flushed_or_discarded_by_reader(native_wages):
    s = native_wages
    before = await sources(s)
    async with s.factory() as db:
        item = await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == s.schemes[0], SalaryItem.code == 'BASE'))
        original = item.name
        item.name = '本次尚未保存的修改'
        with pytest.raises(NativeOpeningSourceError, match='没有保存或丢弃'):
            await read_native_opening_wages(db, s.eid, 2026, '2026-11')
        assert item in db.dirty and item.name != original
        await db.rollback()
    assert await sources(s) == before
