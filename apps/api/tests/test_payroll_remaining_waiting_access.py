"""工资方案、工资条发放和本人确认：真实等待后的最新角色保护。

只在服务器隔离库运行。基础资料沿用真实工资夹具；所有锁定工资均由正常试算和锁定接口生成。
"""
import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, or_, select, text

from app.models.attendance import AttendanceShift, DailyAttendance, PunchRecord, ShiftSchedule
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import (
    PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask,
    PayslipIssue, SalaryItem, SalaryScheme, TaxLedger,
)
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.system import Employee
from tests.payroll_tax_fixtures import seed_tax_configuration
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions
from tests.test_insurance_piecework_visibility import role_login
from tests.test_training_write_access import wait_for_holder

ROOT = '/api/v1/payroll'
VISIBLE = {'payroll:view_amount': {'payroll': 'visible'}}
PERMISSIONS = ['payroll:read', 'payroll:write', 'payroll:issue_payslip']
SCHEME_CASES = [(operation, change) for operation in (
    'scheme_create', 'scheme_publish', 'scheme_unpublish',
    'item_create', 'item_update', 'item_delete') for change in ('none', 'permission')]
SCHEME_CASES += [('scheme_create', 'display'), ('item_update', 'display')]
ISSUE_CASES = [(operation, change) for operation in ('issue_one', 'issue_batch')
               for change in ('none', 'permission', 'display', 'scope')]
ACK_CASES = [('acknowledge', change) for change in ('none', 'permission', 'unbind')]


async def post_ok(s, path, body, status=200):
    result = await s.a.post(path, json=body)
    assert result.status_code == status, result.text
    return result.json()


