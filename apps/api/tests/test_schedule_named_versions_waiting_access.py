"""排班限制和预警十个具名版本入口：真实登录及实际考勤事务闸等待。"""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.attendance import AttendancePeriod, ScheduleCompliance, WorkCalendar
from app.models.schedule_calendar import ScheduleCalendarVersion, ScheduleCalendarEvent
from app.models.schedule_edit import ScheduleEditVersion, ScheduleEditEvent
from app.models.schedule_overlap import ScheduleOverlapVersion, ScheduleOverlapEvent
from app.models.schedule_period import SchedulePeriodVersion, SchedulePeriodEvent
from app.models.schedule_week import ScheduleWeekVersion, ScheduleWeekEvent
from tests.named_version_waiting_helpers import (
    accounts, payroll_transactions, day_period_writer, named_version_writer,  # noqa: F401
    FOUNDATION_MODELS, VERSION_DAY, add_expected_version_row, post_ok, run_named_version_wait,
)


ROOT = '/api/v1/attendance/settings'
VERSIONS = {
    'calendar': (ROOT + '/calendar-restriction-versions', ScheduleCalendarVersion, ScheduleCalendarEvent),
    'edit': (ROOT + '/edit-window-versions', ScheduleEditVersion, ScheduleEditEvent),
    'overlap': (ROOT + '/overlap-versions', ScheduleOverlapVersion, ScheduleOverlapEvent),
    'week': (ROOT + '/weekly-warning-versions', ScheduleWeekVersion, ScheduleWeekEvent),
    'period': (ROOT + '/period-warning-versions', SchedulePeriodVersion, SchedulePeriodEvent),
}
OPERATIONS = ('calendar_create', 'calendar_action', 'edit_create', 'edit_action',
    'overlap_create', 'overlap_action', 'week_create', 'week_action', 'period_create', 'period_action')
EXTRA_MODELS = (
    WorkCalendar, AttendancePeriod, ScheduleCompliance,
    ScheduleCalendarVersion, ScheduleCalendarEvent, ScheduleEditVersion, ScheduleEditEvent,
    ScheduleOverlapVersion, ScheduleOverlapEvent, ScheduleWeekVersion, ScheduleWeekEvent,
    SchedulePeriodVersion, SchedulePeriodEvent,
)


@pytest_asyncio.fixture
async def schedule_named_writer(named_version_writer):
    s = named_version_writer
    s.nv_models = FOUNDATION_MODELS + EXTRA_MODELS
    try:
        # 正常入职先为试用期；这些具名限制要求在职员工，按正常转正接口准备。
        confirmed = await post_ok(s.admin, f'/api/v1/hr/employees/{s.nv_employee}/lifecycle', dict(
            action='confirm', effective_date='2026-11-02', reason='具名排班版本合成资料转正'))
        assert confirmed['employee_id'] == s.nv_employee and confirmed['status_after'] == 'active'
        # 原班次不修改；完整月份也只给新建合成员工排班。
        await post_ok(s.admin, '/api/v1/attendance/schedule/assign', dict(items=[dict(
            employee_id=s.nv_employee, work_date=str(date(2026, 11, 1) + timedelta(days=n)),
            shift_id=s.nv_shift) for n in range(30)]))
        yield s
    finally:
        async with s.factory() as db:
            sources = select(ScheduleCompliance.id).where(ScheduleCompliance.name.startswith(s.nv_prefix))
            for _, version, event in VERSIONS.values():
                ids = select(version.id).where(version.source_id.in_(sources))
                await db.execute(delete(event).where(event.version_id.in_(ids)))
                await db.execute(delete(version).where(version.id.in_(ids)))
            await db.execute(delete(ScheduleCompliance).where(ScheduleCompliance.id.in_(sources)))
            await db.execute(delete(AttendancePeriod).where(AttendancePeriod.name.startswith(s.nv_prefix)))
            await db.execute(delete(WorkCalendar).where(WorkCalendar.name.startswith(s.nv_prefix)))
            await db.commit()


async def read_ok(client, path):
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


