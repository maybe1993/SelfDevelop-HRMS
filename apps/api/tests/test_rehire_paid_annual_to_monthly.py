"""同月返聘改为月薪。上月年度款已发清，保留离职月垫付款和已确认的原工资条。"""
from datetime import date, datetime, timezone
from decimal import Decimal as D

import pytest
from sqlalchemy import delete

from app.models.hr import LifecycleEvent
from app.models.system import Employee
from app.services.annual_payment_ledger import history
from tests.rbac_client import patch_user
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import (
    annual_api, plan, record_yearly_pay_departure, prepare_31_day_month, trial, december, get_detail,
)
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_annual import clean_reopen, initial_lock, reopen, detail_view


@pytest.mark.asyncio
async def test_paid_annual_rehire_monthly_keeps_advance_and_acknowledged_statement(annual_api):
    s = annual_api
    employee_path = f'/api/v1/hr/employees/{s.eid}'
    async with clean_reopen(s):
        try:
            async with s.factory.begin() as db:
                employee = await db.get(Employee, s.eid)
                employee.hire_date = datetime(2026, 10, 1, tzinfo=timezone.utc)
            await plan(s, [dict(month=10, ratio='1')])
            await record_yearly_pay_departure(s, date(2026, 10, 1))
            await prepare_31_day_month(s, '2026-10')
            october = await initial_lock(s, '2026-10')
            assert october.gross_pay == D('16666.67')
            old = await initial_lock(s)
            assert old.gross_pay == old.net_pay == 0
            assert old.si_employee == 500 and old.hf_employee == 100
            issued = await s.a.post(f'/api/v1/payroll/details/{old.id}/payslip')
            assert issued.status_code == 201, issued.text
            assert (await patch_user(s.a, s.uid, dict(employee_id=s.eid))).status_code == 200
            worker = await role_login(s, ['portal:access'], {})
            path = f'/api/v1/payroll/my/payslips/{old.id}'
            assert (await worker.post(path + '/acknowledge')).status_code == 200
            original_slip = (await worker.get(path)).json()
            assert original_slip['acknowledged']
            returned = await s.a.post(employee_path + '/lifecycle', json=dict(
                action='rehire', effective_date='2026-11-16', reason='同月按月薪返聘'))
            assert returned.status_code == 200, returned.text
            profiles = await s.a.get(employee_path + '/salary-profiles')
            saved = await s.a.put(employee_path + '/salary-profile', json=dict(
                expected_configuration_token=profiles.json()['configuration_token'],
                effective_from='2026-11-16', annual_salary=None, monthly_salary='17400',
                annual_payout_mode='monthly', monthly_payout_ratio='1'))
            assert saved.status_code == 200, saved.text
            current, reader = await reopen(s, old)
            assert current.gross_pay == 8700 and current.net_pay == current.gross_pay - current.tax
            assert current.si_employee == 500 and current.hf_employee == 100
            detail = await detail_view(reader, current.id)
            explanation = detail['annual_explanation']
            assert D(explanation['concentrated_amount']) == D(explanation['carry_total']) == 0
            assert {row['category']: D(row['amount']) for row in explanation['prior_advances']} == {
                'social_insurance': D(500), 'housing_fund': D(100)}
            assert [D(line['amount']) for line in detail['items'] if line['code'] == 'SIHF'] == [0]
            assert (await reader.post(f'/api/v1/payroll/details/{current.id}/payslip')).status_code == 201
            other_login = await role_login(s, ['portal:access'], {})
            assert (await other_login.get(path)).json() == original_slip
            revised = await other_login.get(f'/api/v1/payroll/my/payslips/{current.id}')
            assert revised.status_code == 200 and not revised.json()['acknowledged']
            assert revised.json()['annual_explanation'] == explanation
            async with s.factory() as db:
                state = await history(db, s.eid, 2026)
                assert state['paid'] == state['carry'] == 0
                assert state['prior_terms'][0]['paid'] == D('16666.67')
            archive = await reader.get(f'/api/v1/payroll/annual-balances/{s.eid}', params={'prior_period': '2026-11'})
            assert archive.status_code == 200 and archive.json()['can_review']
            assert sum(D(line['remaining']) for line in archive.json()['state']['balances']) == 600
            await december(s)
            next_month = await trial(s, period='2026-12')
            assert next_month.status_code == 200, next_month.text
            draft = await get_detail(s, next_month.json()['task_id'])
            assert draft.gross_pay == 17400 and draft.net_pay == 17400 - draft.tax - 600
        finally:
            async with s.factory.begin() as db:
                await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id == s.eid))
