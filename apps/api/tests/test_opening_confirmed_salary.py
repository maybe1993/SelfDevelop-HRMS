"""登记人确认来源后，试算和锁定均按已发金额抵减一次。"""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.annual_opening_review import AnnualOpeningReview
from app.models.legacy_payroll import (
    LegacyPayrollEmployee, LegacyPayrollEmployeeVersion, LegacyPayrollWage, LegacyPayrollWageVersion,
)
from app.models.legacy_payroll_document import LegacyPayrollDocumentCell, LegacyPayrollDocumentLink
from app.models.payroll_source_document import PayrollSourceBlob, PayrollSourceDocument
from app.models.system import Employee
from app.models.payroll import SalaryItem
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from tests.test_annual_recoveries_api import salary
from tests.test_annual_opening_reviews_api import form
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api, plan, trial, lock, get_detail, december
from types import SimpleNamespace
from tests.test_legacy_payroll_document_links import setup, attach
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
@pytest.mark.parametrize('overpaid', [False, True])
async def test_confirmed_annual_wage_deducted_once_and_stale_confirmation_stops_lock(annual_api, overpaid):
    s = annual_api
    s.lp_prefix = 'History-' + uuid4().hex[:12]
    s.link_documents = []
    s.review_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/reviews'
    s.native_api_path = s.review_path.removesuffix('reviews') + 'native'
    try:
        async with s.factory.begin() as db:
            employee = await db.get(Employee, s.eid)
            employee.hire_date = datetime(2026, 9, 1, tzinfo=timezone.utc)
        if overpaid:
            await salary(s, '300')
            async with s.factory.begin() as db:
                db.add_all([SalaryItem(scheme_id=s.schemes[0], code='EXTRA', name='当月其他收入',
                                        formula='2000', item_type='income', calc_order=5),
                            SalaryItem(scheme_id=s.schemes[0], code='RECOVERY', name='年度多发款本期扣回',
                                       formula='annual_overpayment_repayment', item_type='deduction', calc_order=30)])
        specialist = await role_login(s, ['payroll:read', 'salary:write'], {'payroll:view_amount': {'payroll':'visible'}})
        opening = dict(through_period='2026-09', paid_annual='150', pending_deductions=[])
        if overpaid:
            await plan(s, opening=opening)
            # 不得只根据手填的已发合计计算。
            assert (await trial(s)).status_code == 409
        else:
            # 试算完成后才登记历史工资，原计划没有接续月份。
            initial = await trial(s)
            assert initial.status_code == 200, initial.text
            pending_task = initial.json()['task_id']
            original = await get_detail(s, pending_task)
        uploader = SimpleNamespace(factory=s.factory, aid=s.uid, eid=s.eid, lp_prefix=s.lp_prefix,
                                   link_documents=s.link_documents)
        source, document, positions, _, _ = await setup(uploader)
        assert document.created_by == s.uid
        await attach(s, source, document, positions)
        if not overpaid:
            assert (await trial(s)).status_code == 409
            assert (await lock(s, pending_task)).status_code == 409
            untouched = await get_detail(s, pending_task)
            assert untouched.status == original.status and untouched.annual_payroll_basis == original.annual_payroll_basis
            choice = await s.b.get(f'/api/v1/payroll/annual-recoveries/{s.eid}?year=2026')
            assert choice.status_code == 409
            url = f'/api/v1/hr/employees/{s.eid}/annual-payment-plans?year=2026'
            old = (await specialist.get(url)).json()
            assert old['legacy_through'] == '2026-09' and old['opening_required']
            short = await specialist.post(url, json=dict(expected_configuration_token=old['configuration_token'],
                    month_ratios=[dict(month=12,ratio='1')], reason='遗漏九月',
                    opening_balance=dict(opening, through_period='2026-08', paid_annual='0')))
            assert short.status_code == 409
            assert (await s.b.get(url)).json()['items'] == old['items']
            await plan(s, opening=opening)
        assert (await trial(s)).status_code == 409

        async def confirm():
            data = await form(s, specialist)
            response = await specialist.post(s.review_path, params={'year':2026}, json=dict(data, adopt_for_payroll=True))
            assert response.status_code == 201, response.text
            return response.json()['review']

        first = await confirm()
        if overpaid:
            await recover_original(s)
            return
        response = await trial(s)
        assert response.status_code == 200, response.text
        old_task = response.json()['task_id']
        before = await get_detail(s, old_task)
        assert before.annual_payroll_basis['sources']['context']['opening_review']['digest'] == first['digest']
        second = await confirm()
        assert first['digest'] != second['digest']
        refused = await lock(s, old_task)
        assert refused.status_code == 409, refused.text
        check = await get_detail(s, old_task)
        assert check.status == before.status and check.annual_payroll_basis == before.annual_payroll_basis
        result = await trial(s)
        assert result.status_code == 200, result.text
        november = result.json()['task_id']
        locked = await lock(s, november)
        assert locked.status_code == 200, locked.text
        prior = await get_detail(s, november)
        assert prior.gross_pay == 0 and prior.annual_payroll_basis['sources']['context']['opening_review']['review_id'] == second['id']
        await december(s)
        result = await trial(s, period='2026-12')
        assert result.status_code == 200, result.text
        task = result.json()['task_id']
        current = await get_detail(s, task)
        # 9 月起薪，每月 10,000，四个月合计减去已经发放的 150。
        assert current.gross_pay == 39850 and current.net_pay == 39850 - current.tax - 1200
        assert current.annual_payroll_basis['sources']['context']['opening_review']['paid_annual'] == '150.00'
        locked = await lock(s, task)
        assert locked.status_code == 200, locked.text
        assert (await lock(s, task)).json()['idempotent']
        assert (await get_detail(s, november)).annual_payroll_basis == prior.annual_payroll_basis
        assert (await get_detail(s, task)).gross_pay == 39850
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(AnnualRecoveryEvent).where(AnnualRecoveryEvent.employee_id == s.eid))
            await db.execute(delete(AnnualRecoveryRegistration).where(AnnualRecoveryRegistration.employee_id == s.eid))
            for ident in (await db.scalars(select(AnnualOpeningReview.id).where(
                    AnnualOpeningReview.employee_id == s.eid).order_by(AnnualOpeningReview.id.desc()))).all():
                await db.execute(delete(AnnualOpeningReview).where(AnnualOpeningReview.id == ident))
            maps = select(LegacyPayrollEmployee.id).where(LegacyPayrollEmployee.source_system.startswith(s.lp_prefix))
            wages = select(LegacyPayrollWage.id).where(LegacyPayrollWage.mapping_id.in_(maps))
            await db.execute(delete(LegacyPayrollDocumentCell).where(LegacyPayrollDocumentCell.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollDocumentLink).where(LegacyPayrollDocumentLink.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollWageVersion).where(LegacyPayrollWageVersion.wage_id.in_(wages)))
            await db.execute(delete(LegacyPayrollWage).where(LegacyPayrollWage.mapping_id.in_(maps)))
            await db.execute(delete(LegacyPayrollEmployeeVersion).where(LegacyPayrollEmployeeVersion.mapping_id.in_(maps)))
            await db.execute(delete(LegacyPayrollEmployee).where(LegacyPayrollEmployee.id.in_(maps)))
            docs = PayrollSourceDocument.id.in_(s.link_documents)
            digests = list((await db.scalars(select(PayrollSourceDocument.blob_digest).where(docs))).all())
            await db.execute(delete(PayrollSourceDocument).where(docs))
            await db.execute(delete(PayrollSourceBlob).where(PayrollSourceBlob.digest.in_(digests),
                ~PayrollSourceBlob.digest.in_(select(PayrollSourceDocument.blob_digest))))


