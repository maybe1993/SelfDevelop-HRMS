"""八个加班规则入口：真实角色、合法版本、业务锁与维护等待分别核对。"""
import asyncio
import json
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text

from app.models.attendance import (
    AttendanceChange, AttendancePeriod, AttendanceShift, AttendanceSpecial, DailyAttendance,
    OvertimeRule, PunchRecord, ScheduleCompliance, ShiftSchedule,
)
from app.models.approval import FlowActionLog, FlowInstance, OvertimeApprovalEffect
from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent
from app.models.overtime_cap import OvertimeCapEvent, OvertimeCapVersion
from app.models.hr import SalaryProfile
from app.models.insurance import EmployeeInsurance, SiPolicy, SiPolicyRate
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollTask, SalaryItem, SalaryScheme, TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput, PayrollTaxPolicy
from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from app.services.overtime_execution import FIXED
from app.services.rule_versions import digest, snapshot as rule_snapshot
from app.services.schedule_period_rules import period_snapshot
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_training_write_access import training_writer, wait_for_holder
from tests.test_payroll_transactions import payroll_transactions


RULES = '/api/v1/attendance/overtime-rules'
VERSIONS = '/api/v1/attendance/rule-versions'
CAPS = '/api/v1/attendance/settings/overtime-cap-versions'
MANAGER = ('version_create', 'version_enable', 'cap_create', 'cap_enable')
OPERATIONS = ('classic_create', 'classic_update', 'classic_disable', 'classic_enable', *MANAGER)
CASES = [(operation, change) for operation in OPERATIONS for change in ('none', 'permission')]
CASES += [(operation, 'scope') for operation in MANAGER]
MODELS = (
    Employee, OvertimeRule, AttendanceRuleVersion, OvertimeExecutionEvent,
    ScheduleCompliance, AttendancePeriod, OvertimeCapVersion, OvertimeCapEvent,
    AttendanceShift, ShiftSchedule, PunchRecord, DailyAttendance, AttendanceSpecial, AttendanceChange,
    FlowInstance, FlowActionLog, OvertimeApprovalEffect, AttendanceLock, AttendanceLockEvent,
    SalaryScheme, SalaryItem, SalaryProfile, EmployeeInsurance, SiPolicy, SiPolicyRate,
    PayrollTaxInput, PayrollTaxPolicy, PayrollTask, PayrollDetail, PayrollDetailItem, TaxLedger,
)


async def post(client, path, payload, status=200):
    response = await client.post(path, json=payload)
    assert response.status_code == status, response.text
    return response.json()


def rule_body(s, suffix, remark=None):
    return dict(FIXED, code=s.ot_prefix + suffix, name='加班等待专用合成规则' + suffix,
        rule_type='workday', scope_values=[s.ot_target], ratio=1.5, compensatory_ratio=1,
        min_apply_hours=0, min_minutes=30, round_minutes=30, step_minutes=30,
        max_minutes_per_day=0, rest_fixed_segments=None, remark=remark)


