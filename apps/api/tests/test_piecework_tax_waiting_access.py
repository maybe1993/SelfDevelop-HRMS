"""计件和工资个税保存：真实登录、数据库INSERT等待及旧资料保护。

只在服务器隔离库运行；不替换认证、不暂停客户端、不修改生产函数。
"""
import asyncio
from copy import deepcopy
from datetime import date
from decimal import Decimal
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import (
    AttendanceChange, AttendanceMonthSummary, AttendanceShift, DailyAttendance,
    PunchRecord, ShiftSchedule,
)
from app.models.hr import LifecycleEvent, PersonnelProfile, SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import (
    PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask,
    PayslipIssue, SalaryItem, SalaryScheme, TaxLedger,
)
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.piecework import PieceworkPrice, PieceworkReview, PieceworkSheet, PieceworkVersion
from app.models.system import Department, Employee
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_payroll_transactions import payroll_transactions
from tests.test_piecework import set_piecework_price
from tests.test_training_write_access import wait_for_holder

ROOT = '/api/v1/payroll'
PIECE = ROOT + '/piecework'
TAX = ROOT + '/tax'
VISIBLE = {'payroll:view_amount': {'piecework': 'visible', 'payroll': 'visible'}}
PERMISSIONS = ['payroll:read', 'payroll:write', 'payroll:piecework_read',
               'payroll:piecework_write', 'payroll:piecework_review']
CASES = [(operation, change) for operation in ('piece_batch', 'piece_review', 'tax_input')
         for change in ('none', 'permission', 'display', 'scope')]
# 全局个税政策没有员工范围限制，不为本轮检查增加业务规则。
CASES += [('tax_policy', change) for change in ('none', 'permission', 'display')]
MODELS = (
    Employee, PersonnelProfile, LifecycleEvent, SalaryProfile, SiPolicy, SiPolicyRate,
    EmployeeInsurance, AttendanceShift, ShiftSchedule, PunchRecord, DailyAttendance,
    AttendanceChange, AttendanceMonthSummary, SalaryScheme, SalaryItem, PayrollTask,
    PayrollDetail, PayrollDetailItem, PayrollAdjustment, PayslipIssue, TaxLedger,
    PayrollTaxPolicy, PayrollTaxInput, PieceworkSheet, PieceworkVersion, PieceworkReview, PieceworkPrice,
)
WAGE_TABLES = (SalaryScheme, SalaryItem, PayrollTask, PayrollDetail, PayrollDetailItem,
               PayrollAdjustment, PayslipIssue, TaxLedger)
TAX_TABLES = (PayrollTaxPolicy, PayrollTaxInput, TaxLedger)
PIECE_TABLES = (PieceworkSheet, PieceworkVersion, PieceworkReview)
INSERT_TABLES = {'piece_batch': 'payroll_piecework_version',
                 'piece_review': 'payroll_piecework_review',
                 'tax_input': 'payroll_tax_input', 'tax_policy': 'payroll_tax_policy'}


async def post_ok(s, path, body, status=200):
    response = await s.a.post(path, json=body)
    assert response.status_code == status, response.text
    return response.json()


def line(quantity='1', price='2'):
    return dict(project='隔离计件项目', quantity=quantity, unit='件',
                unit_price=price, source='隔离产量记录')


async def business_state(s):
    async with s.factory() as db:
        result = {}
        for model in MODELS:
            rows = (await db.scalars(select(model).order_by(model.id))).all()
            result[model.__tablename__] = {row.id: deepcopy({column.name: getattr(row, column.name)
                for column in model.__table__.columns}) for row in rows}
        return result


def old_rows_equal(before, after, models):
    return all(all(after[model.__tablename__].get(key) == value for key, value in
                   before[model.__tablename__].items()) for model in models)


def original_drafts(s, state):
    tasks = {key: row for key, row in state['payroll_task'].items() if key in s.tids}
    details = {key: row for key, row in state['payroll_detail'].items() if row['task_id'] in tasks}
    items = {key: row for key, row in state['payroll_detail_item'].items() if row['detail_id'] in details}
    assert len(tasks) == len(details) == 2 and items
    return tasks, details, items