@pytest_asyncio.fixture
async def payroll_writer(payroll_transactions):
    s = payroll_transactions
    prefix = 'PW-' + uuid4().hex[:12]
    s.payroll_prefix = prefix
    s.payroll_other = None
    s.payroll_policy = None
    s.payroll_scheme = None
    try:
        async with s.factory() as db:
            person = Employee(employee_no=prefix, name='工资条整批权限对照员工', status='active',
                              hire_date=datetime(2026, 11, 1, tzinfo=timezone.utc))
            db.add(person)
            await db.flush()
            s.payroll_other = person.id
            db.add(SalaryProfile(employee_id=person.id, effective_from=date(2026, 1, 1),
                                 monthly_salary=Decimal('100000'), status='active'))
            original_insurance = await db.scalar(select(EmployeeInsurance).where(EmployeeInsurance.employee_id == s.eid))
            values = {c.name: deepcopy(getattr(original_insurance, c.name)) for c in EmployeeInsurance.__table__.columns
                      if c.name not in ('id', 'employee_id', 'created_at', 'updated_at')}
            db.add(EmployeeInsurance(employee_id=person.id, **values))
            shift_id = await db.scalar(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id == s.eid).limit(1))
            for offset in range(30):
                day = date(2026, 11, 1) + timedelta(days=offset)
                db.add(ShiftSchedule(employee_id=person.id, work_date=day, shift_id=shift_id))
                db.add_all([PunchRecord(employee_id=person.id, work_date=day, punch_type=side,
                    punch_minute=minute, source_system='csv', external_id=f'{prefix}-{day}-{side}',
                    content_hash='f' * 64) for side, minute in [('punch_in', 540), ('punch_out', 1080)]])
            s.payroll_policy = await seed_tax_configuration(db, [person.id], actor=s.aid)
            await db.commit()
        # 不直接制造已锁定状态：正常计算两人的完整月份，再实际锁定同一工资任务。
        result = await post_ok(s, '/api/v1/attendance/calculate', dict(
            employee_ids=[s.payroll_other], start_date='2026-11-01', end_date='2026-11-30'))
        assert result['computed_days'] == 30
        # 原夹具的两份单人工资草稿保留，不能在同一任务中改换人员范围。
        async def original_drafts():
            async with s.factory() as db:
                details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(s.tids))
                conditions = {PayrollTask: PayrollTask.id.in_(s.tids),
                    PayrollDetail: PayrollDetail.task_id.in_(s.tids),
                    PayrollDetailItem: PayrollDetailItem.detail_id.in_(details)}
                result = {}
                for model, condition in conditions.items():
                    rows = (await db.scalars(select(model).where(condition).order_by(model.id))).all()
                    result[model.__tablename__] = [deepcopy({c.name: getattr(row, c.name)
                        for c in model.__table__.columns}) for row in rows]
                return result
        drafts_before = await original_drafts()
        wage_scheme = await post_ok(s, ROOT + '/schemes', dict(code=prefix + '-WAGE',
            name='两人工资条权限专用方案', effective_from='2026-01-01'), 201)
        wage_scheme_id = wage_scheme['id']
        s.schemes.append(wage_scheme_id)
        for code, name, formula, kind in [
            ('BASE', '核对应发工资', 'base_salary', 'income'),
            ('SIHF', '个人社保公积金', 'si_employee + hf_employee', 'deduction'),
        ]:
            await post_ok(s, f'{ROOT}/schemes/{wage_scheme_id}/items', dict(
                code=code, name=name, formula=formula, item_type=kind), 201)
        await post_ok(s, f'{ROOT}/schemes/{wage_scheme_id}/publish', {})
        calculated = await post_ok(s, ROOT + '/calculate', dict(period='2026-11',
            scheme_id=wage_scheme_id, employee_ids=[s.eid, s.payroll_other]))
        s.payroll_task = calculated['task_id']
        await post_ok(s, f'{ROOT}/tasks/{s.payroll_task}/lock', {})
        assert await original_drafts() == drafts_before
        async with s.factory() as db:
            details = (await db.scalars(select(PayrollDetail).where(PayrollDetail.task_id == s.payroll_task)
                       .order_by(PayrollDetail.id))).all()
            assert len(details) == 2 and {row.employee_id for row in details} == {s.eid, s.payroll_other}
            assert all(row.status == 'locked' for row in details)
            s.payroll_details = [row.id for row in details]
            s.payroll_own_detail = next(row.id for row in details if row.employee_id == s.eid)
        draft = await post_ok(s, ROOT + '/schemes', dict(code=prefix, name='工资方案权限专用草稿',
                             effective_from='2026-01-01'), 201)
        s.payroll_scheme = draft['id']
        first = await post_ok(s, f'{ROOT}/schemes/{s.payroll_scheme}/items', dict(
            code='FIRST', name='独立核对项目', formula='100', item_type='income'), 201)
        s.payroll_item = first['id']
        s.payroll_worker = await role_login(s, PERMISSIONS, VISIBLE)
        current = await s.payroll_worker.get('/api/v1/auth/me')
        assert current.status_code == 200 and current.json()['field_visibility'] == VISIBLE
        yield s
    finally:
        # 员工自助确认可能绑定或解绑账号，先用正常管理入口恢复本人关联为空。
        response = await patch_user(s.a, s.uid, dict(clear_employee=True))
        assert response.status_code == 200
        async with s.factory() as db:
            relevant = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(
                select(PayrollTask.id).where(PayrollTask.scheme_id.in_(s.schemes))))
            await db.execute(delete(PayslipIssue).where(PayslipIssue.detail_id.in_(relevant)))
            if s.payroll_other is not None:
                own_details = select(PayrollDetail.id).where(PayrollDetail.employee_id == s.payroll_other)
                await db.execute(delete(PayrollAdjustment).where(PayrollAdjustment.detail_id.in_(own_details)))
                await db.execute(delete(PayrollDetailItem).where(PayrollDetailItem.detail_id.in_(own_details)))
                await db.execute(delete(PayrollDetail).where(PayrollDetail.employee_id == s.payroll_other))
                for model in (TaxLedger, DailyAttendance, PunchRecord, ShiftSchedule, SalaryProfile,
                              EmployeeInsurance, PayrollTaxInput):
                    await db.execute(delete(model).where(model.employee_id == s.payroll_other))
                await db.execute(delete(Employee).where(Employee.id == s.payroll_other))
            if s.payroll_policy is not None:
                await db.execute(delete(PayrollTaxPolicy).where(PayrollTaxPolicy.id == s.payroll_policy))
            own_schemes = select(SalaryScheme.id).where(SalaryScheme.code.in_([prefix, prefix + '-NEW']))
            await db.execute(delete(SalaryItem).where(SalaryItem.scheme_id.in_(own_schemes)))
            await db.execute(delete(SalaryScheme).where(SalaryScheme.id.in_(own_schemes)))
            await db.commit()


