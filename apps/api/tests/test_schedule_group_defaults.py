"""The group preview and manual confirmation use real sessions and a separate readback."""
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete

from app.models.attendance import AttendanceGroup, ScheduleCompliance
from tests.rbac_client import patch_role
from tests.test_insurance_piecework_visibility import role_login
from tests.test_schedule_change_approval import (BASE, LOCKS, accounts, change, contract_directory_reads,
                                                 enable, ok, payload, pending)

GROUPS = '/api/v1/attendance/settings/groups'
PREVIEW = BASE + '/group-defaults/preview'
CONFIRM = BASE + '/group-defaults/confirm'


@pytest_asyncio.fixture
async def group_defaults(change):
    s = change
    s.group_ids = []
    s.following = (date.fromisoformat(s.day) + timedelta(days=1)).isoformat()
    try:
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(AttendanceGroup).where(AttendanceGroup.id.in_(s.group_ids)))
            await db.commit()


async def group(s, basis, ids, shift, *, name='分组样例', allowed=None):
    fields = dict(name=name, scope_type=basis, scope_values=ids, default_shift_id=shift, shift_ids=allowed)
    result = ok(await s.a.post(GROUPS, json=fields), 201)
    s.group_ids.append(result['id'])
    return result['id'], fields


def selection(s, people=None):
    return dict(employee_ids=people or [s.eid], start_date=s.day, end_date=s.following)


async def schedule(s):
    result = ok(await s.a.get(BASE, params={'start_date':s.day, 'end_date':s.following}))
    return {(row['employee_id'],row['work_date']):row['shift_id'] for row in result['items']
            if row['employee_id'] in s.cd_people}


@pytest.mark.asyncio
async def test_group_priority_and_explicit_save_only_fill_empty_dates(group_defaults):
    s = group_defaults
    other = s.cd_people[1]
    await group(s, 'department', [s.cd_departments[0]], s.old, name='部门班次')
    await group(s, 'position', [s.cd_positions[0]], s.old, name='职位班次')
    await group(s, 'employee', [s.eid], s.new, name='员工夜班')
    await group(s, 'employee', [other], s.old, name='员工白班')
    original = await schedule(s)
    body = selection(s,[s.eid,other])
    report = ok(await s.writer.post(PREVIEW, json=body))
    assert report['count'] == 3 and report['can_confirm']
    first, second = report['rows']
    assert first['group_name'] == '员工夜班' and first['shift_name'] == '演示夜班'
    assert first['dates'] == [s.following] and first['statuses'][0]['scheduled']
    assert second['dates'] == [s.day,s.following] and second['shift_name'] == '演示白班'
    assert await schedule(s) == original
    confirm = dict(body, expected_digest=report['digest'])
    assert ok(await s.writer.post(CONFIRM, json=confirm))['count'] == 3
    assert await schedule(s) == {**original, (s.eid,s.following):s.new, (other,s.day):s.old, (other,s.following):s.old}
    assert (await s.writer.post(CONFIRM, json=confirm)).status_code == 409


@pytest.mark.asyncio
async def test_lock_and_pending_approval_shown_and_preserved(group_defaults):
    s = group_defaults
    await group(s, 'employee', [s.eid], s.old)
    await enable(s)
    request = ok(await s.writer.post(BASE + '/change-requests', json=payload(s)), 201)
    node = await pending(s,request['instance_id'])
    async with s.factory() as db:
        name = (await db.get(ScheduleCompliance,s.source)).name
    ok(await s.a.post(LOCKS, json={'name':name,'start_date':s.day,'end_date':s.day,
                                 'employee_ids':[s.eid],'reason':'隔离核对'}),201)
    report = ok(await s.writer.post(PREVIEW, json=selection(s)))
    assert report['can_confirm'] and report['count'] == 1
    [result] = report['rows']
    [status] = result['statuses']
    assert status['date'] == s.day and status['locked'] and status['pending_approval'] and status['approval_required']
    assert result['dates'] == [s.following]
    assert ok(await s.writer.post(CONFIRM,json=dict(selection(s),expected_digest=report['digest'])))['count'] == 1
    assert await pending(s,request['instance_id']) == node
    assert await schedule(s) == {(s.eid,s.day):s.old,(s.eid,s.following):s.old}


@pytest.mark.asyncio
async def test_changed_preview_conflict_and_empty_group_never_save(group_defaults):
    s = group_defaults
    await group(s,'employee',[],s.old)
    body = selection(s)
    first = ok(await s.writer.post(PREVIEW,json=body))
    assert not first['can_confirm'] and '适用范围' in first['rows'][0]['issue']
    gid, fields = await group(s,'employee',[s.eid],s.old)
    original = await schedule(s)
    report = ok(await s.writer.post(PREVIEW,json=body))
    assert report['can_confirm']
    ok(await s.a.put(f'{GROUPS}/{gid}',json=dict(fields,default_shift_id=s.new,shift_ids=[s.old])))
    result = await s.writer.post(CONFIRM,json=dict(body,expected_digest=report['digest']))
    assert result.status_code == 409 and result.json()['code'] == 'SCHEDULE_GROUP_CHANGED'
    report = ok(await s.writer.post(PREVIEW,json=body))
    assert not report['can_confirm'] and '不在该分组的可用班次' in report['rows'][0]['issue']
    await group(s,'employee',[s.eid],s.old)
    conflict = ok(await s.writer.post(PREVIEW,json=body))
    assert not conflict['can_confirm'] and '同一优先级' in conflict['rows'][0]['issue']
    assert await schedule(s) == original


@pytest.mark.asyncio
async def test_real_permissions_and_hidden_group_are_respected(group_defaults):
    s = group_defaults
    await group(s,'department',[s.cd_departments[0]],s.old,name='可见部门组')
    await group(s,'employee',s.cd_people,s.new,name='范围外分组')
    body = selection(s)
    original = await schedule(s)
    reader = await role_login(s,['attendance:read'],{})
    assert (await reader.post(PREVIEW,json=body)).status_code == 403
    assert (await reader.post(CONFIRM,json=dict(body,expected_digest='0'*64))).status_code == 403
    assert (await patch_role(s.a,s.rid,{'data_scope_type':'dept'})).status_code == 200
    writer = await role_login(s,['attendance:read','attendance:write'],{})
    assert (await writer.post(PREVIEW,json=selection(s,s.cd_people))).status_code == 404
    report = ok(await writer.post(PREVIEW,json=body))
    [item] = report['rows']
    assert not report['can_confirm'] and item['group_name'] is None and item['shift_name'] is None
    assert '暂无法查看' in item['issue']
    assert await schedule(s) == original
