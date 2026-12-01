"""公出及豁免十个具名版本入口：真实来源、真实登录与业务锁等待。"""
from copy import deepcopy

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.approval import (
    ApprovalBusinessEffect, FlowActionLog, FlowInstance, FlowNodeInstance,
    OvertimeApprovalEffect, PublicOutingApprovalEffect,
)
from app.models.attendance import AttendanceExempt, AttendanceSpecial, LeaveRecord, LeaveType, OutingRule
from app.models.day_policy import AttendanceDayPlan, AttendanceDayVersion, AttendanceDayEvent
from app.models.exempt_version import AttendanceExemptVersion
from app.models.exempt_execution import ExemptExecutionVersion, ExemptExecutionEvent
from app.models.outing_execution import OutingExecutionVersion, OutingExecutionEvent
from app.models.trip_execution import TripExecutionVersion, TripExecutionEvent
from app.models.public_attendance import PublicAttendanceVersion, PublicAttendanceEvent
from app.models.public_outing_version import PublicOutingRuleVersion
from app.services.day_policy_rules import DEFAULTS
from tests.named_version_waiting_helpers import (
    accounts, payroll_transactions, day_period_writer, named_version_writer,  # noqa: F401
    FOUNDATION_MODELS, VERSION_DAY, add_expected_version_row, post_ok, run_named_version_wait,
)


PUBLIC_REVIEW = '/api/v1/attendance/public-outing-rule-versions'
EXEMPT_REVIEW = '/api/v1/attendance/exempt-review-versions'
DAY_ROOT = '/api/v1/attendance/settings/day-policies'
EXECUTIONS = {
    'outing': ('/api/v1/attendance/outing-execution', OutingExecutionVersion, OutingExecutionEvent),
    'trip': ('/api/v1/attendance/trip-execution', TripExecutionVersion, TripExecutionEvent),
    'exempt': ('/api/v1/attendance/exempt-execution', ExemptExecutionVersion, ExemptExecutionEvent),
    'public': ('/api/v1/attendance/public-attendance', PublicAttendanceVersion, PublicAttendanceEvent),
}
OPERATIONS = ('public_review_create', 'exempt_review_create', 'outing_create', 'outing_action',
    'trip_create', 'trip_action', 'exempt_create', 'exempt_action', 'public_create', 'public_action')
EXTRA_MODELS = (
    OutingRule, AttendanceExempt, LeaveType, PublicOutingRuleVersion, AttendanceExemptVersion,
    OutingExecutionVersion, OutingExecutionEvent, TripExecutionVersion, TripExecutionEvent,
    ExemptExecutionVersion, ExemptExecutionEvent, PublicAttendanceVersion, PublicAttendanceEvent,
    FlowInstance, FlowNodeInstance, FlowActionLog, ApprovalBusinessEffect,
    OvertimeApprovalEffect, PublicOutingApprovalEffect, AttendanceSpecial, LeaveRecord,
)


@pytest_asyncio.fixture
async def public_named_writer(named_version_writer):
    s = named_version_writer
    s.nv_models = FOUNDATION_MODELS + EXTRA_MODELS
    try:
        yield s
    finally:
        async with s.factory() as db:
            for _, version, event in EXECUTIONS.values():
                ids = select(version.id).where(version.name.startswith(s.nv_prefix))
                await db.execute(delete(event).where(event.version_id.in_(ids)))
                await db.execute(delete(version).where(version.id.in_(ids)))
            sources = select(OutingRule.id).where(OutingRule.name.startswith(s.nv_prefix))
            await db.execute(delete(PublicOutingRuleVersion).where(PublicOutingRuleVersion.source_id.in_(sources)))
            exempts = select(AttendanceExempt.id).where(AttendanceExempt.reason == s.nv_prefix + '-EXEMPT')
            await db.execute(delete(AttendanceExemptVersion).where(AttendanceExemptVersion.source_id.in_(exempts)))
            versions = select(AttendanceDayVersion.id).where(
                AttendanceDayVersion.snapshot['name'].as_string().startswith(s.nv_prefix))
            plans = list((await db.scalars(select(AttendanceDayVersion.plan_id).where(
                AttendanceDayVersion.id.in_(versions)))).all())
            await db.execute(delete(AttendanceDayEvent).where(AttendanceDayEvent.version_id.in_(versions)))
            await db.execute(delete(AttendanceDayVersion).where(AttendanceDayVersion.id.in_(versions)))
            if plans:
                await db.execute(delete(AttendanceDayPlan).where(AttendanceDayPlan.id.in_(plans)))
            await db.execute(delete(OutingRule).where(OutingRule.id.in_(sources)))
            await db.execute(delete(AttendanceExempt).where(AttendanceExempt.id.in_(exempts)))
            await db.commit()


