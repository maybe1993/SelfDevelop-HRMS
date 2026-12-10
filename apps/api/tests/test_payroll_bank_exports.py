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
BANK_VISIBLE = {'employee:view_bank': {'payroll': 'visible'}}
FULL = {**BANK_VISIBLE, 'payroll:view_amount': {'payroll': 'visible'}}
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


async def minimal_role(s, permissions, fields):
    client = await role_login(s, permissions, fields)
    identity = await client.get('/api/v1/auth/me')
    assert identity.status_code == 200
    me = identity.json()
    assert me['user_id'] == s.uid and not me['is_super']
    assert set(me['permissions']) == set(permissions)
    assert client.cookies.get('session_id')
    return client


@pytest.mark.asyncio
async def test_department_account_manager_can_create_and_replace_without_export(bank):
    s = bank
    employee, other = s.cd_people
    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    clerk = await minimal_role(s, [READ, MANAGE], BANK_VISIBLE)
    options = await clerk.get('/api/v1/staff-options/salary-profiles')
    assert options.status_code == 200
    visible_ids = {row['id'] for row in options.json()['items']}
    assert employee in visible_ids and other not in visible_ids
    salary_history = await clerk.get(f'/api/v1/hr/employees/{employee}/salary-profiles')
    assert salary_history.status_code == 200 and salary_history.json()['employee_id'] == employee
    assert (await clerk.get(path(employee))).json() == {'account': None}

    original, replacement = '000000046501100', '000000046502200'
    first = await clerk.put(path(employee), json=form(original))
    assert first.status_code == 200 and original not in first.text
    first_version = first.json()['account']
    assert first_version['last_four'] == original[-4:]

    changed = await clerk.put(path(employee), json=form(replacement, first_version['version_id']))
    assert changed.status_code == 200 and replacement not in changed.text
    changed_version = changed.json()['account']
    assert changed_version['version_id'] != first_version['version_id']
    assert changed_version['last_four'] == replacement[-4:]
    assert (await clerk.post(history(s))).status_code == 403

    independent, response = await s.login()
    assert response.status_code == 200 and independent.cookies.get('session_id') != clerk.cookies.get('session_id')
    readback = await independent.get(path(employee))
    assert readback.status_code == 200 and readback.json()['account'] == changed_version
    assert replacement not in readback.text
    async with s.factory() as db:
        accounts_for_employee = (await db.execute(select(
            PayrollBankAccount.id, PayrollBankAccount.created_by, PayrollBankAccount.encrypted_number,
        ).where(
            PayrollBankAccount.employee_id == employee).order_by(PayrollBankAccount.id))).all()
        assert [row.id for row in accounts_for_employee] == [first_version['version_id'], changed_version['version_id']]
        assert all(row.created_by == s.uid for row in accounts_for_employee)
        assert all(number.encode() not in row.encrypted_number
                   for number, row in zip((original, replacement), accounts_for_employee))
        assert await db.scalar(select(func.count()).select_from(PayrollBankExport)
                               .where(PayrollBankExport.task_id == s.task_id)) == 0