@pytest_asyncio.fixture
async def piece_tax_writer(payroll_transactions):
    s = payroll_transactions
    s.pt_prefix = 'PWT-' + uuid4().hex[:12]
    s.pt_people = []
    s.pt_department = None
    try:
        async with s.factory.begin() as db:
            department = Department(code=s.pt_prefix, name='计件个税隔离部门', level=1, status='active')
            db.add(department)
            await db.flush()
            s.pt_department = department.id
            original_employee = await db.get(Employee, s.eid)
            original_employee.department_id = department.id
        s.pt_department_price = await set_piecework_price(s, '2', project='隔离计件项目', department_id=s.pt_department)
        await set_piecework_price(s, '3', project='隔离计件项目', employee_id=s.eid)
        # 经办本人、两个业务目标分开，缩为仅本人后两个目标均不在范围中。
        for number in range(3):
            person = await post_ok(s, '/api/v1/hr/employees', dict(
                employee_no=f'{s.pt_prefix}-{number}', name='计件个税隔离员工',
                hire_date='2026-11-01', department_id=s.pt_department), 201)
            s.pt_people.append(person['id'])
        assert (await patch_user(s.a, s.uid, {'employee_id': s.pt_people[0]})).status_code == 200
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'company'})).status_code == 200
        s.pt_worker = await role_login(s, PERMISSIONS, VISIBLE)
        assert s.uid != s.aid and s.eid not in s.pt_people
        drafts_before = original_drafts(s, await business_state(s))

        # 管理员录入、另一位真实经办审核，再实际试算和锁定一份采用该来源的工资。
        protected = await post_ok(s, PIECE + '/batches', dict(request_id=str(uuid4()),
            period='2026-11', source_type='manual', reason='已锁定工资采用的计件来源',
            entries=[dict(employee_id=s.eid, expected_version_id=None, lines=[line('2', '3')])]), 201)
        s.pt_protected = protected['version_ids'][0]
        reviewed = await s.pt_worker.post(f'{PIECE}/versions/{s.pt_protected}/review',
            json={'action': 'approved', 'reason': '另一经办核对计件来源'})
        assert reviewed.status_code == 200 and reviewed.json()['unchanged'] is False
        scheme = await post_ok(s, ROOT + '/schemes', dict(code=s.pt_prefix + '-WAGE',
            name='计件已锁定资料保护专用方案', effective_from='2026-01-01'), 201)
        s.schemes.append(scheme['id'])
        for code, name, formula, kind in (
            ('BASE', '核对应发工资', 'base_salary', 'income'),
            ('SIHF', '个人社保公积金', 'si_employee + hf_employee', 'deduction'),
            ('PIECE', '已审核计件收入', 'piecework_pay', 'income'),
        ):
            await post_ok(s, f'{ROOT}/schemes/{scheme["id"]}/items', dict(
                code=code, name=name, formula=formula, item_type=kind), 201)
        await post_ok(s, f'{ROOT}/schemes/{scheme["id"]}/publish', {})
        calculated = await post_ok(s, ROOT + '/calculate', dict(period='2026-11',
            scheme_id=scheme['id'], employee_ids=[s.eid]))
        s.pt_task = calculated['task_id']
        await post_ok(s, f'{ROOT}/tasks/{s.pt_task}/lock', {})
        locked_state = await business_state(s)
        assert original_drafts(s, locked_state) == drafts_before
        detail, = [row for row in locked_state['payroll_detail'].values() if row['task_id'] == s.pt_task]
        assert detail['status'] == 'locked' and detail['tax'] > 0
        assert detail['piecework_payroll_basis']['version_id'] == s.pt_protected
        assert detail['piecework_payroll_basis']['review']['actor_id'] == s.uid
        assert detail['piecework_payroll_basis']['amount'] == '6.00'
        assert locked_state['tax_ledger'] and locked_state['payroll_piecework_review']

        targets = s.pt_people[1:]
        initial = await post_ok(s, PIECE + '/batches', dict(request_id=str(uuid4()),
            period='2026-11', source_type='manual', reason='等待检查前的原计件资料',
            entries=[dict(employee_id=eid, expected_version_id=None, lines=[line()]) for eid in targets]), 201)
        s.pt_versions = dict(zip(targets, initial['version_ids']))
        assert len(s.pt_versions) == 2
        async with s.factory() as db:
            original = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))
            policy = await db.get(PayrollTaxPolicy, original.policy_id)
            s.pt_policy = policy.id
            s.pt_policy_parameters = deepcopy(policy.parameters)
            s.pt_input_parameters = deepcopy(original.parameters)
        await post_ok(s, TAX + '/inputs', dict(employee_id=targets[0], period='2026-11',
            policy_id=s.pt_policy, parameters=s.pt_input_parameters, reason='等待检查前的原个税资料'), 201)
        yield s
    finally:
        # 所有业务请求收齐后才清理隔离资料；正常解绑，None不代表清空关联。
        assert (await patch_user(s.a, s.uid, {'clear_employee': True})).status_code == 200
        async with s.factory() as db:
            people = [s.eid, *s.pt_people]
            sheets = select(PieceworkSheet.id).where(PieceworkSheet.employee_id.in_(people))
            versions = select(PieceworkVersion.id).where(PieceworkVersion.sheet_id.in_(sheets))
            await db.execute(delete(PieceworkReview).where(PieceworkReview.version_id.in_(versions)))
            ordered = (await db.scalars(select(PieceworkVersion).where(PieceworkVersion.sheet_id.in_(sheets))
                                       .order_by(PieceworkVersion.id.desc()))).all()
            for version in ordered:
                await db.delete(version)
                await db.flush()
            await db.execute(delete(PieceworkSheet).where(PieceworkSheet.employee_id.in_(people)))
            if s.pt_department is not None:
                await db.execute(delete(PieceworkPrice).where((PieceworkPrice.department_id == s.pt_department)
                    | PieceworkPrice.employee_id.in_(people)))
                original_employee = await db.get(Employee, s.eid)
                original_employee.department_id = None
            await db.execute(delete(PayrollTaxInput).where(PayrollTaxInput.employee_id.in_(s.pt_people)))
            await db.execute(delete(PayrollTaxPolicy).where(PayrollTaxPolicy.source == s.pt_prefix))
            for model in (LifecycleEvent, PersonnelProfile):
                await db.execute(delete(model).where(model.employee_id.in_(s.pt_people)))
            await db.execute(delete(Employee).where(Employee.id.in_(s.pt_people)))
            if s.pt_department is not None:
                await db.flush()
                await db.execute(delete(Department).where(Department.id == s.pt_department))
            await db.commit()