@pytest_asyncio.fixture
async def overtime_writer(training_writer, payroll_transactions):
    s = training_writer
    assert s is payroll_transactions
    # 共享夹具的 eid/worker/schemes 归原夹具；本批字段全部另用 ot_ 前缀。
    s.ot_prefix = 'otw_' + uuid4().hex[:12]
    s.ot_target = s.people[1]
    s.ot_day = date.today() + timedelta(days=90)
    s.ot_rules = []
    s.ot_period = s.ot_compliance = None
    try:
        for suffix in ('_classic', '_execution'):
            saved = await post(s.admin, RULES, rule_body(s, suffix), 201)
            s.ot_rules.append(saved['id'])
        source = await s.admin.get(f'{VERSIONS}/sources/{s.ot_rules[1]}')
        assert source.status_code == 200
        s.ot_execution = await post(s.admin, VERSIONS, dict(source_id=s.ot_rules[1],
            expected_digest=source.json()['digest'], effective_from=str(s.ot_day),
            effective_to=str(s.ot_day)), 201)
        result = await patch_role(s.admin, s.rid, dict(data_scope_type='company',
            permission_codes=['attendance:read', 'attendance:overtime_rule_manage','attendance:write', 'attendance:calculate']))
        assert result.status_code == 200
        s.ot_worker, result = await s.login()
        assert result.status_code == 200
        me = await s.ot_worker.get('/api/v1/auth/me')
        assert me.status_code == 200 and not me.json()['is_super'] and me.json()['data_scope_unrestricted']
        assert me.json()['employee_id'] == s.people[0] != s.ot_target
        assert me.json()['employee_id'] != s.eid  # 不是工资夹具另建的员工。
        yield s
    finally:
        async with s.factory() as db:
            cap_ids = select(OvertimeCapVersion.id).where(OvertimeCapVersion.source_id == s.ot_compliance)
            await db.execute(delete(OvertimeCapEvent).where(OvertimeCapEvent.version_id.in_(cap_ids)))
            await db.execute(delete(OvertimeCapVersion).where(OvertimeCapVersion.source_id == s.ot_compliance))
            rule_ids = select(OvertimeRule.id).where(OvertimeRule.code.startswith(s.ot_prefix))
            version_ids = select(AttendanceRuleVersion.id).where(AttendanceRuleVersion.source_id.in_(rule_ids))
            await db.execute(delete(OvertimeExecutionEvent).where(OvertimeExecutionEvent.version_id.in_(version_ids)))
            await db.execute(delete(AttendanceRuleVersion).where(AttendanceRuleVersion.source_id.in_(rule_ids)))
            await db.execute(delete(OvertimeRule).where(OvertimeRule.code.startswith(s.ot_prefix)))
            if s.ot_compliance is not None:
                await db.execute(delete(ScheduleCompliance).where(ScheduleCompliance.id == s.ot_compliance))
            if s.ot_period is not None:
                await db.execute(delete(AttendancePeriod).where(AttendancePeriod.id == s.ot_period))
            await db.commit()


async def prepare(s, operation):
    if operation == 'classic_enable':
        response = await s.admin.delete(f'{RULES}/{s.ot_rules[0]}')
        assert response.status_code == 200
    s.ot_cap = None
    if operation.startswith('cap_'):
        period = await post(s.admin, '/api/v1/attendance/settings/periods', dict(
            name=s.ot_prefix + '-完整周期', start_day=s.ot_day.day, end_day=s.ot_day.day,
            cross_month=False, scope_type='department', scope_values=[s.departments[0]], is_default=False), 201)
        s.ot_period = period['id']
        compliance = await post(s.admin, '/api/v1/attendance/settings/compliances', dict(
            name=s.ot_prefix + '-上限来源', ot_block_hours=2,
            scope_type='employee', scope_values=[s.ot_target]), 201)
        s.ot_compliance = compliance['id']
        s.ot_cap_payload = dict(source_id=s.ot_compliance, period_id=s.ot_period,
            employee_ids=[s.ot_target], start_date=str(s.ot_day), end_date=str(s.ot_day))
        # 必须由原API确认完整周期且资料可核对；失败只报告准备限制，不补造签名。
        s.ot_cap_review = await post(s.admin, CAPS + '/preview', s.ot_cap_payload)
        assert s.ot_cap_review['start_date'] == s.ot_cap_review['end_date'] == str(s.ot_day)
        assert len(s.ot_cap_review['items']) == 1
        item = s.ot_cap_review['items'][0]
        assert item['employee_id'] == s.ot_target and item['total_minutes'] == 0 and not item['issues']
    if operation == 'cap_enable':
        s.ot_cap = await post(s.admin, CAPS, dict(s.ot_cap_payload,
            expected_review_digest=s.ot_cap_review['review_digest']), 201)
        assert s.ot_cap['state'] == 'preview_only' and s.ot_cap['event_id'] == 0
        s.ot_cap_enable_review = await post(s.admin, f"{CAPS}/{s.ot_cap['id']}/preview", {})
        assert all(item['total_minutes'] == 0 and not item['issues'] for item in s.ot_cap_enable_review['items'])


async def state(s):
    async with s.factory() as db:
        result = {}
        for model in MODELS:
            keys = list(model.__table__.primary_key.columns)
            rows = (await db.scalars(select(model).order_by(*keys))).all()
            result[model.__tablename__] = {tuple(getattr(row, key.name) for key in keys): {
                column.name: deepcopy(getattr(row, column.name)) for column in model.__table__.columns}
                for row in rows}
        return result


