"""真实工资试算、晚办理、税款和同时锁定，只在服务器隔离库运行。"""
import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update

from app.models.insurance import EmployeeInsurance
from app.models.insurance_change import InsuranceMonthlyChange, InsuranceMonthlyComponent
from app.models.payroll import PayrollDetail, SalaryItem
from tests.test_annual_payroll_api import annual_api, december, get_detail, trial  # noqa: F401
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_monthly_salary_rate_segments_flow import statement
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401

ROOT = '/api/v1'
MONTH = '2026-11'
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def wages(payroll_transactions):
    case = payroll_transactions
    try:
        yield case
    finally:
        async with case.factory() as db:
            ids = select(InsuranceMonthlyChange.id).where(InsuranceMonthlyChange.employee_id == case.eid)
            await db.execute(delete(InsuranceMonthlyComponent).where(InsuranceMonthlyComponent.change_id.in_(ids)))
            await db.execute(delete(InsuranceMonthlyChange).where(InsuranceMonthlyChange.employee_id == case.eid))
            await db.commit()


async def change_form(case, month, components):
    info = await case.b.get(ROOT+'/insurance/monthly-changes',
                            params={'employee_id': case.eid, 'effective_month': month})
    assert info.status_code == 200
    return dict(employee_id=case.eid, effective_month=month, components=components,
                request_id=str(uuid4()), reason='按实际办理月份核对合成资料',
                expected_configuration_token=info.json()['configuration_token'])


async def record(case, month, components):
    form = await change_form(case, month, components)
    result = await case.b.post(ROOT+'/insurance/monthly-changes', json=form)
    assert result.status_code == 201, result.text
    return result.json()['id']


def stop(part):
    return dict(component=part, status='stopped')


async def lock(case):
    return await case.a.post(f'{ROOT}/payroll/tasks/{case.tids[0]}/lock', json={})


async def listed(case):
    result = await case.a.get(ROOT+'/payroll/tasks', params={'period':MONTH,'limit':100})
    assert result.status_code == 200
    return next(row for row in result.json() if row['id'] == case.tids[0])


async def legacy_draft(case):
    async with case.factory() as db:
        await db.execute(update(PayrollDetail).where(PayrollDetail.task_id == case.tids[0])
                         .values(insurance_basis=None))
        await db.commit()


async def test_late_change_for_one_component_updates_wage_scheme_and_locked_tax(wages):
    case = wages
    async with case.factory() as db:
        db.add_all([SalaryItem(scheme_id=case.schemes[0], code=code, name=label, formula=formula,
                               item_type='income')
                    for code,label,formula in [('EMPLOYER','单位缴费核对','si_employer + hf_employer'),
                                               ('BASE_PROOF','申报基数核对','si_base + hf_base')]])
        await db.commit()
    assert (await case.retrial(0)).status_code == 200
    before = await statement(case)
    assert before['detail']['si_employee'] == 500 and before['detail']['hf_employee'] == 100
    assert before['lines']['EMPLOYER']['amount'] == 600 and before['lines']['BASE_PROOF']['amount'] == 20000
    url = f'{ROOT}/payroll/tasks/{case.tids[0]}/details'
    page_before = (await case.a.get(url)).json()
    assert not page_before['items'][0]['insurance_needs_refresh']
    changed = await record(case, '2026-10', [stop('si')])
    listing = await listed(case)
    assert listing['attendance_needs_refresh'] and '社保' in listing['attendance_message']
    detail = await case.a.get(f"{ROOT}/payroll/details/{before['detail']['id']}")
    assert detail.status_code == 200
    assert detail.json()['attendance_message'] == listing['attendance_message']
    page = (await case.a.get(url)).json()
    assert page['items'][0]['insurance_message'] == listing['attendance_message']
    assert page['read_token'] != page_before['read_token']
    from tests.test_insurance_piecework_visibility import role_login
    reader = await role_login(case, ['payroll:read'], {})
    restricted = (await reader.get(url)).json()['items'][0]
    assert restricted['insurance_needs_refresh'] and restricted['net_pay'] == '***'
    assert restricted['insurance_message'] != listing['attendance_message']
    denied = await lock(case)
    assert denied.status_code == 409 and denied.json()['code'] == 'PAYROLL_INSURANCE_CHANGED'
    assert before == await statement(case)
    assert (await case.retrial(0)).status_code == 200
    trial = await statement(case)
    proof = trial['detail']['insurance_basis']
    assert proof['changes'] == {'si':changed, 'hf':None} and proof['period'] == MONTH
    assert trial['detail']['si_employee'] == 0 and trial['detail']['hf_employee'] == 100
    assert trial['lines']['SIHF']['amount'] == 100 and trial['lines']['EMPLOYER']['amount'] == 100
    assert trial['lines']['BASE_PROOF']['amount'] == 10000 and not trial['tax']
    assert not (await listed(case))['attendance_needs_refresh']
    assert (await lock(case)).status_code == 200
    locked = await statement(case)
    assert locked['tax'][0]['cumulative_special_deduction'] == Decimal('100')
    await record(case, MONTH, [stop('hf')])
    assert (await lock(case)).json()['idempotent']
    assert (await case.retrial(0)).status_code != 200
    assert await statement(case) == locked


async def test_old_draft_accepts_unaffected_month_and_rechecks_equal_amount_new_record(wages):
    case = wages
    await legacy_draft(case)
    await record(case, '2026-12', [stop('hf')])
    assert not (await listed(case))['attendance_needs_refresh']
    async with case.factory() as db:
        old = await db.scalar(select(EmployeeInsurance).where(EmployeeInsurance.employee_id == case.eid))
        policy = old.policy_id
    change = await record(case, MONTH, [dict(component='hf', status='active',
                                              policy_id=policy, declared_base='10000')])
    draft = await statement(case)
    assert draft['detail']['insurance_basis'] is None
    assert (await listed(case))['attendance_needs_refresh']
    assert (await lock(case)).status_code == 409
    assert await statement(case) == draft
    assert (await case.retrial(0)).status_code == 200
    fresh = await statement(case)
    assert fresh['detail']['hf_employee'] == draft['detail']['hf_employee']
    assert fresh['detail']['insurance_basis']['changes'] == {'si':None,'hf':change}
    assert (await lock(case)).status_code == 200