async def read_ok(client, path):
    result = await client.get(path)
    assert result.status_code == 200, result.text
    return result.json()


async def public_review_body(s, kind):
    source = await post_ok(s.admin, '/api/v1/attendance/settings/outing-rules', dict(
        name=s.nv_prefix + '-' + kind, kind=kind, scope_type='employee',
        scope_values=[s.nv_employee], punch_required=False, count_rest_days=False), 201)
    current = await read_ok(s.admin, f"{PUBLIC_REVIEW}/sources/{source['id']}")
    return dict(source_id=source['id'], expected_digest=current['digest'], employee_ids=[s.nv_employee],
        effective_from=str(VERSION_DAY), effective_to=str(VERSION_DAY))


async def exempt_review_body(s):
    source = await post_ok(s.admin, '/api/v1/attendance/settings/exempts', dict(
        target_type='employee', target_id=s.nv_employee, reason=s.nv_prefix + '-EXEMPT'), 201)
    current = await read_ok(s.admin, f"{EXEMPT_REVIEW}/sources/{source['id']}")
    return dict(source_id=source['id'], expected_digest=current['digest'], employee_ids=[s.nv_employee],
        effective_from=str(VERSION_DAY), effective_to=str(VERSION_DAY), policy=dict(
            punch_exempt=True, leave_type_keys=[row['key'] for row in current['catalog']],
            expected_catalog_digest=current['catalog_digest']))


async def enabled_day(s, scene):
    row = await post_ok(s.admin, DAY_ROOT, dict(DEFAULTS, name=s.nv_prefix + '-OWN-' + scene,
        scenario=scene, method='schedule_day', scope_type='employee', scope_values=[s.nv_employee],
        effective_from=str(VERSION_DAY), effective_to=str(VERSION_DAY)), 201)
    return await post_ok(s.admin, f"{DAY_ROOT}/{row['id']}/enabled", dict(
        expected_digest=row['digest'], expected_event_id=0))


async def execution_binding(s, kind):
    root = EXEMPT_REVIEW if kind == 'exempt' else PUBLIC_REVIEW
    body = await exempt_review_body(s) if kind == 'exempt' else await public_review_body(s, kind)
    review = await post_ok(s.admin, root, body, 201)
    plan = await enabled_day(s, {'trip': 'business_trip'}.get(kind, kind))
    if kind == 'exempt':
        preview = await post_ok(s.admin, root + '/full-preview', dict(version_id=review['id'],
            expected_digest=review['digest'], day_version_id=plan['id'], expected_day_digest=plan['digest'],
            employee_ids=[s.nv_employee], start_date=str(VERSION_DAY), end_date=str(VERSION_DAY)))
        assert preview['complete'] is True and preview['total_candidate_minutes'] == 480
    else:
        preview = await post_ok(s.admin, root + ('/trip-preview' if kind == 'trip' else '/preview'), dict(
            rule_version_id=review['id'], expected_rule_digest=review['digest'], day_version_id=plan['id'],
            expected_day_digest=plan['digest'], employee_ids=[s.nv_employee],
            start_date=str(VERSION_DAY), end_date=str(VERSION_DAY)))
        assert len(preview['items']) == 1 and preview['items'][0]['status'] == 'ready'
    return dict(rule_id=review['id'], expected_rule_digest=review['digest'], day_id=plan['id'],
        expected_day_digest=plan['digest'], event_id=plan['event_id'])