async def request_case(s, operation):
    if operation == 'classic_create':
        return 'POST', RULES, rule_body(s, '_new'), 'maintenance_insert', OvertimeRule, None
    if operation == 'classic_update':
        return 'PUT', f'{RULES}/{s.ot_rules[0]}', rule_body(s, '_classic', '本次合成规则核对备注'), 'target_update', OvertimeRule, s.ot_rules[0]
    if operation == 'classic_disable':
        return 'DELETE', f'{RULES}/{s.ot_rules[0]}', None, 'target_update', OvertimeRule, s.ot_rules[0]
    if operation == 'classic_enable':
        return 'POST', f'{RULES}/{s.ot_rules[0]}/enable', {}, 'target_update', OvertimeRule, s.ot_rules[0]
    if operation == 'version_create':
        source = await s.ot_worker.get(f'{VERSIONS}/sources/{s.ot_rules[0]}')
        assert source.status_code == 200
        later = s.ot_day + timedelta(days=1)
        return 'POST', VERSIONS, dict(source_id=s.ot_rules[0], expected_digest=source.json()['digest'],
            effective_from=str(later), effective_to=str(later)), 'source_rule', OvertimeRule, s.ot_rules[0]
    if operation == 'version_enable':
        row = s.ot_execution
        return 'POST', f"{VERSIONS}/{row['id']}/execution/enabled", dict(
            expected_digest=row['digest'], expected_event_id=0), 'source_version', AttendanceRuleVersion, row['id']
    if operation == 'cap_create':
        return 'POST', CAPS, dict(s.ot_cap_payload, expected_review_digest=s.ot_cap_review['review_digest']), 'sources_gate', None, None
    assert operation == 'cap_enable'
    return 'POST', f"{CAPS}/{s.ot_cap['id']}/action", dict(action='enabled', expected_event_id=0,
        expected_review_digest=s.ot_cap_enable_review['review_digest'], reason='核对后启用合成上限'), 'event_fk', OvertimeCapVersion, s.ot_cap['id']


def new_row(before, after, model, values):
    table = model.__tablename__
    keys = set(after[table]) - set(before[table])
    assert len(keys) == 1
    key = next(iter(keys))
    row = after[table][key]
    expected = {column.name: None for column in model.__table__.columns}
    expected.update(values)
    for name in ('id', 'created_at', 'updated_at'):
        assert isinstance(row[name], int if name == 'id' else datetime)
        expected[name] = row[name]
    assert row == expected
    return key, row


