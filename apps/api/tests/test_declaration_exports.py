"""个税及社保申报核对表，使用真实角色和服务器隔离工资资料。"""
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
import pytest_asyncio
from openpyxl import load_workbook
from sqlalchemy import delete, select

from app.models.payroll import PayrollCurrentDetail, PayrollDetail, PayrollTask, TaxLedger
from app.models.payroll_declaration import PayrollDeclarationExport
from app.models.secondment import EmployeeSecondment
from app.models.system import Department, Employee
from app.services.payroll_contribution_basis import snapshot
from app.services.payroll_tax_settlement import BALANCES
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_payroll_reopen_relock import (
    change_salary, lock_request, register, relock_case, relock_storage, save_trial,
)


PERIOD = '2026-11'
ROOT = '/api/v1/payroll/declarations'
SETTINGS = {
    'tax': ('payroll:read', 'payroll:tax_export',
            {'payroll:view_amount': {'payroll': 'visible'}}, '个税申报核对'),
    'insurance': ('insurance:read', 'insurance:declaration_export',
                  {'insurance:view_base': {'insurance': 'visible'}}, '社保申报核对'),
}


def locked_wage(task_id, employee_id, *, tax, base, original=None):
    opening = dict.fromkeys(BALANCES, '0.00')
    base = Decimal(base)
    contribution = dict(basis=None, si_base=base, hf_base=base, si_employee=base / 20,
                        si_employer=base / 10, hf_employee=base / 100, hf_employer=base / 100)
    after = dict(opening, cumulative_income='17000.00', cumulative_tax_paid=tax,
                 cumulative_special_deduction=str(contribution['si_employee'] + contribution['hf_employee']))
    return PayrollDetail(
        task_id=task_id, employee_id=employee_id, period=PERIOD, status='locked',
        locked_at=datetime.now(timezone.utc), revision_no=2 if original is not None else 1,
        original_detail_id=original, gross_pay=Decimal('17000.00'), tax=Decimal(tax),
        si_employee=contribution['si_employee'], hf_employee=contribution['hf_employee'],
        insurance_basis=snapshot(PERIOD, contribution),
        tax_snapshot=dict(version=1, period=PERIOD, employee_id=employee_id,
                          month_tax=tax, opening=opening, after=after),
    )