async def schedule_version_command(s, operation):
    kind, action = operation.split('_')
    root, _, _ = VERSIONS[kind]
    settings = dict(name=s.nv_prefix + '-RULE-' + kind, scope_type='employee',
        scope_values=[s.nv_employee])
    settings.update({
        'calendar': dict(rest_day_no_rest_shift=True, holiday_no_rest_shift=True),
        'edit': dict(edit_window='this_month'),
        'overlap': dict(no_overlap_consecutive_days=True),
        'week': dict(weekly_warn_hours=48),
        'period': dict(period_warn_hours=240),
    }[kind])
    source = await post_ok(s.admin, ROOT + '/compliances', settings, 201)
    body = dict(source_id=source['id'], employee_ids=[s.nv_employee],
        start_date=str(VERSION_DAY), end_date=str(VERSION_DAY + timedelta(days=1)))
    if kind == 'calendar':
        calendar = await post_ok(s.admin, ROOT + '/calendars', dict(
            name=s.nv_prefix + '-CAL', rest_kind='weekly', rest_weekdays='5,6'), 201)
        body.update(calendar_id=calendar['id'], end_date=str(VERSION_DAY))
        preview = await post_ok(s.admin, root + '/preview', body)
        assert len(preview['days']) == 1 and preview['days'][0]['date'] == str(VERSION_DAY)
        assert preview['days'][0]['restricted'] is False
        body.update(expected_source_digest=preview['source_digest'], expected_basis_digest=preview['basis_digest'])
    else:
        body['expected_digest'] = (await read_ok(s.admin, f"{root}/sources/{source['id']}"))['digest']
        if kind == 'week':
            assert VERSION_DAY.weekday() == 0
            body['end_date'] = str(VERSION_DAY + timedelta(days=6))
        elif kind == 'period':
            period = await post_ok(s.admin, ROOT + '/periods', dict(name=s.nv_prefix + '-PERIOD',
                start_day=1, end_day=31, cross_month=False, scope_type='department',
                scope_values=[s.nv_department], is_default=False), 201)
            body.update(period_id=period['id'], expected_period_digest=(await read_ok(s.admin,
                f"{root}/periods/{period['id']}"))['digest'], start_date='2026-11-01', end_date='2026-11-30')
    s.nv_schedule_settings = settings
    s.nv_schedule_body = body
    if action == 'create':
        return root, body, 201
    assert action == 'action'
    row = await post_ok(s.admin, root, body, 201)
    s.nv_schedule_version = row
    return f"{root}/{row['id']}/action", dict(expected_event_id=row['event_id'],
        action='enabled', reason='真实账号核对后启用排班合成方案'), 200


def schedule_named_normal_effect(s, operation, response, before, after):
    expected = deepcopy(before)
    result = response.json()
    kind, action = operation.split('_')
    _, model, event_model = VERSIONS[kind]
    body = s.nv_schedule_body
    if action == 'action':
        event = add_expected_version_row(before, after, expected, event_model, result['event_id'])
        assert event['version_id'] == s.nv_schedule_version['id'] and event['actor_id'] == s.uid
        assert event['action'] == result['state'] == 'enabled'
        assert event['reason'] == '真实账号核对后启用排班合成方案'
    else:
        row = add_expected_version_row(before, after, expected, model, result['id'])
        assert row['source_id'] == body['source_id'] and row['version'] == 1
        assert row['employee_ids'] == [s.nv_employee] and row['created_by'] == s.uid
        assert str(row['start_date']) == body['start_date'] and str(row['end_date']) == body['end_date']
        assert result['state'] == 'preview_only' and result['event_id'] == 0
        assert row['snapshot']['name'] == s.nv_schedule_settings['name']
        assert row['snapshot']['method'] == ('whole_shift' if kind == 'overlap' else 'schedule_day')
        assert isinstance(row['digest'], str) and len(row['digest']) == 64
        if kind == 'calendar':
            assert row['calendar_id'] == body['calendar_id']
            assert row['snapshot']['blocked_shift_kind'] == 'work'
            assert row['snapshot']['rest_day_no_rest_shift'] is True
            assert row['snapshot']['holiday_no_rest_shift'] is True
        elif kind == 'edit':
            assert row['snapshot']['edit_window'] == 'this_month' and row['snapshot']['timezone'] == 'Asia/Shanghai'
        elif kind == 'overlap':
            assert row['snapshot']['no_overlap_consecutive_days'] is True
            assert row['snapshot']['touching_allowed'] is True
        elif kind == 'week':
            assert Decimal(row['snapshot']['weekly_warn_hours']) == Decimal('48')
            assert row['snapshot']['week_start'] == 'monday'
        else:
            assert kind == 'period' and Decimal(row['snapshot']['period_warn_hours']) == Decimal('240')
            assert row['snapshot']['period']['id'] == body['period_id']
            assert row['snapshot']['period']['scope_type'] == 'department'
            assert row['snapshot']['period']['scope_values'] == [s.nv_department]
    assert after == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', OPERATIONS)
@pytest.mark.parametrize('change', ('none', 'permission'))
async def test_schedule_named_versions_recheck_real_actor_after_input_wait(schedule_named_writer, operation, change):
    s = schedule_named_writer
    command = await schedule_version_command(s, operation)
    await run_named_version_wait(s, operation, change, command, schedule_named_normal_effect,
        proof='SCHEDULE_NAMED_VERSION_WAIT')
