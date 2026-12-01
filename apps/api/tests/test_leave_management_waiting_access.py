"""HR请假、假别与额度维护：正常接口来源，真实数据库等待后撤权。"""
import asyncio
import json
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update

from app.models.annual_payment import AnnualBalanceEvent, AnnualPaymentPlan, AnnualPayrollRecord
from app.models.annual_recovery import AnnualRecoveryEvent, AnnualRecoveryRegistration
from app.models.approval import (
    ApprovalBusinessEffect, FlowActionLog, FlowCC, FlowInstance, FlowNodeDef,
    FlowNodeInstance, FlowTemplate, FlowTemplateVersion,
)
from app.models.attendance import (
    AttendanceChange, AttendanceMonthSummary, AttendanceShift, DailyAttendance,
    LeaveQuota, LeaveQuotaReview, LeaveRecord, LeaveType, LeaveUsage, PunchRecord, ShiftSchedule,
)
from app.models.hr import SalaryProfile
from app.models.payroll import (
    PayrollAdjustment, PayrollDetail, PayrollDetailItem, PayrollTask, PayslipIssue,
    SalaryItem, SalaryScheme, TaxLedger,
)
from app.models.system import Department, Employee, User
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import wait_for_holder


YEAR = 2026
DAY = date(2026, 11, 2)
ROOT = '/api/v1/attendance'
PERMISSIONS = ['attendance:read', 'attendance:write', 'leave:read', 'leave:write']
OPERATIONS = ['create_leave', 'cancel_leave', 'create_type', 'update_type',
    'delete_unused_type', 'disable_referenced_type', 'review', 'grant', 'annual']
SCOPED = ['create_leave', 'cancel_leave', 'review', 'grant', 'annual']
CASES = [(operation, change) for operation in OPERATIONS for change in ['none', 'permission']]
CASES += [(operation, 'scope') for operation in SCOPED]
# 全表、全列，只排除本批正常角色撤回/登录会改变的RBAC及User；不输出字段内容。
SNAPSHOT_MODELS = (
    Department, Employee, AttendanceShift, ShiftSchedule, PunchRecord, LeaveType,
    LeaveRecord, LeaveQuota, LeaveUsage, LeaveQuotaReview, AttendanceChange,
    DailyAttendance, AttendanceMonthSummary, FlowTemplate, FlowTemplateVersion,
    FlowNodeDef, FlowInstance, FlowNodeInstance, FlowActionLog, FlowCC, ApprovalBusinessEffect,
    SalaryProfile, SalaryScheme, SalaryItem, PayrollTask, PayrollDetail, PayrollDetailItem,
    PayrollAdjustment, TaxLedger, PayslipIssue, AnnualPaymentPlan, AnnualPayrollRecord,
    AnnualBalanceEvent, AnnualRecoveryRegistration, AnnualRecoveryEvent,
)


async def leave_state(s):
    result = {}
    async with s.factory() as db:
        for model in SNAPSHOT_MODELS:
            rows = (await db.scalars(select(model))).all()
            columns = model.__table__.columns
            keys = list(model.__table__.primary_key.columns)
            result[model.__tablename__] = {
                tuple(getattr(row, key.name) for key in keys):
                {column.name: deepcopy(getattr(row, column.name)) for column in columns}
                for row in rows}
    return result


async def post_ok(client, path, payload):
    response = await client.post(path, json=payload)
    assert response.status_code in (200, 201), (path, response.status_code)
    return response.json()


def type_payload(key, name, *, tenure=False):
    return dict(key=key, name=name, paid=False, unit='day', annual_quota=None,
        quota_mode='none', allow_half_day=True, gender_limit='none', min_unit='day',
        max_continuous_days=0, advance_notice_days=0, require_proof=False,
        quota_calc_mode='tenure' if tenure else 'none',
        annual_tenure_rules=[dict(years=0, days=5)] if tenure else None,
        special_kind='normal', ot_type_scope=None, ot_to_leave_ratio=1,
        expiry_months=0, is_public_rest=False, remark='独立请假权限合成设置')


def manual_payload(s, day, *, target=None):
    return dict(employee_id=s.lv_people[1] if target is None else target, leave_type='personal',
        start_date=str(day), end_date=str(day), start_minute=540, end_minute=1080,
        leave_days=1, reason='HR正常代录的合成整天事假')


