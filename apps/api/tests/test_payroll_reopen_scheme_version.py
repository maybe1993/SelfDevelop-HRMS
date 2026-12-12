"""PAY-G20，方案换版后，旧工资沿用原方案，后续月份能选择新版本。"""
import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryScheme
from tests.test_annual_payroll_api import prepare_31_day_month
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_reopen_relock import (
    TRIAL_GRANTS, VISIBLE, change_salary, lock_request, register, relock_case, save_trial,
)
from tests.test_payroll_transactions import accounts, payroll_transactions


ROOT = '/api/v1/payroll'


def read(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


async def evidence(s, task_id, detail_id):
    async with s.factory() as db:
        task = await db.get(PayrollTask, task_id)
        detail = await db.get(PayrollDetail, detail_id)
        assert detail.task_id == task.id and detail.employee_id == s.eid
        values = (await db.execute(select(
            PayrollDetailItem.item_code, PayrollDetailItem.formula_used,
            PayrollDetailItem.amount, PayrollDetailItem.rule_version,
        ).where(PayrollDetailItem.detail_id == detail.id).order_by(PayrollDetailItem.item_code))).all()
        return task.rule_snapshot, task.rule_version, detail.gross_pay, values


@pytest.mark.asyncio
async def test_revise_with_original_scheme_then_use_selected_new_version_once(relock_case):
    s, original, base = relock_case
    async with s.factory() as db:
        scheme = await db.get(SalaryScheme, s.schemes[0])
        code = scheme.code
    before = await evidence(s, original.task_id, original.id)
    assert before[1:] == ('v1', 100000, [('BASE', 'base_salary', 100000, 'v1'),
                                         ('SIHF', 'si_employee + hf_employee', 600, 'v1')])
    worker = await role_login(s, [*TRIAL_GRANTS, 'payroll:write', 'payroll:lock'], VISIBLE)
    path = ROOT + '/schemes'
    form = dict(code=code, name='第二版工资', effective_from='2026-11-01')
    for invalid in ('', '   ', 'A' * 17):
        rejected = await worker.post(path, json={**form, 'version': invalid})
        assert rejected.status_code == 422
    reader, signed = await s.login()
    assert signed.status_code == 200 and reader.cookies['session_id'] != worker.cookies['session_id']
    assert [v['id'] for v in read(await reader.get(path)) if v['code'] == code] == [s.schemes[0]]

    sid = read(await worker.post(path, json={**form, 'version': ' v2 '}), 201)['id']
    s.schemes.append(sid)
    assert sorted(v['version'] for v in read(await reader.get(path)) if v['code'] == code) == ['v1', 'v2']
    for item, name, formula, kind in [('BASE', '新版工资', 'base_salary + 2000', 'income'),
                                      ('SIHF', '个人缴费', 'si_employee + hf_employee', 'deduction')]:
        read(await worker.post(f'{path}/{sid}/items', json=dict(
            code=item, name=name, formula=formula, item_type=kind)), 201)
    read(await worker.post(f'{path}/{sid}/publish', json={}))

    entry = await register(worker, base, s.eid, 'review-version')
    await change_salary(s, '110000')
    trial = f'{base}/revisions/{entry["id"]}/trial'
    saved = await save_trial(worker, trial, s.eid, 'review-v1')
    assert Decimal(saved['proposed']['gross_pay']) == 110000
    receipt = read(await worker.post(trial + '/lock', json=lock_request(saved, 'keep-v1')))
    assert Decimal(receipt['net_difference']) == 9000 and receipt['payment_status'] == 'unconfirmed'
    replacement = receipt['replacement_detail_id']
    assert (await evidence(s, original.task_id, replacement))[1:] == (
        'v1', 110000, [('BASE', 'base_salary', 110000, 'v1'), ('SIHF', 'si_employee + hf_employee', 600, 'v1')])
    revised = read(await reader.get(f'{ROOT}/details/{replacement}'))
    assert next(line['formula'] for line in revised['items'] if line['code'] == 'BASE') == 'base_salary'

    await prepare_31_day_month(s, '2026-12')
    data = dict(period='2026-12', scheme_id=sid, employee_ids=[s.eid])
    result = read(await worker.post(ROOT + '/calculate', json=data))
    tid = result['task_id']
    assert not result['reused_task']
    [row] = read(await reader.get(f'{ROOT}/tasks/{tid}/details'))['items']
    current = await evidence(s, tid, row['id'])
    assert json.loads(current[0])['scheme_version'] == 'v2'
    assert current[1:] == ('v2', 112000, [('BASE', 'base_salary + 2000', 112000, 'v2'),
                                          ('SIHF', 'si_employee + hf_employee', 600, 'v2')])
    repeated = read(await worker.post(ROOT + '/calculate', json=data))
    assert repeated['task_id'] == tid and repeated['reused_task']
    assert (await evidence(s, tid, row['id']))[1:] == current[1:]
    assert await evidence(s, original.task_id, original.id) == before


@pytest.mark.asyncio
async def test_locked_salary_explains_both_options_and_keeps_original(relock_case):
    s, original, _ = relock_case
    permissions = {r['code']: r['description'] for r in read(await s.a.get('/api/v1/rbac/permissions'))}
    assert '办理工资重开' in permissions['payroll:lock'] and '不可逆' not in permissions['payroll:lock']
    assert '逐笔确认' in permissions['payroll:adjust']
    worker = await role_login(s, ['payroll:read', 'payroll:calculate'], VISIBLE)
    before = await evidence(s, original.task_id, original.id)
    response = await worker.post(ROOT + '/calculate', json={
        'period': original.period, 'scheme_id': s.schemes[0], 'employee_ids': [s.eid]})
    message = read(response, 404)['message']
    assert all(label in message for label in ('下月工资', '按人', '重开', '调整单', '补发或扣回'))
    reader, signed = await s.login()
    assert signed.status_code == 200 and reader.cookies['session_id'] != worker.cookies['session_id']
    [row] = read(await reader.get(f'{ROOT}/tasks/{original.task_id}/details'))['items']
    assert row['id'] == original.id and row['status'] == 'locked'
    assert Decimal(row['net_pay']) == original.net_pay
    assert await evidence(s, original.task_id, original.id) == before