async def recover_original(s):
    # 当期实际应发 100 元，9 月原工资已发 150。另行核定只收回 40。
    assert (await trial(s)).status_code == 409
    url = f'/api/v1/payroll/annual-recoveries/{s.eid}?year=2026'
    specialist = await role_login(s, ['payroll:read', 'payroll:adjust'], {'payroll:view_amount': {'payroll':'visible'}})
    result = await specialist.get(url)
    assert result.status_code == 200, result.text
    [choice] = result.json()['candidates']
    assert choice['original_period'] == '2026-09' and choice['source_overpayment'] == '50.00'
    assert choice['annual_entitlement'] == '100.00' and choice['annual_paid'] == '150.00'
    data = dict(expected_configuration_token=result.json()['configuration_token'], request_key=uuid4().hex,
                source_id=choice['source_id'], receivable_amount='40.00', effective_period='2026-11',
                reason='核对原工资多发', verification_basis='税款及个人缴费分别核对后收回四十元')
    assert result.json()['latest_locked'] is None
    refused = await specialist.post(url, json=dict(data, effective_period='2026-09'))
    assert refused.status_code == 409 and '处理月份须晚于' in refused.json()['message']
    assert (await s.b.get(url)).json()['books'] == []
    response = await specialist.post(url, json=data)
    assert response.status_code == 201, response.text
    assert (await specialist.post(url, json=data)).json()['idempotent']
    result = await trial(s)
    assert result.status_code == 200, result.text
    task = result.json()['task_id']
    current = await get_detail(s, task)
    assert current.gross_pay == 2000 and current.net_pay == 1360
    assert current.annual_payroll_basis['sources']['recovery']['annual_recovery_total'] == '40.00'
    result = await lock(s, task)
    assert result.status_code == 200, result.text
    assert (await lock(s, task)).json()['idempotent']
    after = await s.b.get(url)
    assert after.status_code == 200, after.text
    [book] = after.json()['books']
    assert book['state']['status'] == 'settled' and not book['source_changed']
    assert len(book['state']['events']) == 1
