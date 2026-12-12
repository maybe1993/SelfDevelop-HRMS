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
from tests.test_annual_opening_reviews_api import form
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions
from tests.test_annual_payroll_api import annual_api, plan, trial, lock, get_detail, december
from tests.test_legacy_payroll_document_links import setup, attach
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_confirmed_annual_wage_deducted_once_and_stale_confirmation_stops_lock(annual_api):
    s = annual_api
    s.lp_prefix = 'History-' + uuid4().hex[:12]
    s.link_documents = []
    s.review_path = f'/api/v1/hr/employees/{s.eid}/annual-opening-sources/reviews'
    s.native_api_path = s.review_path.removesuffix('reviews') + 'native'
    try:
        async with s.factory.begin() as db:
            employee = await db.get(Employee, s.eid)
            employee.hire_date = datetime(2026, 9, 1, tzinfo=timezone.utc)
        await plan(s, opening=dict(through_period='2026-09', paid_annual='150', pending_deductions=[]))
        # 不得只根据手填的已发合计计算。
        assert (await trial(s)).status_code == 409
        source, document, positions, _, _ = await setup(s)
        await attach(s, source, document, positions)
        assert (await trial(s)).status_code == 409
        specialist = await role_login(s, ['payroll:read', 'salary:write'], {'payroll:view_amount': {'payroll':'visible'}})

        async def confirm():
            data = await form(s, specialist)
            response = await specialist.post(s.review_path, params={'year':2026}, json=dict(data, adopt_for_payroll=True))
            assert response.status_code == 201, response.text
            return response.json()['review']

        first = await confirm()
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