async def normal(s, operation, payload, response, before, after):
    expected = deepcopy(before)
    if operation.startswith('classic_'):
        if operation == 'classic_create':
            row_id = response.json()['id']
            row = after['overtime_rule'][(row_id,)]
            template = deepcopy(before['overtime_rule'][(s.ot_rules[0],)])
            template.update(id=row_id, code=payload['code'], name=payload['name'],
                            created_at=row['created_at'], updated_at=row['updated_at'])
            assert row == template
            expected['overtime_rule'][(row_id,)] = row
        else:
            current = after['overtime_rule'][(s.ot_rules[0],)]
            fields = dict(remark=payload['remark']) if operation == 'classic_update' else dict(
                status='disabled' if operation == 'classic_disable' else 'active')
            expected['overtime_rule'][(s.ot_rules[0],)].update(**fields, updated_at=current['updated_at'])
            assert current['updated_at'] >= before['overtime_rule'][(s.ot_rules[0],)]['updated_at']
            if operation == 'classic_enable':
                assert response.json()['idempotent'] is False
    elif operation == 'version_create':
        async with s.factory() as db:
            original = rule_snapshot(await db.get(OvertimeRule, s.ot_rules[0]))
        later = s.ot_day + timedelta(days=1)
        key, row = new_row(before, after, AttendanceRuleVersion, dict(source_id=s.ot_rules[0], version=1,
            effective_from=later, effective_to=later, snapshot=original, digest=payload['expected_digest'], created_by=s.uid))
        assert digest(original) == payload['expected_digest']
        expected['attendance_rule_version'][key] = row
    elif operation == 'version_enable':
        assert response.json()['idempotent'] is False and response.json()['consumer_state'] == 'enabled'
        key, row = new_row(before, after, OvertimeExecutionEvent, dict(
            version_id=s.ot_execution['id'], action='enabled', actor_id=s.uid))
        expected['overtime_execution_event'][key] = row
    elif operation == 'cap_create':
        async with s.factory() as db:
            source = await db.get(ScheduleCompliance, s.ot_compliance)
            period = await db.get(AttendancePeriod, s.ot_period)
            source_name, period_name = source.name, period.name
            threshold, period_value = str(source.ot_block_hours), period_snapshot(period)
        row = after['overtime_cap_version'][(response.json()['id'],)]
        value = dict(policy='actual-application-union-v1', source_id=s.ot_compliance, name=source_name,
            ot_block_hours=threshold, period=period_value, period_name=period_name,
            employee_ids=[s.ot_target], start_date=str(s.ot_day), end_date=str(s.ot_day),
            reviewed_at=row['snapshot']['reviewed_at'], review_digest=payload['expected_review_digest'],
            review=[{key: item[key] for key in ('employee_id','status','known_minutes','total_minutes','threshold_minutes','issues')}
                    for item in s.ot_cap_review['items']])
        assert datetime.fromisoformat(value['reviewed_at']).tzinfo is not None
        key, row = new_row(before, after, OvertimeCapVersion, dict(source_id=s.ot_compliance, version=1,
            start_date=s.ot_day, end_date=s.ot_day, employee_ids=[s.ot_target], snapshot=value,
            digest=digest(value), created_by=s.uid))
        assert response.json()['state'] == 'preview_only' and response.json()['event_id'] == 0
        expected['overtime_cap_version'][key] = row
    else:
        assert operation == 'cap_enable' and response.json()['state'] == 'enabled'
        key, row = new_row(before, after, OvertimeCapEvent, dict(version_id=s.ot_cap['id'], action='enabled',
            actor_id=s.uid, reason=payload['reason']))
        expected['overtime_cap_event'][key] = row
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation,change', CASES)
async def test_overtime_rules_preserve_real_authority_after_wait(overtime_writer, operation, change):
    s = overtime_writer
    await prepare(s, operation)
    method, path, payload, waiting, model, key = await request_case(s, operation)
    before = await state(s)
    assert len(before['payroll_task']) >= 2 and len(before['payroll_detail']) >= 2
    holder = s.factory()
    await holder.begin()
    if waiting == 'maintenance_insert':
        await holder.execute(text('LOCK TABLE overtime_rule IN SHARE MODE'))
    elif waiting == 'sources_gate':
        await lock_sources(holder)
    else:
        await holder.execute(select(model.id).where(model.id == key).with_for_update())
    pid = await holder.scalar(text('SELECT pg_backend_pid()'))
    pending = asyncio.create_task(s.ot_worker.request(method, path, json=payload))
    try:
        await wait_for_holder(s, pid, pending)
        if waiting == 'maintenance_insert':
            async with s.factory() as db:
                assert await db.scalar(text("""SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=:pid
                    AND relation='overtime_rule'::regclass AND mode='ShareLock' AND granted)
                    AND EXISTS(SELECT 1 FROM pg_locks WHERE relation='overtime_rule'::regclass
                    AND mode='RowExclusiveLock' AND NOT granted AND :pid=ANY(pg_blocking_pids(pid)))"""), {'pid': pid})
        if change == 'permission':
            result = await patch_role(s.admin, s.rid, dict(permission_codes=['attendance:read']))
            assert result.status_code == 200
        elif change == 'scope':
            result = await patch_role(s.admin, s.rid, dict(data_scope_type='self'))
            assert result.status_code == 200
    finally:
        await holder.rollback()
        await holder.close()
        response = await asyncio.wait_for(pending, 30)
    after = await state(s)
    print(json.dumps(dict(proof='OVERTIME_RULE_WAIT_ACCESS', operation=operation, waiting=waiting,
        change=change, status=response.status_code, original_records_unchanged=after == before,
        real_payroll_tasks=len(before['payroll_task']))))
    if change == 'none':
        assert response.status_code == (201 if operation in ('classic_create','version_create','cap_create') else 200), response.text
        await normal(s, operation, payload, response, before, after)
    else:
        assert response.status_code in (401, 404), response.text
        assert after == before