async def snapshot(s):
    ids = [s.eid, s.payroll_other]
    scheme_ids = select(SalaryScheme.id).where(or_(SalaryScheme.id.in_(s.schemes),
                                SalaryScheme.code.in_([s.payroll_prefix, s.payroll_prefix + '-NEW'])))
    tasks = select(PayrollTask.id).where(PayrollTask.scheme_id.in_(scheme_ids))
    details = select(PayrollDetail.id).where(PayrollDetail.task_id.in_(tasks))
    clauses = {
        Employee: Employee.id.in_(ids), SalaryProfile: SalaryProfile.employee_id.in_(ids),
        EmployeeInsurance: EmployeeInsurance.employee_id.in_(ids),
        SiPolicy: SiPolicy.id.in_(select(EmployeeInsurance.policy_id).where(EmployeeInsurance.employee_id.in_(ids))),
        SiPolicyRate: SiPolicyRate.policy_id.in_(select(EmployeeInsurance.policy_id).where(EmployeeInsurance.employee_id.in_(ids))),
        PayrollTaxPolicy: PayrollTaxPolicy.id.in_(select(PayrollTaxInput.policy_id).where(PayrollTaxInput.employee_id.in_(ids))),
        AttendanceShift: AttendanceShift.id.in_(select(ShiftSchedule.shift_id).where(ShiftSchedule.employee_id.in_(ids))),
        ShiftSchedule: ShiftSchedule.employee_id.in_(ids), PunchRecord: PunchRecord.employee_id.in_(ids),
        DailyAttendance: DailyAttendance.employee_id.in_(ids),
        SalaryScheme: SalaryScheme.id.in_(scheme_ids), SalaryItem: SalaryItem.scheme_id.in_(scheme_ids),
        PayrollTask: PayrollTask.id.in_(tasks), PayrollDetail: PayrollDetail.id.in_(details),
        PayrollDetailItem: PayrollDetailItem.detail_id.in_(details),
        PayrollAdjustment: PayrollAdjustment.detail_id.in_(details),
        TaxLedger: TaxLedger.employee_id.in_(ids), PayrollTaxInput: PayrollTaxInput.employee_id.in_(ids),
        PayslipIssue: PayslipIssue.detail_id.in_(details),
    }
    async with s.factory() as db:
        state = {}
        for model, clause in clauses.items():
            rows = (await db.scalars(select(model).where(clause).order_by(*model.__table__.primary_key.columns))).all()
            state[model.__tablename__] = {row.id if hasattr(row, 'id') else tuple(getattr(row, c.name)
                for c in model.__table__.primary_key.columns): deepcopy({c.name: getattr(row, c.name)
                for c in model.__table__.columns}) for row in rows}
        return state


async def prepare(s, operation):
    if operation == 'scheme_unpublish':
        await post_ok(s, f'{ROOT}/schemes/{s.payroll_scheme}/publish', {})
    elif operation == 'acknowledge':
        await post_ok(s, f'{ROOT}/tasks/{s.payroll_task}/issue-payslips', {})
        assert (await patch_user(s.a, s.uid, dict(employee_id=s.eid))).status_code == 200
        s.payroll_worker = await role_login(s, ['portal:access'], {})
        current = await s.payroll_worker.get('/api/v1/auth/me')
        assert current.status_code == 200 and current.json()['field_visibility'] == {}