async def grant(s, kind, people, amount=10):
    return await post_ok(s.admin, ROOT + '/leave-quotas/grant', dict(year=YEAR,
        items=[dict(employee_id=eid, leave_type=kind, granted_days=amount,
                    remark='独立合成初始额度') for eid in people]))


@pytest_asyncio.fixture
async def leave_manager(accounts):
    # accounts只创建两个User、两个Role及其关联，没有Employee；不借用其他业务夹具。
    s = accounts
    s.admin, response = await s.login(is_admin=True)
    assert response.status_code == 200
    s.lv_prefix = 'lv' + uuid4().hex[:10]
    s.lv_people, s.lv_departments, s.lv_types = [], [], {}
    s.lv_shift = None
    s.lv_original = await leave_state(s)
    s.lv_personal = None
    try:
        async with s.factory() as db:
            # calculate-annual会遍历所有在职与tenure假别，不能停用旧来源来缩小范围。
            active = (await db.scalars(select(Employee.id).where(Employee.status.in_(['active', 'probation'])))).all()
            tenure = (await db.scalars(select(LeaveType.id).where(
                LeaveType.status == 'active', LeaveType.quota_calc_mode == 'tenure'))).all()
            assert not active and not tenure, '隔离初始已有其他在职或司龄假别，本批准备限制；不得改旧资料凑数'
            personal = await db.scalar(select(LeaveType).where(LeaveType.key == 'personal'))
            assert personal is not None and personal.status == 'active'
            assert personal.count_mode == 'workday' and personal.min_unit == 'day'
            assert not personal.is_public_rest and personal.special_kind == 'normal'
            assert personal.gender_limit == 'none' and not personal.require_proof and not personal.expiry_months
            assert not personal.advance_notice_days and not personal.max_continuous_days
            s.lv_personal = {c.name: deepcopy(getattr(personal, c.name)) for c in LeaveType.__table__.columns}
            departments = [Department(code=s.lv_prefix + suffix, name='请假合成部门' + suffix,
                status='active', level=1) for suffix in ['A', 'B']]
            db.add_all(departments)
            await db.flush()
            s.lv_departments = [row.id for row in departments]
            people = [Employee(employee_no=s.lv_prefix + str(i), name='请假合成员工' + str(i),
                department_id=departments[0 if i < 2 else 1].id, status='active',
                hire_date=datetime(2024, 1, 1, tzinfo=timezone.utc)) for i in range(3)]
            db.add_all(people)
            await db.flush()
            s.lv_people = [row.id for row in people]
            user = await db.get(User, s.uid)
            user.employee_id = people[0].id
            await db.commit()

        # 手工生效来源、额度和排班都由正常管理员接口产生，不伪造审批或签名。
        shift = await post_ok(s.admin, ROOT + '/shifts', dict(code=s.lv_prefix, name='请假合成八小时班',
            start_minute=540, end_minute=1080, break_start_minute=720, break_end_minute=780))
        s.lv_shift = shift['id']
        await post_ok(s.admin, ROOT + '/schedule/assign', dict(items=[
            dict(employee_id=eid, work_date=str(DAY + timedelta(days=n)), shift_id=s.lv_shift)
            for eid in s.lv_people for n in [-1, 0, 1]]))
        for suffix, tenure in [('update', False), ('unused', False), ('review', False), ('tenure', True)]:
            key = s.lv_prefix + '_' + suffix
            body = type_payload(key, '合成假别' + suffix, tenure=tenure)
            result = await post_ok(s.admin, ROOT + '/leave-types', body)
            s.lv_types[suffix] = dict(id=result['id'], key=key, payload=body)
        for kind in ['personal', s.lv_types['review']['key'], s.lv_types['tenure']['key']]:
            await grant(s, kind, s.lv_people, amount=2 if kind == s.lv_types['tenure']['key'] else 10)
        s.lv_leave = (await post_ok(s.admin, ROOT + '/leaves', manual_payload(s, DAY)))['id']
        s.lv_control_leave = (await post_ok(s.admin, ROOT + '/leaves',
            manual_payload(s, DAY, target=s.lv_people[2])))['id']
        async with s.factory() as db:
            quotas = (await db.scalars(select(LeaveQuota).where(LeaveQuota.employee_id.in_(s.lv_people)))).all()
            s.lv_quotas = {(q.employee_id, q.leave_type): q.id for q in quotas}
            assert set((await db.scalars(select(Employee.id).where(
                Employee.status.in_(['active', 'probation'])))).all()) == set(s.lv_people)
            assert set((await db.scalars(select(LeaveType.id).where(
                LeaveType.status == 'active', LeaveType.quota_calc_mode == 'tenure'))).all()) == {s.lv_types['tenure']['id']}
        role = await patch_role(s.admin, s.rid, dict(permission_codes=PERMISSIONS, data_scope_type='company'))
        assert role.status_code == 200
        s.worker, response = await s.login()
        assert response.status_code == 200 and s.worker.cookies.get('session_id')
        me = await s.worker.get('/api/v1/auth/me')
        assert me.status_code == 200 and not me.json()['is_super']
        yield s
    finally:
        async with s.factory() as db:
            if s.lv_people:
                ids = s.lv_people
                quota_ids = select(LeaveQuota.id).where(LeaveQuota.employee_id.in_(ids))
                await db.execute(delete(LeaveQuotaReview).where(LeaveQuotaReview.quota_id.in_(quota_ids)))
                for model in [AttendanceChange, LeaveUsage, LeaveRecord, LeaveQuota, ShiftSchedule]:
                    await db.execute(delete(model).where(model.employee_id.in_(ids)))
                user = await db.get(User, s.uid)
                user.employee_id = None
                await db.flush()
                await db.execute(delete(Employee).where(Employee.id.in_(ids)))
            await db.execute(delete(LeaveType).where(LeaveType.key.startswith(s.lv_prefix + '_')))
            if s.lv_personal is not None:
                # 只有引用停用分支以原personal为目标；完整恢复该隔离seed原字段/时间戳。
                await db.execute(update(LeaveType).where(LeaveType.id == s.lv_personal['id'])
                    .values(**{k: v for k, v in s.lv_personal.items() if k != 'id'}))
            if s.lv_shift is not None:
                await db.execute(delete(AttendanceShift).where(AttendanceShift.id == s.lv_shift))
            if s.lv_departments:
                await db.execute(delete(Department).where(Department.id.in_(s.lv_departments)))
            await db.commit()
        assert await leave_state(s) == s.lv_original, '清理后原业务全字段快照未恢复'