@pytest_asyncio.fixture
async def declaration_case(payroll_transactions):
    sample = payroll_transactions
    marker = 'DECL-' + uuid4().hex[:10]
    departments, extra_people = [], []
    split_task_id = None
    async with sample.factory() as db:
        home = await db.get(Employee, sample.eid)
        original_department = home.department_id
        home_number, home_name = home.employee_no, home.name
    try:
        for index in (1, 2):
            created = await sample.a.post('/api/v1/departments', json={
                'code': f'{marker}-{index}', 'name': f'申报演示第{index}部',
            })
            assert created.status_code == 201, created.text
            departments.append(created.json()['id'])
        first_department, second_department = departments
        async with sample.factory.begin() as db:
            home = await db.get(Employee, sample.eid)
            home.department_id = first_department
            outside = Employee(employee_no=marker + '-B', name='二部申报演示员工',
                               department_id=second_department, status='active', hire_date=home.hire_date)
            split = Employee(employee_no=marker + '-LOAN', name='跨部门借调演示员工',
                             department_id=first_department, status='active', hire_date=home.hire_date)
            db.add_all([outside, split])
            await db.flush()
            extra_people.extend([outside.id, split.id])
            records = {
                home_number: (home_name, '6920.00', '500.00', '500.00', '10000.00'),
                outside.employee_no: (outside.name, '820.35', '600.00', '1200.00', '12000.00'),
                split.employee_no: (split.name, '73.21', '700.00', '1400.00', '14000.00'),
            }
        # 自有部门一行来自正常试算和锁定，补入已生效的跨部门历史版本及另一锁定批次。
        trial = await sample.retrial(0)
        assert trial.status_code == 200, trial.text
        main_task_id = trial.json()['task_id']
        locked = await sample.a.post(f'/api/v1/payroll/tasks/{main_task_id}/lock', json={})
        assert locked.status_code == 200, locked.text
        async with sample.factory.begin() as db:
            main = await db.get(PayrollTask, main_task_id)
            main.employee_count = 2
            own_wage = await db.scalar(select(PayrollDetail).where(
                PayrollDetail.task_id == main_task_id, PayrollDetail.employee_id == sample.eid))
            old = locked_wage(main_task_id, outside.id, tax='999.99', base='9888.00')
            split_task = PayrollTask(period=PERIOD, scheme_id=sample.schemes[1], status='locked',
                                     idempotency_key=marker, employee_count=1, locked_at=main.locked_at,
                                     locked_by_user_id=main.locked_by_user_id, locked_by_login=main.locked_by_login)
            db.add_all([old, split_task])
            await db.flush()
            split_task_id = split_task.id
            current = locked_wage(main_task_id, outside.id, tax='820.35', base='12000.00', original=old.id)
            split_wage = locked_wage(split_task_id, split.id, tax='73.21', base='14000.00')
            db.add_all([current, split_wage, EmployeeSecondment(
                employee_id=split.id, home_department_id=first_department, host_department_id=second_department,
                start_date=date(2026, 11, 6), end_date=date(2026, 11, 13), reason='借调申报演示',
                created_by=sample.aid,
            )])
            await db.flush()
            # 第一版由系统自动登记。重新锁定后只移动对应员工的当前版本。
            pointer = await db.get(PayrollCurrentDetail, (main_task_id, outside.id))
            assert pointer.detail_id == old.id
            pointer.detail_id = current.id
            assert (await db.get(PayrollCurrentDetail, (split_task_id, split.id))).detail_id == split_wage.id
            detail_ids = {home_number: own_wage.id, outside.employee_no: current.id, split.employee_no: split_wage.id}
        sample.declaration_departments = departments
        sample.declaration_people = (sample.eid, *extra_people)
        sample.declaration_records = records
        sample.declaration_details = detail_ids
        sample.declaration_home = home_number
        yield sample
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(PayrollDeclarationExport).where(
                PayrollDeclarationExport.created_by.in_([sample.uid, sample.aid])))
            await db.execute(delete(EmployeeSecondment).where(EmployeeSecondment.employee_id.in_(extra_people)))
            await db.execute(delete(PayrollDetail).where(PayrollDetail.employee_id.in_(extra_people)))
            if split_task_id is not None:
                await db.execute(delete(PayrollTask).where(PayrollTask.id == split_task_id))
            await db.execute(delete(Employee).where(Employee.id.in_(extra_people)))
            home = await db.get(Employee, sample.eid)
            home.department_id = original_department
            await db.flush()
            await db.execute(delete(Department).where(Department.id.in_(departments)))


async def restrict_to(sample, *departments):
    changed = await patch_role(sample.a, sample.rid, {
        'data_scope_type': 'dept_custom', 'department_ids': list(departments),
    })
    assert changed.status_code == 200, changed.text


async def read_preview(client, path, kind, period, count=None):
    response = await client.get(path)
    assert response.status_code == 200, response.text
    result = response.json()
    assert set(result) == {'kind', 'period', 'scope', 'employee_count', 'token', 'items'}
    assert (result['kind'], result['period']) == (kind, period)
    assert isinstance(result['scope'], str) and result['scope']
    assert isinstance(result['token'], str) and result['token']
    assert isinstance(result['employee_count'], int)
    if count is not None:
        assert result['employee_count'] == count
    return result


def check_file(response, preview, title, amounts, expected):
    assert response.status_code == 200, response.text if response.status_code != 200 else ''
    assert 'spreadsheetml' in response.headers['content-type']
    book = load_workbook(BytesIO(response.content), read_only=True)
    try:
        header, *body = list(book[title].rows)
        columns = [cell.value for cell in header]
        assert columns[:5] == ['工资月份', '导出范围', '导出人数', '工号', '姓名']
        assert columns[-1] == '所在部门'
        assert columns[5:-1] == (['本期收入', '本期免税收入', '本期专项扣除', '本期专项附加扣除', '本期其他扣除', '本期预扣个税']
                                 if preview['kind'] == 'tax' else
                                 ['社保申报基数', '个人社保', '单位社保', '公积金申报基数', '个人公积金', '单位公积金'])
        indices = [columns.index(name) for name in amounts]
        assert len(body) == preview['employee_count']
        actual = {}
        for row in body:
            assert [c.value for c in row[:3]] == [PERIOD, preview['scope'], preview['employee_count']]
            number = row[3].value
            assert row[3].data_type == 's' and number not in actual
            assert all(row[index].data_type == 'n' for index in indices)
            actual[number] = (row[4].value, *(Decimal(str(row[index].value)) for index in indices))
        assert {number: actual[number] for number in expected} == expected
        return set(actual)
    finally:
        book.close()


