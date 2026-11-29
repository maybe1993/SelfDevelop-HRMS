"""实际工资入口：年度重置、免税收入、旧台账核对及倒序保护。"""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models.attendance import ShiftSchedule, PunchRecord
from app.models.payroll import PayrollDetail, SalaryItem, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput
from app.models.system import Employee
from tests.test_payroll_transactions import accounts, payroll_transactions


async def detail(s, task_id):
    async with s.factory() as db:
        return (await db.execute(select(PayrollDetail).where(PayrollDetail.task_id == task_id))).scalar_one()


@pytest.mark.asyncio
async def test_non_taxable_income_keeps_gross_and_tax_free_separate(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        db.add(SalaryItem(scheme_id=s.schemes[0], code='FREE', name='合成免税收入', formula='20000', item_type='income', taxable=False))
        await db.commit()
    result = await s.retrial(0)
    assert result.status_code == 200, result.text
    row = await detail(s, s.tids[0])
    assert row.gross_pay == D('120000') and row.taxable_income == D('100000')
    assert row.tax == D('6920') and row.net_pay == D('112480')
    assert (await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).status_code == 200
    async with s.factory() as db:
        ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
        assert ledger.cumulative_income == D('120000') and ledger.cumulative_tax_free == D('20000')
        assert ledger.cumulative_tax_paid == D('6920')


@pytest.mark.asyncio
async def test_legacy_ledger_needs_matching_opening_before_adoption(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        employee = await db.get(Employee, s.eid)
        employee.hire_date = datetime(2025, 1, 1, tzinfo=timezone.utc)
        db.add(TaxLedger(employee_id=s.eid, tax_year=2026, cumulative_income=D('15000'),
                         cumulative_special_deduction=D('1000'), cumulative_tax_paid=D('300'), months_paid=10))
        original = (await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))).scalar_one()
        params = deepcopy(original.parameters); pid = original.policy_id
        await db.commit()
    refused = await s.retrial(0)
    assert refused.status_code == 404 and '原台账不一致' in refused.json()['message'], refused.text
    assert (await detail(s, s.tids[0])).tax == D('6920')
    async with s.factory() as db:
        old = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
        assert old.cumulative_income == D('15000') and old.cumulative_tax_paid == D('300') and old.tax_basis is None and old.cumulative_tax_free is None
    params['opening'].update(cumulative_income='15000', cumulative_tax_free='500',
                             cumulative_special_deduction='1000', cumulative_tax_paid='300', months_paid=10)
    saved = await s.a.post('/api/v1/payroll/tax/inputs', json=dict(employee_id=s.eid, period='2026-11', policy_id=pid, parameters=params, reason='逐项核对合成旧累计'))
    assert saved.status_code == 201, saved.text
    result = await s.retrial(0)
    assert result.status_code == 200, result.text
    row = await detail(s, s.tids[0])
    assert row.tax == D('2970') and row.net_pay == D('96430')
    locked = await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})
    assert locked.status_code == 200, locked.text
    async with s.factory() as db:
        ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
        assert ledger.cumulative_income == D('115000') and ledger.cumulative_tax_free == D('500')
        assert ledger.cumulative_special_deduction == D('1600') and ledger.cumulative_tax_paid == D('3270')
        assert ledger.version == 2 and ledger.months_paid == 11


@pytest.mark.asyncio
async def test_later_ledger_month_blocks_earlier_payroll_without_overwrite(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        db.add(TaxLedger(employee_id=s.eid, tax_year=2026, cumulative_income=D('120000'),
                         cumulative_tax_paid=D('10000'), months_paid=12, cumulative_tax_free=D('0'),
                         tax_basis={'version': 1, 'period': '2026-12'}))
        await db.commit()
    result = await s.retrial(0)
    assert result.status_code == 404 and '不能倒序' in result.json()['message'], result.text
    assert (await detail(s, s.tids[0])).tax == D('6920')
    async with s.factory() as db:
        ledger = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid))).scalar_one()
        assert ledger.cumulative_income == D('120000') and ledger.cumulative_tax_paid == D('10000') and ledger.months_paid == 12 and ledger.version == 1


@pytest.mark.asyncio
async def test_new_year_uses_new_explicit_opening_and_keeps_last_year(payroll_transactions):
    s = payroll_transactions
    assert (await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).status_code == 200
    async with s.factory() as db:
        shift = (await db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id == s.eid).limit(1))).scalar_one()
        for n in range(31):
            day=date(2027,1,1)+timedelta(days=n)
            db.add(ShiftSchedule(employee_id=s.eid, work_date=day, shift_id=shift.shift_id))
            db.add_all([PunchRecord(employee_id=s.eid,work_date=day,punch_type=side,punch_minute=minute,
                source_system='csv',external_id=f'year-tax-{s.eid}-{day}-{side}',content_hash='a'*64)
                for side,minute in [('punch_in',540),('punch_out',1080)]])
        source = (await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))).scalar_one()
        params = deepcopy(source.parameters); pid = source.policy_id
        await db.commit()
    refreshed = await s.a.post('/api/v1/attendance/calculate', json=dict(start_date='2027-01-01', end_date='2027-01-31', employee_ids=[s.eid]))
    assert refreshed.status_code == 200, refreshed.text
    body = dict(period='2027-01', scheme_id=s.schemes[0], employee_ids=[s.eid])
    refused = await s.a.post('/api/v1/payroll/calculate', json=body)
    assert refused.status_code == 404 and '个税资料尚未核对' in refused.json()['message'], refused.text
    saved = await s.a.post('/api/v1/payroll/tax/inputs', json=dict(employee_id=s.eid, period='2027-01', policy_id=pid, parameters=params, reason='明确核对新年度期初为0'))
    assert saved.status_code == 201, saved.text
    result = await s.a.post('/api/v1/payroll/calculate', json=body)
    assert result.status_code == 200, result.text
    row = await detail(s, result.json()['task_id'])
    assert row.tax == D('6920') and row.net_pay == D('92480')
    assert row.tax_snapshot['employment']['months'] == 1 and row.tax_snapshot['ledger_before'] is None
    assert (await s.a.post(f'/api/v1/payroll/tasks/{result.json()["task_id"]}/lock', json={})).status_code == 200
    async with s.factory() as db:
        ledgers = (await db.execute(select(TaxLedger).where(TaxLedger.employee_id == s.eid).order_by(TaxLedger.tax_year))).scalars().all()
        assert [x.tax_year for x in ledgers] == [2026, 2027]
        assert all(x.cumulative_income == D('100000') and x.cumulative_tax_paid == D('6920') and x.version == 1 for x in ledgers)
        assert [x.months_paid for x in ledgers] == [11, 1]