async def leave_operation(s, operation):
    if operation == 'create_leave':
        return 'POST', ROOT + '/leaves', manual_payload(s, DAY + timedelta(days=1)), 201
    if operation == 'cancel_leave':
        return 'PATCH', ROOT + '/leaves/' + str(s.lv_leave), {'status': 'cancelled'}, 200
    if operation in ['create_type', 'update_type']:
        body = type_payload(s.lv_prefix + '_new', '新增合成假别') if operation == 'create_type' else deepcopy(s.lv_types['update']['payload'])
        if operation == 'update_type':
            body['name'] = '改名后的合成假别'
            body['paid'] = True
            body['remark'] = '明确修改计薪标记及名称'
        return ('POST', ROOT + '/leave-types', body, 201) if operation == 'create_type' else (
            'PUT', ROOT + '/leave-types/' + str(s.lv_types['update']['id']), body, 200)
    if operation in ['delete_unused_type', 'disable_referenced_type']:
        key = s.lv_types['unused']['id'] if operation == 'delete_unused_type' else s.lv_personal['id']
        return 'DELETE', ROOT + '/leave-types/' + str(key), None, 200
    if operation == 'review':
        qid = s.lv_quotas[(s.lv_people[1], s.lv_types['review']['key'])]
        path = ROOT + '/leave-quotas/' + str(qid) + '/review'
        response = await s.admin.get(path)
        assert response.status_code == 200
        return 'POST', path, dict(preview_token=response.json()['preview_token'], historical_days='1',
            reason='HR核实独立合成历史占用为一天'), 200
    if operation == 'grant':
        return 'POST', ROOT + '/leave-quotas/grant', dict(year=YEAR, items=[
            dict(employee_id=eid, leave_type=s.lv_types['review']['key'], granted_days=12,
                remark='本次正常批量调整为十二天') for eid in s.lv_people[1:]]), 200
    return 'POST', ROOT + '/leave-quotas/calculate-annual?year=' + str(YEAR), {}, 200