async def saved_state(sample):
    async with sample.factory() as db:
        queries = (
            select(PayrollDeclarationExport.__table__).where(
                PayrollDeclarationExport.created_by.in_([sample.uid, sample.aid])).order_by(PayrollDeclarationExport.id),
            select(PayrollDetail.__table__).where(
                PayrollDetail.employee_id.in_(sample.declaration_people)).order_by(PayrollDetail.id),
            select(TaxLedger.__table__).where(
                TaxLedger.employee_id.in_(sample.declaration_people)).order_by(TaxLedger.id),
        )
        return [list((await db.execute(query)).mappings()) for query in queries]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['tax', 'insurance'])
async def test_declaration_export_uses_locked_current_wages_and_keeps_history_private(declaration_case, kind):
    sample = declaration_case
    read, grant, fields, title = SETTINGS[kind]
    permissions = [read, grant]
    path = f'{ROOT}/{kind}/{PERIOD}'
    own_department, other_department = sample.declaration_departments
    await restrict_to(sample, own_department)
    writer = await role_login(sample, permissions, fields)
    identity = (await writer.get('/api/v1/auth/me')).json()
    assert identity['user_id'] == sample.uid and set(identity['permissions']) == set(permissions)
    assert not identity['is_super'] and not identity['data_scope_unrestricted']
    preview = await read_preview(writer, path, kind, PERIOD, 1)
    assert preview['items'] == []
    assert '申报演示第1部' in preview['scope'] and '申报演示第2部' not in preview['scope']
    before_export = await saved_state(sample)
    assert before_export[0] == []

    if kind == 'tax':
        columns = ('本期预扣个税',)
        expected = {code: (name, Decimal(tax)) for code, (name, tax, *_) in sample.declaration_records.items()}
    else:
        columns = ('个人社保', '单位社保', '社保申报基数')
        expected = {code: (name, *(Decimal(value) for value in contributions))
                    for code, (name, _, *contributions) in sample.declaration_records.items()}
    home = sample.declaration_home
    file = await writer.post(path, json={'token': preview['token']})
    assert check_file(file, preview, title, columns, {home: expected[home]}) == {home}

    company = await read_preview(sample.a, path, kind, PERIOD)
    assert company['employee_count'] >= 3 and company['items'] == []
    full_file = await sample.a.post(path, json={'token': company['token']})
    check_file(full_file, company, title, columns, expected)
    baseline_state = await saved_state(sample)
    assert baseline_state[1:] == before_export[1:]
    user_log, admin_log = baseline_state[0]
    assert user_log['created_by'] == sample.uid and admin_log['created_by'] == sample.aid
    assert (user_log['kind'], user_log['period'], user_log['employee_count'], user_log['detail_ids']) == (
        kind, PERIOD, 1, [sample.declaration_details[home]],
    )
    assert set(sample.declaration_details.values()).issubset(admin_log['detail_ids'])

    before_reader, before_login = await sample.login()
    assert before_login.status_code == 200 and before_reader.cookies['session_id'] != writer.cookies['session_id']
    baseline = await read_preview(before_reader, path, kind, PERIOD, 1)
    [receipt] = baseline['items']
    assert set(receipt) == {'id', 'created_at', 'operator', 'scope', 'employee_count'}
    assert receipt['id'] == user_log['id'] and receipt['scope'] == preview['scope']
    assert receipt['employee_count'] == 1 and receipt['operator'] == identity['username']
    assert datetime.fromisoformat(receipt['created_at']).tzinfo is not None
    admin_history = await read_preview(sample.a, path, kind, PERIOD)
    assert [row['id'] for row in admin_history['items']] == [admin_log['id']]

    for codes, policy in (([read], fields), (permissions, {}), ([grant], fields)):
        denied = await role_login(sample, codes, policy)
        assert (await denied.get(path)).status_code == 403
        assert (await denied.post(path, json={'token': preview['token']})).status_code == 403

    await restrict_to(sample, other_department)
    alternate = await role_login(sample, permissions, fields)
    switched = await read_preview(alternate, path, kind, PERIOD, 1)
    assert switched['items'] == [] and switched['token'] != preview['token']
    stale = await alternate.post(path, json={'token': preview['token']})
    assert stale.status_code == 409, stale.text
    empty_period = '2026-12'
    empty_path = f'{ROOT}/{kind}/{empty_period}'
    empty = await read_preview(alternate, empty_path, kind, empty_period, 0)
    assert empty['items'] == []
    no_wages = await alternate.post(empty_path, json={'token': empty['token']})
    assert no_wages.status_code == 409, no_wages.text
    outside_reader, outside_login = await sample.login()
    assert outside_login.status_code == 200
    assert outside_reader.cookies['session_id'] != alternate.cookies['session_id']
    outside_history = await read_preview(outside_reader, path, kind, PERIOD, 1)
    assert outside_history['items'] == switched['items']
    empty_history = await read_preview(outside_reader, empty_path, kind, empty_period, 0)
    assert empty_history['items'] == empty['items']

    await restrict_to(sample, own_department, other_department)
    both_departments, login = await sample.login()
    assert login.status_code == 200
    still_scoped = await read_preview(both_departments, path, kind, PERIOD, 2)
    assert still_scoped['items'] == [receipt]

    await restrict_to(sample, own_department)
    final_reader, final_login = await sample.login()
    assert final_login.status_code == 200 and final_reader.cookies['session_id'] != writer.cookies['session_id']
    final = await read_preview(final_reader, path, kind, PERIOD, 1)
    assert final['items'] == [receipt]
    final_admin = await read_preview(sample.a, path, kind, PERIOD, company['employee_count'])
    assert final_admin['items'] == admin_history['items']
    assert await saved_state(sample) == baseline_state

    # 原文件的导出记录要保留，重新锁定后下载只能使用新版本。
    async with sample.factory.begin() as db:
        previous = await db.get(PayrollDetail, sample.declaration_details[home])
        revised = locked_wage(previous.task_id, sample.eid, tax='35.00', base='11100.00', original=previous.id)
        db.add(revised)
        await db.flush()
        pointer = await db.get(PayrollCurrentDetail, (previous.task_id, sample.eid))
        pointer.detail_id = revised.id
        revised_id = revised.id
    before_recheck = await saved_state(sample)
    outdated = await final_reader.post(path, json={'token': final['token']})
    assert outdated.status_code == 409
    recheck, login = await sample.login()
    assert login.status_code == 200 and recheck.cookies['session_id'] != final_reader.cookies['session_id']
    latest = await read_preview(recheck, path, kind, PERIOD, 1)
    assert latest['items'] == [receipt] and latest['token'] != final['token']
    assert await saved_state(sample) == before_recheck
    fresh = await recheck.post(path, json={'token': latest['token']})
    updated = ('35.00',) if kind == 'tax' else ('555.00', '1110.00', '11100.00')
    assert check_file(fresh, latest, title, columns, {
        home: (expected[home][0], *map(Decimal, updated))}) == {home}
    after_recheck = await saved_state(sample)
    assert after_recheck[1:] == before_recheck[1:]
    assert after_recheck[0][:-1] == before_recheck[0]
    assert after_recheck[0][-1]['detail_ids'] == [revised_id]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['tax', 'insurance'])