def operation_request(s, operation):
    reason = s.pt_prefix + '-本次保存'
    if operation == 'piece_batch':
        body = dict(request_id=str(uuid4()), period='2026-11', source_type='import', reason=reason,
            entries=[dict(employee_id=eid, expected_version_id=s.pt_versions[eid],
                lines=[line(str(index + 3))]) for index, eid in enumerate(s.pt_people[1:])])
        return PIECE + '/batches', body, 201
    if operation == 'piece_review':
        return f'{PIECE}/versions/{s.pt_versions[s.pt_people[1]]}/review', dict(action='approved', reason=reason), 200
    if operation == 'tax_input':
        parameters = deepcopy(s.pt_input_parameters)
        parameters['special_additional']['housing_rent'] = '1000'
        return TAX + '/inputs', dict(employee_id=s.pt_people[1], period='2026-11',
            policy_id=s.pt_policy, parameters=parameters, reason=reason), 201
    assert operation == 'tax_policy'
    parameters = deepcopy(s.pt_policy_parameters)
    parameters['monthly_threshold'] = '6000'
    return TAX + '/policies', dict(name=s.pt_prefix + '-本次政策', effective_from='2026-01-01',
        parameters=parameters, source=s.pt_prefix), 201


async def hold_insert_source(s, holder, operation):
    if operation == 'piece_batch':
        # 第二人的旧版本被占用：第一人的新版本已flush，整批失败也必须一起回撤。
        version_id = s.pt_versions[s.pt_people[2]]
        await holder.execute(select(PieceworkVersion.id).where(PieceworkVersion.id == version_id).with_for_update())
    elif operation == 'piece_review':
        await holder.execute(select(PieceworkVersion.id).where(
            PieceworkVersion.id == s.pt_versions[s.pt_people[1]]).with_for_update())
    elif operation == 'tax_input':
        await holder.execute(select(PayrollTaxPolicy.id).where(PayrollTaxPolicy.id == s.pt_policy).with_for_update())
    else:
        assert operation == 'tax_policy'
        # 这是数据库维护事务的占表检查，不冒充普通业务行锁。
        await holder.execute(text('LOCK TABLE "payroll_tax_policy" IN SHARE MODE'))
    return await holder.scalar(text('SELECT pg_backend_pid()'))