async def public_named_command(s, operation):
    s.nv_action_version = None
    if operation == 'public_review_create':
        body = await public_review_body(s, 'outing')
        s.nv_command_body = body
        return (PUBLIC_REVIEW, body, 201), (OutingRule, body['source_id'])
    if operation == 'exempt_review_create':
        body = await exempt_review_body(s)
        s.nv_command_body = body
        return (EXEMPT_REVIEW, body, 201), None
    kind, action = operation.split('_')
    root, _, _ = EXECUTIONS[kind]
    common = dict(name=s.nv_prefix + '-EXEC-' + kind, replaces_id=None,
        employee_ids=[s.nv_employee], start_date=str(VERSION_DAY), end_date=str(VERSION_DAY))
    if kind == 'public':
        body = dict(common, outing=await execution_binding(s, 'outing'), trip=await execution_binding(s, 'trip'))
    else:
        binding = await execution_binding(s, kind)
        body = dict(common, rule_version_id=binding['rule_id'], expected_rule_digest=binding['expected_rule_digest'],
            day_version_id=binding['day_id'], expected_day_digest=binding['expected_day_digest'],
            day_event_id=binding['event_id'])
    s.nv_command_body = body
    if action == 'create':
        return (root, body, 201), None
    assert action == 'action'
    row = await post_ok(s.admin, root, body, 201)
    s.nv_action_version = row
    return (f"{root}/{row['id']}/actions", dict(checksum=row['digest'],
        expected_event_id=row['last_event_id'], action='enabled', reason='真实账号核对后启用合成方案'), 200), None


def public_named_normal_effect(s, operation, response, before, after):
    expected = deepcopy(before)
    result = response.json()
    body = s.nv_command_body
    if operation in ('public_review_create', 'exempt_review_create'):
        model = PublicOutingRuleVersion if operation == 'public_review_create' else AttendanceExemptVersion
        row = add_expected_version_row(before, after, expected, model, result['id'])
        assert row['source_id'] == body['source_id'] and row['version'] == 1
        assert row['created_by'] == s.uid and row['employee_ids'] == [s.nv_employee]
        assert row['effective_from'] == row['effective_to'] == VERSION_DAY
        assert row['snapshot']['id'] == body['source_id'] and row['digest'] == result['digest']
        assert result['state'] == 'review_only' and result['idempotent'] is False
        if operation == 'exempt_review_create':
            assert row['attendance_policy']['punch_exempt'] is True
            assert row['attendance_policy']['leave_type_keys'] == sorted(body['policy']['leave_type_keys'])
    else:
        kind, action = operation.split('_')
        _, model, event_model = EXECUTIONS[kind]
        if action == 'action':
            row = add_expected_version_row(before, after, expected, event_model, result['last_event_id'])
            assert row['version_id'] == s.nv_action_version['id'] and row['actor_id'] == s.uid
            assert row['action'] == result['state'] == 'enabled'
            assert row['reason'] == '真实账号核对后启用合成方案' and result['idempotent'] is False
        else:
            row = add_expected_version_row(before, after, expected, model, result['id'])
            assert row['name'] == body['name'] and row['created_by'] == s.uid
            assert row['employee_ids'] == [s.nv_employee] and row['replaces_id'] is None
            assert row['start_date'] == row['end_date'] == VERSION_DAY
            assert row['digest'] == result['digest'] and result['state'] == 'draft'
            assert result['idempotent'] is False
            if kind == 'public':
                for binding in ('outing', 'trip'):
                    for field in ('rule_id', 'day_id', 'event_id'):
                        assert row[binding + '_' + field] == body[binding][field]
            else:
                for field in ('rule_version_id', 'day_version_id', 'day_event_id'):
                    assert row[field] == body[field]
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize('change', ('none', 'permission'))
async def test_public_named_versions_recheck_real_actor_after_business_wait(public_named_writer, operation, change):
    s = public_named_writer
    command, source_row = await public_named_command(s, operation)
    await run_named_version_wait(s, operation, change, command, public_named_normal_effect,
        proof='PUBLIC_NAMED_VERSION_WAIT', source_row=source_row)