def command(s, operation):
    scheme = f'{ROOT}/schemes/{s.payroll_scheme}'
    if operation == 'scheme_create':
        return 'POST', ROOT + '/schemes', dict(code=s.payroll_prefix + '-NEW',
            name='等待后创建的方案', effective_from='2026-01-01'), 201
    if operation in ('scheme_publish', 'scheme_unpublish'):
        return 'POST', scheme + ('/publish' if operation == 'scheme_publish' else '/unpublish'), {}, 200
    if operation == 'item_create':
        return 'POST', scheme + '/items', dict(code='SECOND', name='等待后新增项目', formula='200', item_type='income'), 201
    if operation == 'item_update':
        return 'PUT', scheme + f'/items/{s.payroll_item}', dict(name='等待后修改项目', formula='101'), 200
    if operation == 'item_delete':
        return 'DELETE', scheme + f'/items/{s.payroll_item}', None, 200
    if operation == 'issue_one':
        return 'POST', f'{ROOT}/details/{s.payroll_own_detail}/payslip', {}, 201
    if operation == 'issue_batch':
        return 'POST', f'{ROOT}/tasks/{s.payroll_task}/issue-payslips', {}, 200
    assert operation == 'acknowledge'
    return 'POST', f'{ROOT}/my/payslips/{s.payroll_own_detail}/acknowledge', {}, 200


async def block(s, operation):
    blocker = s.factory()
    await blocker.begin()
    if operation == 'scheme_create':
        # 只占用本夹具的同code/version唯一键；回滚放锁后正常请求可以完成插入。
        blocker.add(SalaryScheme(code=s.payroll_prefix + '-NEW', name='唯一键等待占位，最终回滚',
                                effective_from=date(2026, 1, 1), status='draft', version='v1'))
        await blocker.flush()
    elif operation in ('scheme_publish', 'scheme_unpublish', 'item_create'):
        await blocker.execute(select(SalaryScheme.id).where(SalaryScheme.id == s.payroll_scheme).with_for_update())
    elif operation in ('item_update', 'item_delete'):
        await blocker.execute(select(SalaryItem.id).where(SalaryItem.id == s.payroll_item).with_for_update())
    elif operation in ('issue_one', 'issue_batch'):
        detail = s.payroll_own_detail if operation == 'issue_one' else s.payroll_details[-1]
        await blocker.execute(select(PayrollDetail.id).where(PayrollDetail.id == detail).with_for_update())
    else:
        await blocker.execute(select(PayslipIssue.id).where(PayslipIssue.detail_id == s.payroll_own_detail).with_for_update())
    return blocker, await blocker.scalar(text('SELECT pg_backend_pid()'))


async def revoke(s, operation, change):
    if change == 'none':
        return
    if change == 'unbind':
        response = await patch_user(s.a, s.uid, dict(clear_employee=True))
        assert response.status_code == 200
        current = await s.a.get('/api/v1/rbac/users', params=dict(user_id=s.uid))
        assert current.status_code == 200 and current.json()['total'] == 1
        assert current.json()['items'][0]['employee_id'] is None
        return
    if change == 'display':
        values = dict(field_visibility={}, expected_field_visibility=VISIBLE)
    elif change == 'scope':
        values = dict(data_scope_type='self')
    else:
        removed = 'portal:access' if operation == 'acknowledge' else 'payroll:issue_payslip' if operation.startswith('issue_') else 'payroll:write'
        values = dict(permission_codes=[code for code in (['portal:access'] if operation == 'acknowledge' else PERMISSIONS) if code != removed])
    assert (await patch_role(s.a, s.rid, values)).status_code == 200