def accept_timestamps(expected, after):
    for field in ['created_at', 'updated_at']:
        if field in expected:
            expected[field] = after[field]


def changed_quota(s, expected, after, employee, kind, **changes):
    key = (s.lv_quotas[(employee, kind)],)
    row = expected['leave_quota'][key]
    row.update(changes)
    accept_timestamps(row, after['leave_quota'][key])


def added_row(expected, before, after, table):
    keys = set(after[table]) - set(before[table])
    assert len(keys) == 1
    key = keys.pop()
    row = after[table][key]
    expected[table][key] = deepcopy(row)
    return row


def normal_effect(s, operation, payload, response, before, after):
    expected = deepcopy(before)
    if operation == 'create_type':
        row = added_row(expected, before, after, 'leave_type')
        assert row['id'] == response.json()['id'] and row['status'] == 'active'
        for field, value in payload.items():
            if field in ['annual_quota', 'max_continuous_days', 'ot_to_leave_ratio'] and value is not None:
                value = Decimal(str(value))
            assert row[field] == value
    elif operation == 'update_type':
        key = (s.lv_types['update']['id'],)
        row = expected['leave_type'][key]
        row.update(name=payload['name'], paid=True, remark=payload['remark'])
        accept_timestamps(row, after['leave_type'][key])
    elif operation == 'delete_unused_type':
        expected['leave_type'].pop((s.lv_types['unused']['id'],))
    elif operation == 'disable_referenced_type':
        key = (s.lv_personal['id'],)
        expected['leave_type'][key]['status'] = 'disabled'
        accept_timestamps(expected['leave_type'][key], after['leave_type'][key])
        assert response.json()['id'] == key[0] and '停用' in response.json()['message']
    elif operation in ['create_leave', 'cancel_leave']:
        if operation == 'create_leave':
            row = added_row(expected, before, after, 'leave_record')
            record_id = row['id']
            assert record_id == response.json()['id']
            for field, value in payload.items():
                if field in ['start_date', 'end_date']:
                    value = date.fromisoformat(value)
                if field == 'leave_days':
                    value = Decimal('1')
                assert row[field] == value
            assert row['status'] == 'approved' and row['approval_instance_id'] is None
            usage = added_row(expected, before, after, 'leave_usage')
            assert usage['employee_id'] == s.lv_people[1] and usage['leave_record_id'] == record_id
            assert usage['instance_id'] is None and usage['leave_type'] == 'personal' and usage['state'] == 'used'
            calc = usage['calculation']
            assert calc['minutes'] == 480 and calc['days'] == '1.000000'
            assert calc['allocations'] == {str(YEAR): '1.000000'} and calc['managed'] == {str(YEAR): '1.000000'}
            day = DAY + timedelta(days=1)
            assert calc['interval'] == [day.toordinal() * 1440 + 540, day.toordinal() * 1440 + 1080]
            used = Decimal('2')
        else:
            record_id = s.lv_leave
            key = (record_id,)
            expected['leave_record'][key]['status'] = 'cancelled'
            accept_timestamps(expected['leave_record'][key], after['leave_record'][key])
            usage_key = next(k for k, v in before['leave_usage'].items() if v['leave_record_id'] == record_id)
            expected['leave_usage'][usage_key]['state'] = 'released'
            accept_timestamps(expected['leave_usage'][usage_key], after['leave_usage'][usage_key])
            day = DAY
            used = Decimal('0')
        changed_quota(s, expected, after, s.lv_people[1], 'personal', used_days=used)
        change = added_row(expected, before, after, 'attendance_change')
        assert change['employee_id'] == s.lv_people[1] and change['leave_record_id'] == record_id
        assert change['special_record_id'] is None and change['start_date'] == day and change['end_date'] == day
        assert change['reason'] == '请假记录已变化，请重新计算考勤'
    elif operation == 'review':
        kind = s.lv_types['review']['key']
        qid = s.lv_quotas[(s.lv_people[1], kind)]
        changed_quota(s, expected, after, s.lv_people[1], kind, used_days=Decimal('1'))
        row = added_row(expected, before, after, 'leave_quota_review')
        assert row['id'] == response.json()['id'] and not response.json()['idempotent']
        assert row['quota_id'] == qid and row['actor_id'] == s.uid and row['historical_days'] == Decimal('1')
        assert row['preview_token'] == payload['preview_token'] and row['reason'] == payload['reason']
        assert row['evidence'] == dict(records=[], before_used_days='0.000000', after_used_days='1',
            granted_days='10.000000', reserved_days='0.000000', managed_used_days='0')
    elif operation == 'grant':
        assert response.json()['count'] == 2
        for employee in s.lv_people[1:]:
            changed_quota(s, expected, after, employee, s.lv_types['review']['key'],
                granted_days=Decimal('12'), source='manual', remark='本次正常批量调整为十二天')
    else:
        assert response.json()['count'] == 3
        for employee in s.lv_people:
            changed_quota(s, expected, after, employee, s.lv_types['tenure']['key'],
                granted_days=Decimal('5'), source='tenure', remark='按司龄自动计算（入职 2024-01-01）')
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', CASES)
async def test_leave_management_rechecks_after_real_database_wait(leave_manager, operation, change):
    s = leave_manager
    method, path, payload, normal_status = await leave_operation(s, operation)
    before = await leave_state(s)
    holder = s.factory()
    pending = None
    revocation = None
    try:
        await holder.begin()
        if operation == 'create_type':
            await holder.execute(text("SELECT pg_advisory_xact_lock(hashtext('hrms-attendance-inputs'))"))
            stage = 'attendance_sources'
        elif operation in ['update_type', 'delete_unused_type', 'disable_referenced_type']:
            key = s.lv_personal['id'] if operation == 'disable_referenced_type' else s.lv_types[
                'update' if operation == 'update_type' else 'unused']['id']
            await holder.execute(select(LeaveType.id).where(LeaveType.id == key).with_for_update())
            stage = 'leave_type_target_write'
        else:
            employee = s.lv_people[2] if operation in ['grant', 'annual'] else s.lv_people[1]
            kind = 'personal' if operation in ['create_leave', 'cancel_leave'] else s.lv_types[
                'tenure' if operation == 'annual' else 'review']['key']
            qid = s.lv_quotas[(employee, kind)]
            await holder.execute(select(LeaveQuota.id).where(LeaveQuota.id == qid).with_for_update())
            stage = 'later_batch_quota' if operation in ['grant', 'annual'] else 'existing_quota'
        pid = await holder.scalar(text('SELECT pg_backend_pid()'))
        pending = asyncio.create_task(s.worker.request(method, path, json=payload))
        try:
            await wait_for_holder(s, pid, pending)
            if change == 'permission':
                removed = 'attendance:write' if operation.endswith('type') else 'leave:write'
                revocation = asyncio.create_task(patch_role(s.admin, s.rid,
                    {'permission_codes': [code for code in PERMISSIONS if code != removed]}))
            elif change == 'scope':
                revocation = asyncio.create_task(patch_role(s.admin, s.rid, {'data_scope_type': 'self'}))
            if revocation is not None:
                try:
                    result = await asyncio.wait_for(asyncio.shield(revocation), 30)
                except asyncio.TimeoutError:
                    raise AssertionError('业务等待期间管理员撤权未完成，本项准备限制，不能认定收权漏洞') from None
                assert result.status_code == 200
                assert not pending.done()
        finally:
            await holder.rollback()
            await holder.close()
        response = await asyncio.wait_for(pending, 30)
        after = await leave_state(s)
        print(json.dumps(dict(proof='LEAVE_MANAGEMENT_DATABASE_WAIT', operation=operation, stage=stage,
            change=change, status=response.status_code, original_records_unchanged=after == before)))
        assert response.status_code == (normal_status if change == 'none' else 401)
        if change == 'none':
            normal_effect(s, operation, payload, response, before, after)
        else:
            assert after == before
    finally:
        await holder.rollback()
        await holder.close()
        for task in (revocation, pending):
            if task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(task), 30)
                except Exception:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
