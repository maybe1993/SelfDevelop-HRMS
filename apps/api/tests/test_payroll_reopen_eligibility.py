"""隔离库逐人重开预检，沿用实际登录与工资读取权限。"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from fastapi import Request
import pytest
from sqlalchemy import delete, select

from app.api.deps import Forbidden, get_current_principal
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollTask, PayslipIssue, SalaryScheme
from app.models.payroll_bank import PayrollBankExport, PayrollBankExportLine
from app.models.secondment import EmployeeSecondment
from app.services import payroll_reopen_eligibility
from app.services.payroll_month_start import record_payroll_month_starts
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_bank_exports import bank, form, history, path  # noqa: F401

AMOUNTS = {'payroll:view_amount': {'payroll': 'visible'}}


async def principal_for(db, client):
    cookie = client.cookies['session_id']
    request = Request({'type': 'http', 'headers': [(b'cookie', f'session_id={cookie}'.encode())]})
    return await get_current_principal(request, db)


async def preview(s, client, employee_ids, task_id=None):
    async with s.factory() as db:
        principal = await principal_for(db, client)
        assert not principal.is_super
        return await payroll_reopen_eligibility.preview_payroll_reopen(
            db, principal, s.task_id if task_id is None else task_id, employee_ids,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize('later_task, later_detail', [('calculated', 'draft'), ('locked', 'locked')])
async def test_next_month_blocks_only_that_employee_and_ignores_original_records_and_later_month(
    bank, later_task, later_detail,
):
    s = bank
    candidate, blocked = s.cd_people
    for employee, number in zip(s.cd_people, ('000000046503300', '000000046504400'), strict=True):
        assert (await s.a.put(path(employee), json=form(number))).status_code == 200
    assert (await s.a.post(history(s))).status_code == 200

    async with s.factory.begin() as db:
        detail = await db.scalar(select(PayrollDetail).where(
            PayrollDetail.task_id == s.task_id, PayrollDetail.employee_id == candidate,
        ))
        detail_id = detail.id
        assert await db.scalar(select(PayrollAdjustment.id).where(PayrollAdjustment.detail_id == detail_id))
        detail.status = 'adjusted'
        other_scheme = SalaryScheme(code=uuid4().hex, name='另一个试算方案', effective_from=date(2026, 1, 1))
        db.add(other_scheme)
        await db.flush()
        scheme_id = other_scheme.id
        december = PayrollTask(period='2026-12', scheme_id=scheme_id, status='calculated',
                               idempotency_key=uuid4().hex)
        january = PayrollTask(period='2027-01', scheme_id=scheme_id, status=later_task,
                              idempotency_key=uuid4().hex)
        db.add_all([december, january])
        await db.flush()
        task_ids = (december.id, january.id)
        db.add_all([
            PayrollDetail(task_id=december.id, employee_id=blocked, period=december.period),
            PayrollDetail(task_id=january.id, employee_id=candidate, period=january.period, status=later_detail),
        ])
        await db.flush()
        for task_id in task_ids:
            await record_payroll_month_starts(db, task_id)

    try:
        assert (await s.a.post(f'/api/v1/payroll/details/{detail_id}/payslip')).status_code == 201
        reader = await role_login(s, ['payroll:read'], AMOUNTS)
        results = await preview(s, reader, [candidate, blocked, candidate])
        assert {result.employee_id: result.status for result in results} == {
            candidate: 'eligible', blocked: 'next_month_started',
        }
        assert [result.detail_id for result in results if result.eligible] == [detail_id]

        async with s.factory() as db:
            assert (await db.get(PayrollDetail, detail_id)).net_pay == Decimal('513.25')
            assert (await db.get(PayrollDetail, detail_id)).status == 'adjusted'
            assert await db.scalar(select(PayslipIssue.id).where(PayslipIssue.detail_id == detail_id))
            assert await db.scalar(select(PayrollAdjustment.id).where(PayrollAdjustment.detail_id == detail_id))
            assert await db.scalar(select(PayrollBankExportLine.export_id).where(
                PayrollBankExportLine.detail_id == detail_id,
            ).join(PayrollBankExport, PayrollBankExport.id == PayrollBankExportLine.export_id)
                .where(PayrollBankExport.task_id == s.task_id))
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollTask).where(PayrollTask.id.in_(task_ids)))
            await db.execute(delete(SalaryScheme).where(SalaryScheme.id == scheme_id))


@pytest.mark.asyncio
async def test_selection_filters_out_of_scope_rows_before_reading_month_start(bank, monkeypatch):
    s = bank
    own_department, outside = s.cd_people
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    reader = await role_login(s, ['payroll:read'], AMOUNTS)

    query = payroll_reopen_eligibility.employees_with_started_next_payroll_month
    queried = []

    async def record_visible_ids(db, period, ids):
        queried.append(set(ids))
        return await query(db, period, ids)

    monkeypatch.setattr(payroll_reopen_eligibility, 'employees_with_started_next_payroll_month', record_visible_ids)
    result = await preview(s, reader, [own_department, outside, -1])
    assert [(row.employee_id, row.status) for row in result] == [(own_department, 'eligible')]
    assert await preview(s, reader, [outside]) == []
    assert await preview(s, reader, [-1]) == []
    assert await preview(s, reader, [own_department], task_id=-1) == []
    assert queried == [{own_department}]

    async with s.factory.begin() as db:
        loan = EmployeeSecondment(
            employee_id=own_department, home_department_id=s.cd_departments[0],
            host_department_id=s.cd_departments[1], start_date=date(2026, 11, 10),
            end_date=date(2026, 11, 12), reason='演示借调工资按整单授权', created_by=s.aid,
        )
        db.add(loan)
        await db.flush()
        loan_id = loan.id
    try:
        assert await preview(s, reader, [own_department]) == []
        assert queried == [{own_department}]
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(EmployeeSecondment).where(EmployeeSecondment.id == loan_id))


@pytest.mark.asyncio
@pytest.mark.parametrize('permissions, fields, rejected_permission', [
    (['portal:access'], AMOUNTS, 'payroll:read'),
    (['payroll:read'], {}, 'payroll:view_amount'),
])
async def test_preview_requires_existing_read_and_amount_grants(bank, permissions, fields, rejected_permission):
    reader = await role_login(bank, permissions, fields)
    with pytest.raises(Forbidden) as error:
        await preview(bank, reader, bank.cd_people)
    assert error.value.permission == rejected_permission


@pytest.mark.asyncio
async def test_draft_or_mismatched_rows_are_ineligible_and_unknown_payroll_month_needs_review(bank):
    s = bank
    employee = s.cd_people[0]
    reader = await role_login(s, ['payroll:read'], AMOUNTS)
    async with s.factory.begin() as db:
        task = await db.get(PayrollTask, s.task_id)
        task.status = 'calculated'
    assert await preview(s, reader, [employee]) == []
    async with s.factory.begin() as db:
        task = await db.get(PayrollTask, s.task_id)
        task.status = 'locked'
        task.period = '旧期间'
    assert await preview(s, reader, [employee]) == []
    async with s.factory.begin() as db:
        detail = await db.scalar(select(PayrollDetail).where(
            PayrollDetail.task_id == s.task_id, PayrollDetail.employee_id == employee,
        ))
        detail.period = '旧期间'
    result = await preview(s, reader, [employee])
    assert len(result) == 1 and result[0].status == 'period_needs_review' and not result[0].eligible