async def observed_insert_wait(s, holder_pid, pending, operation):
    await wait_for_holder(s, holder_pid, pending)
    table = INSERT_TABLES[operation]
    async with s.factory() as db:
        rows = (await db.execute(text("""
            SELECT a.query,
              EXISTS (SELECT 1 FROM pg_locks h WHERE h.pid = :holder
                AND h.relation = to_regclass(:table) AND h.mode = 'ShareLock' AND h.granted) AS holder_share,
              EXISTS (SELECT 1 FROM pg_locks w WHERE w.pid = a.pid
                AND w.relation = to_regclass(:table) AND w.mode = 'RowExclusiveLock' AND NOT w.granted) AS insert_wait
            FROM pg_stat_activity a WHERE a.datname = current_database()
              AND a.wait_event_type = 'Lock' AND :holder = ANY(pg_blocking_pids(a.pid))
        """), {'holder': holder_pid, 'table': table})).mappings().all()
    assert len(rows) == 1, '未唯一定位到实际等待的本次保存，不能作为收权证据'
    assert 'INSERT INTO' in rows[0]['query'].upper() and table in rows[0]['query']
    if operation == 'tax_policy':
        assert rows[0]['holder_share'] and rows[0]['insert_wait'], '没有观察到维护SHARE占表阻塞INSERT'
    assert not pending.done()