@pytest.mark.asyncio
async def test_export_only_role_can_download_locked_whole_batch_and_read_history(bank):
    s = bank
    first, second = s.cd_people
    account_numbers = ('000000046503300', '000000046504400')
    versions = []
    for employee, number in zip((first, second), account_numbers):
        saved = await s.a.put(path(employee), json=form(number))
        assert saved.status_code == 200
        versions.append(saved.json()['account']['version_id'])

    exporter = await minimal_role(s, [READ, EXPORT], FULL)
    tasks = await exporter.get(f'{ROOT}/tasks', params={'period': '2026-11'})
    assert tasks.status_code == 200
    task = next(row for row in tasks.json() if row['id'] == s.task_id)
    assert task['status'] == 'locked' and task['whole_task_visible'] is True
    assert (await exporter.get(path(first))).status_code == 403
    assert (await exporter.put(path(first), json=form('000000046505500', versions[0]))).status_code == 403

    file = await exporter.post(history(s))
    assert file.status_code == 200
    assert workbook(file) == [
        (f'{s.cd_prefix}-E0', account_numbers[0], 513.75),
        (f'{s.cd_prefix}-E1', account_numbers[1], 513.25),
    ]
    independent, response = await s.login()
    assert response.status_code == 200 and independent.cookies.get('session_id') != exporter.cookies.get('session_id')
    readback = await independent.get(history(s))
    assert readback.status_code == 200
    operations = readback.json()['items']
    assert len(operations) == 1 and operations[0]['people'] == 2
    assert Decimal(str(operations[0]['total_amount'])) == Decimal('1027.00')
    lines_path = history(s) + f"/{operations[0]['id']}/lines"
    lines = await independent.get(lines_path)
    assert lines.status_code == 200
    original_lines = lines.json()
    observed = [(row['employee_no'], row['version_id'], row['last_four'], Decimal(str(row['net_pay'])))
                for row in original_lines['items']]
    assert observed == [
        (f'{s.cd_prefix}-E0', versions[0], account_numbers[0][-4:], Decimal('513.75')),
        (f'{s.cd_prefix}-E1', versions[1], account_numbers[1][-4:], Decimal('513.25')),
    ]
    assert all(number not in readback.text and number not in lines.text for number in account_numbers)
    async with s.factory() as db:
        operation = await db.get(PayrollBankExport, operations[0]['id'])
        assert operation is not None and operation.created_by == s.uid
        details = (await db.scalars(select(PayrollDetail).where(PayrollDetail.task_id == s.task_id))).all()
        assert len(details) == 2 and all(row.net_pay == Decimal('513.25') and row.status == 'locked' for row in details)
        registered = (await db.scalars(select(PayrollBankAccount.id).where(
            PayrollBankAccount.employee_id.in_(s.cd_people)).order_by(PayrollBankAccount.id))).all()
        assert registered == versions

    async with s.factory.begin() as db:
        other_task = PayrollTask(
            period='2026-12', scheme_id=s.scheme_id, status='locked', idempotency_key=s.cd_prefix + '-other',
        )
        db.add(other_task)
        await db.flush()
        other_task_id = other_task.id
        db.add(PayrollDetail(
            task_id=other_task_id, employee_id=first, period=other_task.period,
            net_pay=Decimal('42.00'), status='locked',
        ))
    other_history = f'{ROOT}/tasks/{other_task_id}/bank-exports'
    other_lines = other_history + f"/{operations[0]['id']}/lines"
    try:
        valid_other = await independent.get(other_history)
        assert valid_other.status_code == 200 and valid_other.json()['items'] == []
        assert (await independent.get(other_lines)).status_code == 404

        for permissions, field_visibility in (
            ([READ], FULL),
            ([READ, EXPORT], BANK_VISIBLE),
            ([READ, EXPORT], {
                'payroll:view_amount': {'payroll': 'visible'},
                'employee:view_bank': {'approval': 'visible'},
            }),
        ):
            reader = await minimal_role(s, permissions, field_visibility)
            assert (await reader.get(lines_path)).status_code == 403

        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
        department_exporter = await minimal_role(s, [READ, EXPORT], FULL)
        own_department_history = await department_exporter.get(other_history)
        assert own_department_history.status_code == 200 and own_department_history.json()['items'] == []
        assert (await department_exporter.get(lines_path)).status_code == 404

        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
        final_reader = await minimal_role(s, [READ, EXPORT], FULL)
        assert final_reader.cookies.get('session_id') != independent.cookies.get('session_id')
        final_history = await final_reader.get(history(s))
        final_lines = await final_reader.get(lines_path)
        final_other_history = await final_reader.get(other_history)
        assert final_history.status_code == 200 and final_history.json() == readback.json()
        assert final_lines.status_code == 200 and final_lines.json() == original_lines
        assert final_other_history.status_code == 200 and final_other_history.json() == valid_other.json()
    finally:
        async with s.factory.begin() as db:
            await db.execute(delete(PayrollTask).where(PayrollTask.id == other_task_id))


@pytest.mark.asyncio
async def test_department_account_manager_cannot_replace_existing_account_outside_scope(bank):
    s = bank
    employee = s.cd_people[1]
    original, rejected_number = '000000046506600', '000000046507700'
    saved = await s.a.put(path(employee), json=form(original))
    assert saved.status_code == 200
    account = saved.json()['account']
    async with s.factory() as db:
        before = await db.scalar(select(PayrollBankAccount.encrypted_number)
                                 .where(PayrollBankAccount.id == account['version_id']))
        assert before and original.encode() not in before

    assert (await patch_role(s.a, s.rid, {'data_scope_type': 'dept'})).status_code == 200
    clerk = await minimal_role(s, [READ, MANAGE], BANK_VISIBLE)
    denied = await clerk.put(path(employee), json=form(rejected_number, account['version_id']))
    assert denied.status_code == 404
    assert all(number not in denied.text for number in (original, rejected_number))

    independent, response = await s.login(is_admin=True)
    assert response.status_code == 200 and independent.cookies.get('session_id') != s.a.cookies.get('session_id')
    readback = await independent.get(path(employee))
    assert readback.status_code == 200 and readback.json()['account'] == account
    async with s.factory() as db:
        rows = (await db.execute(select(
            PayrollBankAccount.id, PayrollBankAccount.created_by, PayrollBankAccount.encrypted_number,
        ).where(PayrollBankAccount.employee_id == employee))).all()
        assert len(rows) == 1 and rows[0].id == account['version_id']
        assert rows[0].encrypted_number == before and rows[0].created_by == s.aid
        assert await db.scalar(select(func.count()).select_from(PayrollBankExport)
                               .where(PayrollBankExport.task_id == s.task_id)) == 0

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
    assert partial['employee_count'] == 1 and partial['whole_task_visible'] is False
    assert partial['locked_by_login'] is None and 'historical-locker' not in str(partial)
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'company'})).status_code == 200
    whole = await role_login(s, [READ], {})
    tasks = (await whole.get(ROOT + '/tasks', params={'period':'2026-11'})).json()
    complete = next(task for task in tasks if task['id'] == s.task_id)
    assert complete['whole_task_visible'] and complete['locked_by_login'] == 'historical-locker'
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
