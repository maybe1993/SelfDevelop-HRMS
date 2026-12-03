from datetime import date
from decimal import Decimal
from io import BytesIO
from secrets import token_urlsafe

import pytest
import pytest_asyncio
from openpyxl import load_workbook
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update

from app.core.config import get_settings
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollTask, SalaryScheme
from app.models.payroll_bank import PayrollBankAccount, PayrollBankExport, PayrollBankExportLine
from app.models.system import Employee
from tests.rbac_client import patch_role
from tests.test_contract_directory_read_real_role import accounts, contract_directory_reads
from tests.test_insurance_piecework_visibility import role_login

READ = 'payroll:read'
MANAGE = 'payroll:bank_account_manage'
EXPORT = 'payroll:bank_export'
FULL = {'employee:view_bank': {'payroll': 'visible'}, 'payroll:view_amount': {'payroll': 'visible'}}
ROOT = '/api/v1/payroll'


@pytest_asyncio.fixture
async def bank(contract_directory_reads, monkeypatch):
    s = contract_directory_reads
    monkeypatch.setattr(get_settings(), 'PAYROLL_BANK_KEY', SecretStr(token_urlsafe(48)))
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
    async with s.factory.begin() as db:
        scheme = SalaryScheme(code=s.cd_prefix, name='代发演示', effective_from=date(2026,1,1))
        db.add(scheme)
        await db.flush()
        task = PayrollTask(period='2026-11', scheme_id=scheme.id, status='locked', idempotency_key=s.cd_prefix)
        db.add(task)
        await db.flush()
        details = [PayrollDetail(task_id=task.id, employee_id=employee, period=task.period, net_pay=Decimal('513.25'),
                                 status='locked') for employee in s.cd_people]
        db.add_all(details)
        await db.flush()
        db.add(PayrollAdjustment(detail_id=details[0].id, adjust_type='supplement', amount=Decimal('0.50'), reason='演示补发'))
        s.task_id, s.scheme_id = task.id, scheme.id
    yield s
    async with s.factory.begin() as db:
        await db.execute(delete(PayrollBankExportLine).where(PayrollBankExportLine.export_id.in_(
            select(PayrollBankExport.id).where(PayrollBankExport.task_id == s.task_id))))
        await db.execute(delete(PayrollBankExport).where(PayrollBankExport.task_id == s.task_id))
        await db.execute(delete(PayrollBankAccount).where(PayrollBankAccount.employee_id.in_(s.cd_people)))
        await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(
            select(PayrollDetail.id).where(PayrollDetail.task_id == s.task_id))))
        await db.execute(delete(PayrollTask).where(PayrollTask.id == s.task_id))
        await db.execute(delete(SalaryScheme).where(SalaryScheme.id == s.scheme_id))


def path(employee):
    return f'{ROOT}/bank-accounts/{employee}'


def history(s):
    return f'{ROOT}/tasks/{s.task_id}/bank-exports'


def form(number, previous=None):
    return dict(holder='=演示户名', account=number, expected_version_id=previous)


def workbook(response):
    assert response.status_code == 200, response.text[:100] if response.status_code != 200 else ''
    assert 'no-store' in response.headers['cache-control']
    book = load_workbook(BytesIO(response.content), read_only=True)
    try:
        rows = list(book.active.rows)
        assert [cell.value for cell in rows[0]] == ['工号','户名','收款账号','实发金额']
        assert all([c.data_type for c in row] == ['s','s','s','n'] for row in rows[1:])
        return [(row[0].value, row[2].value, row[3].value) for row in rows[1:]]
    finally:
        book.close()