def assert_normal(s, operation, response, before, after):
    expected = deepcopy(before)
    if operation == 'scheme_create':
        added = set(after['salary_scheme']) - set(before['salary_scheme'])
        assert len(added) == 1 and response.json()['id'] in added
        row = after['salary_scheme'][response.json()['id']]
        assert row['code'] == s.payroll_prefix + '-NEW' and row['status'] == 'draft'
        expected['salary_scheme'][row['id']] = row
    elif operation in ('scheme_publish', 'scheme_unpublish'):
        row = after['salary_scheme'][s.payroll_scheme]
        assert row['status'] == ('published' if operation == 'scheme_publish' else 'draft')
        expected['salary_scheme'][s.payroll_scheme].update(status=row['status'], updated_at=row['updated_at'])
    elif operation == 'item_create':
        added = set(after['salary_item']) - set(before['salary_item'])
        assert len(added) == 1 and response.json()['id'] in added
        row = after['salary_item'][response.json()['id']]
        assert row['code'] == 'SECOND' and row['formula'] == '200' and row['scheme_id'] == s.payroll_scheme
        expected['salary_item'][row['id']] = row
    elif operation == 'item_update':
        row = after['salary_item'][s.payroll_item]
        assert row['name'] == '等待后修改项目' and row['formula'] == '101'
        expected['salary_item'][s.payroll_item].update(name=row['name'], formula=row['formula'], updated_at=row['updated_at'])
    elif operation == 'item_delete':
        assert s.payroll_item not in after['salary_item']
        del expected['salary_item'][s.payroll_item]
    elif operation.startswith('issue_'):
        added = set(after['payslip_issue']) - set(before['payslip_issue'])
        wanted = [s.payroll_own_detail] if operation == 'issue_one' else s.payroll_details
        assert len(added) == len(wanted)
        rows = [after['payslip_issue'][key] for key in added]
        assert {row['detail_id'] for row in rows} == set(wanted)
        assert all(not row['acknowledged'] and row['issue_channel'] == 'onsite' and row['issued_at'] for row in rows)
        if operation == 'issue_batch':
            assert response.json()['issued'] == 2 and response.json()['skipped'] == 0
        for row in rows:
            expected['payslip_issue'][row['id']] = row
    else:
        row = next(row for row in after['payslip_issue'].values() if row['detail_id'] == s.payroll_own_detail)
        assert row['acknowledged'] is True
        expected['payslip_issue'][row['id']].update(acknowledged=True, updated_at=row['updated_at'])
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', SCHEME_CASES + ISSUE_CASES + ACK_CASES)
async def test_payroll_remaining_writes_recheck_after_real_database_wait(payroll_writer, operation, change):
    s = payroll_writer
    await prepare(s, operation)
    before = await snapshot(s)
    method, path, body, success = command(s, operation)
    blocker, holder = await block(s, operation)
    pending = asyncio.create_task(s.payroll_worker.request(method, path, json=body))
    try:
        await wait_for_holder(s, holder, pending)
        await revoke(s, operation, change)
        assert not pending.done()
    finally:
        await blocker.rollback()
        await blocker.close()
        response = await asyncio.wait_for(pending, 30)
    after = await snapshot(s)
    print(json.dumps(dict(proof='PAYROLL_REMAINING_WAIT_ACCESS', operation=operation, change=change,
        actual_status=response.status_code, business_unchanged=after == before,
        new_payslips=len(set(after['payslip_issue']) - set(before['payslip_issue'])),
        wages_and_tax_unchanged=all(after[key] == before[key] for key in (
            'payroll_task', 'payroll_detail', 'payroll_detail_item', 'payroll_adjustment', 'tax_ledger', 'payroll_tax_input')))))
    assert response.status_code == (success if change == 'none' else 401)
    if change == 'none':
        assert_normal(s, operation, response, before, after)
    else:
        assert after == before
