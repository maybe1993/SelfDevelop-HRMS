"""原月迟报计件的现有调整功能。只验证隔离库内净额、代发文件和工资条。"""
from decimal import Decimal
from secrets import token_urlsafe

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.models.payroll import PayrollAdjustment, PayslipIssue
from app.models.payroll_bank import PayrollBankAccount, PayrollBankExport, PayrollBankExportLine
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_monthly_salary_rate_segments_flow import statement
from tests.test_payroll_bank_exports import form, workbook
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_piecework import ROOT as PIECEWORK, approve, counts, payload, piecework_state, set_piecework_price, submit
from tests.test_piecework_prices import detail as piecework_detail
from tests.test_piecework_prices import input_row, pricing, quote


PAYROLL = '/api/v1/payroll'
PERIOD = '2026-11'
MONEY = {'payroll:view_amount': {'payroll': 'visible', 'piecework': 'visible'}}


def json_ok(response, status=200):
    assert response.status_code == status, response.text[:300]
    return response.json()


@pytest.mark.asyncio
async def test_late_piecework_supplement_preserves_locked_origin_and_payment_amount(pricing, monkeypatch):
    s = pricing
    monkeypatch.setattr(get_settings(), 'PAYROLL_BANK_KEY', SecretStr(token_urlsafe(48)))
    november = await set_piecework_price(s, '5', project=s.project, period=PERIOD, department_id=s.did)
    await set_piecework_price(s, '8', project=s.project, period='2026-12', department_id=s.did)
    recorded = input_row(s.project, '10', production_month=PERIOD, department_id=s.did, price_id=november['id'])
    version = await submit(s, payload(s, rows=[recorded]))
    json_ok(await approve(s, version))
    task_id = json_ok(await s.retrial(0))['task_id']
    assert task_id == s.tids[0]
    json_ok(await s.a.post(f'{PAYROLL}/tasks/{task_id}/lock', json={}))
    locked = await statement(s)
    original = locked['detail']
    detail_id = original['id']
    detail_path = f'{PAYROLL}/details/{detail_id}'
    exports_path = f'{PAYROLL}/tasks/{task_id}/bank-exports'
    own_path = f'{PAYROLL}/my/payslips/{detail_id}'
    assert locked['task']['status'] == original['status'] == 'locked'
    assert locked['lines']['PIECE']['amount'] == Decimal('50.00')
    assert original['piecework_payroll_basis']['version_id'] == version

    try:
        prior = json_ok(await s.b.get(detail_path))
        assert prior['period'] == PERIOD and prior['adjustments'] == []
        assert Decimal(prior['final_net_pay']) == original['net_pay']
        adopted_piecework = await piecework_detail(s, version)
        original_counts = await counts(s)

        # 用另一名合成员工的账号实际承担薪资专员职责，其管理部门为产量发生部门。
        json_ok(await patch_user(s.a, s.uid, {'employee_id': s.other_eid}))
        json_ok(await patch_role(s.a, s.rid, {'data_scope_type': 'dept_custom', 'department_ids': [s.did]}))
        permissions = ['payroll:read', 'payroll:adjust', 'payroll:piecework_write']
        clerk = await role_login(s, permissions, MONEY)
        identity = json_ok(await clerk.get('/api/v1/auth/me'))
        assert identity['employee_id'] == s.other_eid and not identity['data_scope_unrestricted']
        assert identity['is_super'] is False and set(identity['permissions']) == set(permissions)

        price = json_ok(await quote(s, period=PERIOD, production_month=PERIOD, client=clerk))
        assert (price['price_id'], price['department_id'], price['production_month'], price['effective_period']) == (
            november['id'], s.did, PERIOD, PERIOD)
        quantity, unit_price = Decimal('3'), Decimal(price['unit_price'])
        assert unit_price == Decimal('5.00')
        # 演示资料已由薪资专员核定 15 元实发差额。系统原调整功能直接登记该金额。
        net_supplement = quantity * unit_price
        assert net_supplement == Decimal('15.00')
        intended_net = original['net_pay'] + net_supplement

        amended = payload(s, rows=[{**recorded, 'quantity': '13'}])
        amended['entries'][0]['expected_version_id'] = version
        denied = await clerk.post(PIECEWORK + '/batches', json=amended)
        assert denied.status_code == 409 and '工资调整单' in denied.json()['message']
        verifier, auth = await s.login(is_admin=True)
        assert auth.status_code == 200
        assert json_ok(await verifier.get(detail_path)) == prior
        assert await piecework_detail(s, version, client=verifier) == adopted_piecework
        assert await counts(s) == original_counts and await statement(s) == locked

        reason = f'{PERIOD} 计件甲部迟报 {quantity} 件，原价 {unit_price:.2f} 元，已核定实发差额'
        adjustment_request = {'adjust_type': 'supplement', 'amount': f'{net_supplement:.2f}',
                              'reason': reason, 'expected_last_adjustment_id': 0}
        saved = json_ok(await clerk.post(detail_path + '/adjustments', json=adjustment_request), 201)
        assert saved['detail_id'] == detail_id and Decimal(saved['amount']) == net_supplement
        assert saved['adjust_type'] == 'supplement'
        repeated = await clerk.post(detail_path + '/adjustments', json=adjustment_request)
        assert repeated.status_code == 409 and repeated.json()['code'] == 'PAYROLL_ADJUSTMENT_CHANGED'

        # 生成演示代发文件，用其金额核对应用内应发指令。
        demo_account = '000000046503300'
        json_ok(await s.a.put(f'{PAYROLL}/bank-accounts/{s.eid}', json=form(demo_account)))
        exported = await s.a.post(exports_path)
        bank_row, = workbook(exported)
        assert bank_row[1] == demo_account and Decimal(str(bank_row[2])) == intended_net

        json_ok(await s.a.post(detail_path + '/payslip', json={}), 201)
        json_ok(await patch_user(s.a, s.uid, {'employee_id': s.eid}))
        employee = await role_login(s, ['portal:access'], {})
        personal = json_ok(await employee.get(own_path))
        assert personal['period'] == PERIOD and personal['acknowledged'] is False
        assert Decimal(personal['net_pay']) == original['net_pay']
        assert Decimal(personal['final_net_pay']) == intended_net
        assert personal['adjustments'] == [{'type': 'supplement', 'amount': saved['amount'], 'reason': reason}]
        assert json_ok(await employee.post(own_path + '/acknowledge', json={}))['acknowledged'] is True

        independent, auth = await s.login(is_admin=True)
        assert auth.status_code == 200 and independent.cookies['session_id'] != verifier.cookies['session_id']
        details = json_ok(await independent.get(detail_path))
        assert details['status'] == 'adjusted' and Decimal(details['final_net_pay']) == intended_net
        for key in ('gross_pay', 'si_employee', 'hf_employee', 'tax', 'net_pay', 'items', 'piecework_explanation'):
            assert details[key] == prior[key]
        assert details['adjustments'] == [
            {'id': saved['id'], 'type': 'supplement', 'amount': saved['amount'], 'reason': reason, 'status': 'pending'}]
        exported_item, = json_ok(await independent.get(exports_path))['items']
        assert exported_item['people'] == 1 and Decimal(str(exported_item['total_amount'])) == intended_net
        bank_line, = json_ok(await independent.get(f'{exports_path}/{exported_item["id"]}/lines'))['items']
        assert bank_line['detail_id'] == detail_id and Decimal(str(bank_line['net_pay'])) == intended_net
        assert await piecework_detail(s, version, client=independent) == adopted_piecework
        assert await counts(s) == original_counts

        current = await statement(s)
        assert current == {**locked, 'detail': {
            **original, 'status': 'adjusted', 'updated_at': current['detail']['updated_at']}}
        async with s.factory() as db:
            adjustment, = (await db.scalars(select(PayrollAdjustment).where(
                PayrollAdjustment.detail_id == detail_id))).all()
            assert (adjustment.id, adjustment.amount, adjustment.tax_effect, adjustment.status) == (
                saved['id'], net_supplement, Decimal('0'), 'pending')
    finally:
        async with s.factory.begin() as db:
            export_ids = select(PayrollBankExport.id).where(PayrollBankExport.task_id == task_id)
            await db.execute(delete(PayrollBankExportLine).where(PayrollBankExportLine.export_id.in_(export_ids)))
            await db.execute(delete(PayrollBankExport).where(PayrollBankExport.task_id == task_id))
            await db.execute(delete(PayrollBankAccount).where(PayrollBankAccount.employee_id == s.eid))
            await db.execute(delete(PayslipIssue).where(PayslipIssue.detail_id == detail_id))
            await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id == detail_id))
