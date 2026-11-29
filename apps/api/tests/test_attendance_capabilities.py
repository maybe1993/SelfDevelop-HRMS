"""能力说明的访问边界及周期提示；只在隔离数据库运行。"""
import pytest
from tests.test_hs01_scope import sample
from app.models.attendance import AttendancePeriod
from app.services.attendance_capabilities import notice


@pytest.mark.asyncio
@pytest.mark.parametrize('permission', ['attendance:read', 'portal:access'])
async def test_read_only_metadata_does_not_grant_settings_write(sample, permission):
    s=sample;s.set_scope('self',permissions=frozenset({permission}))
    r=await s.client.get('/api/v1/attendance/settings/capabilities')
    assert r.status_code==200,r.text
    data=r.json();assert data['version']==1 and len(data['items'])==16
    assert {x['status'] for x in data['items']}=={'partial','storage_only'}
    assert all(set(x)=={'key','name','status','label','detail'} for x in data['items'])
    assert len({x['key'] for x in data['items']})==16
    r=await s.client.post('/api/v1/attendance/settings/calendars',json={'name':s.prefix+'不允许创建'})
    assert r.status_code==403


@pytest.mark.asyncio
async def test_unrelated_permission_cannot_read_capabilities(sample):
    s=sample;s.set_scope('company',permissions=frozenset({'training:read'}))
    assert (await s.client.get('/api/v1/attendance/settings/capabilities')).status_code==403


@pytest.mark.asyncio
async def test_period_marker_message_uses_same_capability_and_preserves_state(sample):
    s=sample;s.set_scope('company',permissions=frozenset({'attendance:read','attendance:write'}))
    row=AttendancePeriod(name=s.prefix+'周期',start_day=1,end_day=31);s.db.add(row);await s.db.flush()
    for action,expected in [('lock',True),('unlock',False)]:
        r=await s.client.post(f'/api/v1/attendance/settings/periods/{row.id}/{action}',json={})
        assert r.status_code==200 and notice('period') in r.json()['message'],r.text
        await s.db.refresh(row);assert row.locked is expected


def test_final_missing_card_description_uses_existing_lock_and_preserves_final_wages():
    assert '最终考勤结账功能暂未提供' not in notice('outing')
    assert '期间锁定' in notice('outing') and '普通锁定只保留现有结果' in notice('outing')
    assert '已锁定工资走调整单' in notice('period')