@pytest.mark.asyncio
async def test_export_uses_present_account_and_preserves_each_record(bank):
    s = bank
    client = await role_login(s, [READ, MANAGE, EXPORT], FULL)
    first, second = s.cd_people
    original, changed = '000000012345678', '000000098765432'
    a = await client.put(path(first), json=form(original))
    assert a.status_code == 200 and original not in a.text
    version = a.json()['account']['version_id']
    assert (await client.put(path(first), json=form(original))).json()['account']['version_id'] == version
    assert (await client.post(history(s))).status_code == 409
    assert (await client.get(history(s))).json()['items'] == []
    assert (await client.put(path(second), json=form('000000055555555'))).status_code == 200
    old = workbook(await client.post(history(s)))
    assert old[0][1:] == (original, 513.75) and old[1][2] == 513.25
    assert (await client.put(path(first), json=form(changed))).status_code == 409
    saved = await client.put(path(first), json=form(changed, version))
    current = saved.json()['account']['version_id']
    assert current != version and changed not in (await client.get(path(first))).text
    new = workbook(await client.post(history(s)))
    assert new[0][1:] == (changed, 513.75)
    records = (await client.get(history(s))).json()['items']
    assert len(records) == 2 and all(r['people'] == 2 and Decimal(str(r['total_amount'])) == Decimal('1027.00') for r in records)
    old_lines = (await client.get(history(s) + f"/{records[1]['id']}/lines")).json()
    assert old_lines['items'][0]['version_id'] == version and old_lines['items'][0]['last_four'] == original[-4:]
    assert original not in str(old_lines)
    assert (await client.get(history(s) + '/999999999/lines')).status_code == 404
    async with s.factory() as db:
        lines = (await db.scalars(select(PayrollBankExportLine).join(PayrollBankAccount,
                PayrollBankExportLine.account_version_id == PayrollBankAccount.id)
                .where(PayrollBankAccount.employee_id == first).order_by(PayrollBankExportLine.export_id))).all()
        assert [r.account_version_id for r in lines] == [version, current]
        assert await db.scalar(select(PayrollDetail.net_pay).where(PayrollDetail.task_id == s.task_id, PayrollDetail.employee_id == first)) == Decimal('513.25')
        assert original.encode() not in await db.scalar(select(PayrollBankAccount.encrypted_number).where(PayrollBankAccount.id == version))


@pytest.mark.asyncio
async def test_hidden_amount_bank_and_partial_scope_cannot_export(bank):
    s = bank
    for codes, fields in [([READ,MANAGE], FULL), ([READ,EXPORT], {'employee:view_bank': {'payroll': 'visible'}}),
                          ([READ,EXPORT], {'payroll:view_amount': {'payroll':'visible'}, 'employee:view_bank': {'approval':'visible'}})]:
        client = await role_login(s, codes, fields)
        assert (await client.post(history(s))).status_code == 403
        assert (await client.get(history(s))).status_code == 403
    client = await role_login(s, [READ,EXPORT], FULL)
    assert (await client.put(path(s.cd_people[0]), json=form('0000012345'))).status_code == 403
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'dept'})).status_code == 200
    client = await role_login(s, [READ,MANAGE,EXPORT], FULL)
    assert (await client.get(path(s.cd_people[1]))).status_code == 404
    async with s.factory.begin() as db:
        await db.execute(update(PayrollTask).where(PayrollTask.id == s.task_id).values(
            locked_at=func.now(), locked_by_user_id=s.aid, locked_by_login='historical-locker'))
    tasks = (await client.get(ROOT + '/tasks', params={'period':'2026-11'})).json()
    partial = next(task for task in tasks if task['id'] == s.task_id)
    assert partial['employee_count'] == 1 and partial['whole_locked_task_visible'] is False
    assert partial['locked_by_login'] is None and 'historical-locker' not in str(partial)
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'company'})).status_code == 200
    whole = await role_login(s, [READ], {})
    tasks = (await whole.get(ROOT + '/tasks', params={'period':'2026-11'})).json()
    complete = next(task for task in tasks if task['id'] == s.task_id)
    assert complete['whole_locked_task_visible'] and complete['locked_by_login'] == 'historical-locker'
    assert complete['total_net'] in ('***', None)
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'dept'})).status_code == 200
    client = await role_login(s, [READ,MANAGE,EXPORT], FULL)
    assert (await client.post(history(s))).status_code == 404
    assert (await client.get(history(s))).status_code == 404
    async with s.factory() as db:
        assert await db.scalar(select(func.count()).select_from(PayrollBankExport).where(PayrollBankExport.task_id == s.task_id)) == 0