async def test_old_draft_with_only_personal_contributions_can_still_lock(wages):
    await legacy_draft(wages)
    assert (await lock(wages)).status_code == 200
    assert (await statement(wages))['detail']['insurance_basis'] is None


async def test_old_draft_with_employer_or_base_formula_requires_new_trial(wages):
    await legacy_draft(wages)
    async with wages.factory() as db:
        db.add(SalaryItem(scheme_id=wages.schemes[0], code='BASE_PROOF', name='单位缴费核对',
                          formula='hf_employer', item_type='income'))
        await db.commit()
    assert (await listed(wages))['attendance_needs_refresh']
    assert (await lock(wages)).status_code == 409
    assert (await wages.retrial(0)).status_code == 200
    assert (await lock(wages)).status_code == 200


async def test_missing_other_component_never_counts_as_stopped(wages):
    case = wages
    await record(case, MONTH, [stop('si')])
    async with case.factory() as db:
        await db.execute(delete(EmployeeInsurance).where(EmployeeInsurance.employee_id == case.eid))
        await db.commit()
    before = await statement(case)
    assert (await listed(case))['attendance_needs_refresh']
    assert (await lock(case)).status_code == 409
    result = await case.retrial(0)
    assert result.status_code != 200 and '公积金' in result.text
    assert await statement(case) == before
    await record(case, MONTH, [stop('hf')])
    assert (await case.retrial(0)).status_code == 200
    assert (await lock(case)).status_code == 200
    final = await statement(case)
    assert final['detail']['si_employee'] == final['detail']['hf_employee'] == 0
    assert final['tax'][0]['cumulative_special_deduction'] == 0


async def test_annual_non_payment_month_advances_only_ongoing_fund_then_recovers_once(annual_api, wages):
    case = annual_api
    await record(case, MONTH, [stop('si')])
    assert (await trial(case)).status_code == 200
    november = await get_detail(case, case.tids[0])
    assert november.gross_pay == november.net_pay == 0
    assert november.si_employee == 0 and november.hf_employee == 100
    assert Decimal(november.annual_payroll_basis['sources']['allocation']['carry_total']) == 100
    assert (await lock(case)).status_code == 200

    await december(case)
    result = await trial(case, period='2026-12')
    assert result.status_code == 200
    december_task = result.json()['task_id']
    detail = await get_detail(case, december_task)
    assert Decimal(detail.annual_payroll_basis['sources']['allocation']['applied_total']) == 200
    assert (await case.a.post(f'{ROOT}/payroll/tasks/{december_task}/lock', json={})).status_code == 200
    assert (await case.a.post(f'{ROOT}/payroll/tasks/{december_task}/lock', json={})).json()['idempotent']
    state = await statement(case)
    assert state['tax'][0]['cumulative_special_deduction'] == 200


@pytest.mark.parametrize('change_first',[True,False])
async def test_concurrent_payroll_lock_and_retroactive_change(wages, monkeypatch, change_first):
    import app.api.insurance_changes as insurance
    import app.api.payroll as payroll
    case = wages
    entered, release = asyncio.Event(), asyncio.Event()
    holder = []
    form = await change_form(case, MONTH, [stop('si')])
    module, method = (insurance,'current_login') if change_first else (payroll,'_accumulate_tax_ledger')
    original = getattr(module, method)

    async def pause(*args, **kwargs):
        result = await original(*args, **kwargs)
        db = args[1] if change_first else args[0]
        holder.append(await db.scalar(text('SELECT pg_backend_pid()')))
        entered.set()
        await asyncio.wait_for(release.wait(), 30)
        return result

    async def observe_wait():
        while True:
            async with case.factory() as db:
                waiter = await db.scalar(text("""SELECT pid FROM pg_stat_activity
                    WHERE datname=current_database() AND wait_event_type='Lock'
                    AND :holder=ANY(pg_blocking_pids(pid)) LIMIT 1"""), dict(holder=holder[0]))
            if waiter:
                assert waiter != holder[0]
                return
            await asyncio.sleep(.02)

    async def change():
        return await case.b.post(ROOT+'/insurance/monthly-changes', json=form)

    before = await statement(case)
    with monkeypatch.context() as patch:
        patch.setattr(module, method, pause)
        calls = []
        try:
            calls.append(asyncio.create_task(change() if change_first else lock(case)))
            await asyncio.wait_for(entered.wait(), 15)
            calls.append(asyncio.create_task(lock(case) if change_first else change()))
            await asyncio.wait_for(observe_wait(), 15)
        finally:
            release.set()
            results = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 25)
    assert all(not isinstance(r,BaseException) for r in results)
    assert [r.status_code for r in results] == ([201,409] if change_first else [200,201])
    state = await statement(case)
    if change_first:
        assert state == before and results[1].json()['code'] == 'PAYROLL_INSURANCE_CHANGED'
        assert (await case.retrial(0)).status_code == (await lock(case)).status_code == 200
        state = await statement(case)
        assert state['detail']['si_employee'] == 0 and state['tax'][0]['cumulative_special_deduction'] == 100
    else:
        assert state['detail']['si_employee'] == 500 and state['tax'][0]['cumulative_special_deduction'] == 600
        assert (await lock(case)).json()['idempotent']
        assert await statement(case) == state