async def test_personal_access_does_not_expand_declaration_scope_and_grants_are_rechecked(
        declaration_case, kind, monkeypatch):
    import app.api.payroll_declaration as service

    sample = declaration_case
    read, grant, fields, title = SETTINGS[kind]
    own, other = sample.declaration_departments
    path = f'{ROOT}/{kind}/{PERIOD}'
    await restrict_to(sample, other)
    assert (await patch_user(sample.a, sample.uid, {'employee_id': sample.eid})).status_code == 200
    try:
        writer = await role_login(sample, [read, grant], fields)
        assert (await writer.get('/api/v1/auth/me')).json()['employee_id'] == sample.eid
        initial = await read_preview(writer, path, kind, PERIOD, 1)
        assert '申报演示第2部' in initial['scope'] and '申报演示第1部' not in initial['scope']
        exported = await writer.post(path, json={'token': initial['token']})
        assert exported.status_code == 200
        with BytesIO(exported.content) as data:
            book = load_workbook(data, read_only=True)
            try:
                _, values = list(book[title].values)
                assert values[3] != sample.declaration_home and values[-1] == '申报演示第2部'
                assert tuple(map(Decimal, map(str, values[5:-1]))) == tuple(map(Decimal, (
                    ['17000', '0', '720', '0', '0', '820.35'] if kind == 'tax'
                    else ['12000', '600', '1200', '12000', '120', '120'])))
            finally:
                book.close()
        before = await saved_state(sample)
        original = service.run_in_threadpool

        async def revoke_after_generation(*args, **kwargs):
            result = await original(*args, **kwargs)
            change = await patch_role(sample.a, sample.rid, {'permission_codes': [read]})
            assert change.status_code == 200, change.text
            return result

        monkeypatch.setattr(service, 'run_in_threadpool', revoke_after_generation)
        rejected = await writer.post(path, json={'token': initial['token']})
        assert rejected.status_code == 401 and 'spreadsheetml' not in rejected.headers['content-type']
        reader, login = await sample.login()
        assert login.status_code == 200 and reader.cookies['session_id'] != writer.cookies['session_id']
        assert (await reader.get(path)).status_code == 403
        assert await saved_state(sample) == before
        restored = await role_login(sample, [read, grant], fields)
        history = await read_preview(restored, path, kind, PERIOD, 1)
        assert [r['id'] for r in history['items']] == [before[0][0]['id']]
        assert await saved_state(sample) == before
    finally:
        assert (await patch_user(sample.a, sample.uid, {'clear_employee': True})).status_code == 200