def normal_effect(s, operation, body, response, before, after):
    changed_model = {'piece_batch': PieceworkVersion, 'piece_review': PieceworkReview,
                     'tax_input': PayrollTaxInput, 'tax_policy': PayrollTaxPolicy}[operation]
    table = changed_model.__tablename__
    added = {key: value for key, value in after[table].items() if key not in before[table]}
    expected = deepcopy(before)
    assert len(added) == (2 if operation == 'piece_batch' else 1)
    assert old_rows_equal(before, after, MODELS)
    for key, row in added.items():
        assert row['id'] == key and row['created_at'] is not None
        if operation == 'piece_batch':
            entry, = [e for e in body['entries'] if e['expected_version_id'] == row['previous_version_id']]
            original = before[table][entry['expected_version_id']]
            quantity = Decimal(entry['lines'][0]['quantity'])
            expected_line = {**entry['lines'][0], 'quantity': format(quantity, '.4f'),
                             'unit_price': '2.0000', 'amount': format(quantity * 2, '.2f'),
                             'department_id': s.pt_department, 'price_id': s.pt_department_price['id'],
                             'price_scope': 'department', 'price_period': '2026-11', 'production_month': '2026-11'}
            expected_row = dict(id=key, sheet_id=original['sheet_id'], version=2,
                previous_version_id=original['id'], request_key=body['request_id'] + ':' + str(entry['employee_id']),
                created_by=s.uid, source_type='import', reason=body['reason'], lines=[expected_line],
                amount=quantity * 2, digest=row['digest'], created_at=row['created_at'])
            assert len(row['digest']) == 64 and all(c in '0123456789abcdef' for c in row['digest'])
        elif operation == 'piece_review':
            version_id = s.pt_versions[s.pt_people[1]]
            expected_row = dict(id=key, version_id=version_id, actor_id=s.uid, action='approved',
                reason=body['reason'], version_digest=before['payroll_piecework_version'][version_id]['digest'],
                created_at=row['created_at'])
        elif operation == 'tax_input':
            expected_row = dict(id=key, employee_id=s.pt_people[1], period='2026-11', version=2,
                policy_id=s.pt_policy, parameters=body['parameters'], reason=body['reason'], created_by=s.uid,
                created_at=row['created_at'], updated_at=row['updated_at'])
        else:
            expected_row = dict(id=key, name=body['name'], effective_from=date(2026, 1, 1),
                parameters=body['parameters'], source=s.pt_prefix, created_by=s.uid,
                created_at=row['created_at'], updated_at=row['updated_at'])
        assert row == expected_row
        expected[table][key] = expected_row
    assert after == expected, '本次保存改动了目标新增记录之外的业务资料'
    result = response.json()
    if operation == 'piece_batch':
        assert result['unchanged'] is False and set(result['version_ids']) == set(added)
    elif operation in ('piece_review', 'tax_input'):
        assert result['unchanged'] is False
    if operation in ('tax_input', 'tax_policy'):
        assert result['id'] in added and result['parameters'] == body['parameters']


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', CASES)
async def test_piecework_tax_recheck_after_actual_insert_wait(piece_tax_writer, operation, change):
    s = piece_tax_writer
    before = await business_state(s)
    path, body, normal_status = operation_request(s, operation)
    holder = s.factory()
    pending = revocation = None
    try:
        await holder.begin()
        holder_pid = await hold_insert_source(s, holder, operation)
        pending = asyncio.create_task(s.pt_worker.post(path, json=body))
        try:
            await observed_insert_wait(s, holder_pid, pending, operation)
            if change != 'none':
                if change == 'permission':
                    removed = {'piece_batch': 'payroll:piecework_write', 'piece_review': 'payroll:piecework_review',
                               'tax_input': 'payroll:write', 'tax_policy': 'payroll:write'}[operation]
                    values = {'permission_codes': [code for code in PERMISSIONS if code != removed]}
                elif change == 'display':
                    values = {'field_visibility': {}, 'expected_field_visibility': VISIBLE}
                else:
                    assert change == 'scope' and operation != 'tax_policy'
                    values = {'data_scope_type': 'self'}
                revocation = asyncio.create_task(patch_role(s.a, s.rid, values))
                try:
                    revoked = await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('等待期间管理员改权未完成；属于准备限制，不能据此认定业务越权') from None
                assert revoked.status_code == 200
                await observed_insert_wait(s, holder_pid, pending, operation)
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await business_state(s)
        print(json.dumps(dict(proof='PIECEWORK_TAX_ACTUAL_INSERT_WAIT', operation=operation, change=change,
            stage='database_maintenance_table_share' if operation == 'tax_policy' else 'source_foreign_key_row_wait',
            actual_insert_wait=True, status=response.status_code, business_unchanged=after == before,
            old_wages_unchanged=old_rows_equal(before, after, WAGE_TABLES),
            existing_tax_sources_unchanged=old_rows_equal(before, after, TAX_TABLES),
            protected_reviewed_locked_piecework_unchanged=old_rows_equal(before, after, PIECE_TABLES),
            added_records={table: len(after[table].keys() - before[table].keys())
                           for table in INSERT_TABLES.values()})))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            normal_effect(s, operation, body, response, before, after)
            if operation in ('piece_batch', 'piece_review'):
                ids = response.json()['version_ids'] if operation == 'piece_batch' else [s.pt_versions[s.pt_people[1]]]
                for version_id in ids:
                    readback = await s.a.get(f'{PIECE}/versions/{version_id}')
                    assert readback.status_code == 200
                    assert readback.json()['created_by'] == (s.uid if operation == 'piece_batch' else s.aid)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        # 失败也先释放真实数据库锁，再收齐请求；不留下后台写入。
        for task in (revocation, pending):
            if task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(task), 30)
                except Exception:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