@pytest.mark.asyncio
async def test_draft_and_invalid_accounts_do_not_generate_a_file(bank):
    s = bank
    client = await role_login(s, [READ,MANAGE,EXPORT], FULL)
    async with s.factory.begin() as db:
        await db.execute(update(PayrollTask).where(PayrollTask.id == s.task_id).values(status='calculated'))
    assert (await client.post(history(s))).status_code == 409
    result = await client.put(path(s.cd_people[0]), json=form('bad-test-value'))
    assert result.status_code == 422 and 'bad-test-value' not in result.text
    assert (await client.get(path(s.cd_people[0]))).json() == {'account': None}


@pytest.mark.asyncio
async def test_concurrent_replacements_and_export_match_committed_version(bank):
    import asyncio

    s = bank
    client = await role_login(s, [READ, MANAGE, EXPORT], FULL)
    employee, other = s.cd_people
    original = '000000011111111'
    init = await client.put(path(employee), json=form(original))
    v1 = init.json()['account']['version_id']
    assert (await client.put(path(other), json=form('000000055555555'))).status_code == 200
    proposed = ['000000022222222', '000000033333333']
    left, right, exported = await asyncio.gather(
        client.put(path(employee), json=form(proposed[0], v1)),
        client.put(path(employee), json=form(proposed[1], v1)), client.post(history(s)))
    assert sorted([left.status_code, right.status_code]) == [200, 409]
    winning_index = 0 if left.status_code == 200 else 1
    accepted = (left, right)[winning_index].json()['account']
    numbers = {v1: original, accepted['version_id']: proposed[winning_index]}
    file_number = workbook(exported)[0][1]
    records = (await client.get(history(s))).json()['items']
    assert len(records) == 1
    lines = (await client.get(history(s) + f"/{records[0]['id']}/lines")).json()['items']
    assert numbers[lines[0]['version_id']] == file_number
    assert file_number[-4:] == lines[0]['last_four']
    current = (await client.get(path(employee))).json()['account']
    assert current['version_id'] == accepted['version_id'] and current['last_four'] == proposed[winning_index][-4:]
    async with s.factory() as db:
        assert await db.scalar(select(func.count()).select_from(PayrollBankAccount)
                               .where(PayrollBankAccount.employee_id == employee)) == 2


@pytest.mark.asyncio
async def test_missing_key_keeps_accounts_and_export_history_unchanged(bank, monkeypatch):
    s = bank
    client = await role_login(s, [READ, MANAGE, EXPORT], FULL)
    employee, other = s.cd_people
    saved = (await client.put(path(employee), json=form('000000011111111'))).json()['account']
    assert (await client.put(path(other), json=form('000000022222222'))).status_code == 200
    settings = get_settings()
    original_key = settings.PAYROLL_BANK_KEY
    monkeypatch.setattr(settings, 'PAYROLL_BANK_KEY', None)
    assert (await client.post(history(s))).status_code == 503
    attempt = await client.put(path(employee), json=form('000000033333333', saved['version_id']))
    assert attempt.status_code == 503
    assert (await client.get(history(s))).json()['items'] == []
    monkeypatch.setattr(settings, 'PAYROLL_BANK_KEY', SecretStr(token_urlsafe(48)))
    rejected = await client.put(path(employee), json=form('000000033333333', saved['version_id']))
    assert rejected.status_code == 503 and '000000033333333' not in rejected.text
    assert (await client.post(history(s))).status_code == 503
    monkeypatch.setattr(settings, 'PAYROLL_BANK_KEY', original_key)
    assert (await client.get(path(employee))).json()['account']['version_id'] == saved['version_id']
    assert workbook(await client.post(history(s)))[0][1] == '000000011111111'