@pytest.mark.asyncio
async def test_tax_and_insurance_files_follow_actual_relock_and_preserve_original_history(relock_case):
    sample, original, base = relock_case
    async with sample.factory() as db:
        employee = await db.get(Employee, sample.eid)
        code = employee.employee_no
    permissions = [grant for read, export, _, _ in SETTINGS.values() for grant in (read, export)]
    fields = {name: value for _, _, field, _ in SETTINGS.values() for name, value in field.items()}
    writer = await role_login(sample, permissions, fields)

    async def collect(client, income, tax, expected_receipts):
        previews = {}
        for kind, (_, _, _, title) in SETTINGS.items():
            path = f'{ROOT}/{kind}/{PERIOD}'
            preview = await read_preview(client, path, kind, PERIOD)
            assert len(preview['items']) == expected_receipts
            response = await client.post(path, json={'token': preview['token']})
            assert response.status_code == 200, response.text
            book = load_workbook(BytesIO(response.content), read_only=True)
            try:
                [row] = [v for v in book[title].values if v[3] == code]
                expected = [income, 0, 600, 0, 0, tax] if kind == 'tax' else [10000, 500, 500, 10000, 100, 100]
                assert list(row[5:-1]) == expected
            finally:
                book.close()
            previews[path] = preview
        return previews

    try:
        before = await collect(writer, 100000, 6920, 0)
        revision = await register(sample.a, base, sample.eid, 'declaration-real-revision')
        url = f"{base}/revisions/{revision['id']}/trial"
        await change_salary(sample, '110000')
        saved = await save_trial(sample.a, url, sample.eid, 'declaration-real-save')
        locked = await sample.a.post(url + '/lock', json=lock_request(saved, 'declaration-real-lock'))
        assert locked.status_code == 200, locked.text
        current_id = locked.json()['replacement_detail_id']
        assert current_id != original.id
        protected = await relock_storage(sample, original.task_id)
        for path, preview in before.items():
            stale = await writer.post(path, json={'token': preview['token']})
            assert stale.status_code == 409 and stale.json()['code'] == 'DECLARATION_CHANGED'
        reader, login = await sample.login()
        assert login.status_code == 200 and reader.cookies['session_id'] != writer.cookies['session_id']
        after = await collect(reader, 110000, 7920, 1)
        assert all(after[path]['token'] != value['token'] for path, value in before.items())
        assert await relock_storage(sample, original.task_id) == protected
        async with sample.factory() as db:
            receipts = (await db.scalars(select(PayrollDeclarationExport).where(
                PayrollDeclarationExport.created_by == sample.uid).order_by(PayrollDeclarationExport.id))).all()
            assert [r.kind for r in receipts] == ['tax', 'insurance', 'tax', 'insurance']
            for index, receipt in enumerate(receipts):
                assert (original.id in receipt.detail_ids) == (index < 2)
                assert (current_id in receipt.detail_ids) == (index >= 2)
            old = await db.get(PayrollDetail, original.id)
            assert old.tax == Decimal(6920) and old.tax_snapshot == original.tax_snapshot
    finally:
        async with sample.factory.begin() as db:
            await db.execute(delete(PayrollDeclarationExport).where(PayrollDeclarationExport.created_by == sample.uid))
