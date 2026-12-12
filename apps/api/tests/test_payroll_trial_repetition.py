"""PAY-G16 同一工资方案反复试算，按任务、员工和明细分别核对。"""
import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollMonthStart, PayrollTask, TaxLedger
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import payroll_transactions


@pytest.mark.asyncio
async def test_repeated_trials_keep_one_detail_and_no_tax_posting(payroll_transactions):
    s = payroll_transactions
    worker = await role_login(s, ['payroll:read', 'payroll:write', 'payroll:calculate'],
                              {'payroll:view_amount': {'payroll': 'visible'}})
    other, signed_in = await s.login()
    assert signed_in.status_code == 200 and other.cookies['session_id'] != worker.cookies['session_id']
    task = s.tids[0]
    payload = {'period': '2026-11', 'scheme_id': s.schemes[0], 'employee_ids': [s.eid]}

    async def read_single(client):
        response = await client.get(f'/api/v1/payroll/tasks/{task}/details')
        assert response.status_code == 200 and response.json()['total'] == 1
        [row] = response.json()['items']
        assert row['status'] == 'draft' and row['employee_id'] == s.eid
        assert Decimal(row['gross_pay']) == 100000 and Decimal(row['net_pay']) == 92480
        async with s.factory() as db:
            [batch] = (await db.scalars(select(PayrollTask).where(
                PayrollTask.scheme_id == s.schemes[0], PayrollTask.period == '2026-11'))).all()
            assert batch.id == task and batch.employee_count == 1 and batch.status == 'calculated'
            [detail] = (await db.scalars(select(PayrollDetail).where(PayrollDetail.task_id == task))).all()
            assert (detail.id, detail.employee_id, detail.tax, detail.net_pay) == (row['id'], s.eid, 6920, 92480)
            lines = (await db.execute(select(PayrollDetailItem.item_code, PayrollDetailItem.amount)
                        .where(PayrollDetailItem.detail_id == detail.id).order_by(PayrollDetailItem.item_code))).all()
            assert lines == [('BASE', 100000), ('SIHF', 600)]
            assert await db.get(PayrollMonthStart, (s.eid, '2026-11')) is not None
            assert await db.scalar(select(TaxLedger).where(TaxLedger.employee_id == s.eid)) is None
            return batch.idempotency_key, detail.id

    async def calculate(client):
        result = await client.post('/api/v1/payroll/calculate', json=payload)
        assert result.status_code == 200
        value = result.json()
        assert value['reused_task'] and value['task_id'] == task and value['employee_count'] == 1
        assert Decimal(value['total_tax']) == 6920 and Decimal(value['total_net']) == 92480

    before = await read_single(worker)
    await calculate(worker)
    assert await read_single(other) == before
    # 两个独立登录同时重试。等两个请求都结束，再核对保存结果。
    outcomes = await asyncio.gather(calculate(worker), calculate(other), return_exceptions=True)
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
    reader, result = await s.login()
    assert result.status_code == 200 and reader.cookies['session_id'] not in {
        worker.cookies['session_id'], other.cookies['session_id']}
    assert await read_single(reader) == before
