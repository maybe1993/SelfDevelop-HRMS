"""只用服务器合成档案，核对员工申请、HR 代录和批准使用同一份假别设置。"""
import pytest
from sqlalchemy import select

from app.models.attendance import LeaveRecord, LeaveType
from app.models.hr import PersonnelProfile
from tests.test_approval_completion import act, completion, requests_sample, sample
from tests.test_hs02_sessions import accounts
from tests.test_leave_usage import quota


async def setup_rule(s, limit, gender):
    employee_id = s.people[0].id
    kind = await s.db.scalar(select(LeaveType).where(LeaveType.key == 'personal'))
    kind.gender_limit = limit
    profile = await s.db.scalar(select(PersonnelProfile).where(PersonnelProfile.employee_id == employee_id))
    if profile is None:
        profile = PersonnelProfile(employee_id=employee_id)
        s.db.add(profile)
    profile.gender = gender
    await s.db.commit()
    return profile


@pytest.mark.asyncio
@pytest.mark.parametrize(('limit', 'gender'), [('male','男'), ('female',' F ')])
async def test_eligible_employee_can_see_apply_and_receive_approval(completion, limit, gender):
    s = completion
    q = await quota(s)
    await setup_rule(s, limit, gender)
    listed = await s.client.get('/api/v1/my/leave-types?on_date=2026-11-02')
    assert listed.status_code == 200
    item = next(item for item in listed.json()['items'] if item['key'] == 'personal')
    assert 'gender' not in item and 'gender_limit' not in item
    created, _ = await s.create()
    assert created.status_code == 201, created.text
    approved = await act(s, created.json()['instance_id'])
    assert approved.status_code == 200, approved.text
    await s.db.refresh(q)
    assert q.used_days == 1 and q.reserved_days == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('gender', ['male', None, '未核实'])
async def test_ineligible_or_unknown_profile_cannot_use_personal_or_hr_entry(completion, gender):
    s = completion
    eid = s.people[0].id
    await setup_rule(s, 'female', gender)
    listed = await s.client.get('/api/v1/my/leave-types?on_date=2026-11-02')
    keys = {item['key'] for item in listed.json()['items']}
    assert 'personal' not in keys and 'sick' in keys
    created, _ = await s.create()
    assert created.status_code == 409, created.text
    manual = await s.client.post('/api/v1/attendance/leaves', json=dict(employee_id=eid,
        leave_type='personal', start_date='2026-11-02', end_date='2026-11-02', leave_days=1))
    assert manual.status_code == 409, manual.text
    assert not await s.db.scalar(select(LeaveRecord.id).where(LeaveRecord.employee_id == eid))


@pytest.mark.asyncio
async def test_profile_change_before_approval_preserves_reservation_until_rejection(completion):
    s = completion
    q = await quota(s)
    eid = s.people[0].id
    profile = await setup_rule(s, 'female', 'female')
    created, _ = await s.create()
    assert created.status_code == 201, created.text
    iid = created.json()['instance_id']
    profile.gender = None
    await s.db.commit()
    refused = await act(s, iid)
    assert refused.status_code == 409, refused.text
    assert '员工档案' in refused.text
    await s.db.refresh(q)
    assert q.reserved_days == 1 and q.used_days == 0
    assert not await s.db.scalar(select(LeaveRecord.id).where(LeaveRecord.employee_id == eid))
    rejected = await act(s, iid, 'reject')
    assert rejected.status_code == 200, rejected.text
    await s.db.refresh(q)
    assert q.reserved_days == 0 and q.used_days == 0


@pytest.mark.asyncio
async def test_hr_can_record_configured_half_hour_and_read_it_back(completion):
    s = completion
    eid = s.people[0].id
    kind = LeaveType(key='family_qa', name='合成家庭事务假', balance_unit='hour',
                     balance_step='.5', min_unit='hour')
    s.db.add(kind)
    await s.db.commit()
    path = '/api/v1/attendance/leaves'
    options = await s.client.get(path+'/options', params={'employee_id':eid})
    assert options.status_code == 200
    assert {'key':kind.key, 'name':kind.name} in options.json()['items']
    body = dict(employee_id=eid, leave_type=kind.key, start_date='2026-11-02',
                end_date='2026-11-02', start_minute=780, end_minute=810,
                calculate_from_times=True)
    saved = await s.client.post(path, json=body)
    assert saved.status_code == 201, saved.text
    rid = saved.json()['id']
    read = await s.client.get(path, params={'employee_id':eid})
    row = next(r for r in read.json()['items'] if r['id'] == rid)
    assert row['leave_type_label'] == '合成家庭事务假'
    assert (row['start_minute'], row['end_minute'], row['leave_days']) == (780,810,.0625)
    response = await s.client.patch(f'{path}/{rid}', json={'status':'cancelled'})
    assert response.status_code == 200
    response = await s.client.patch(f'{path}/{rid}', json={'status':'approved'})
    assert response.status_code == 200, response.text
    from app.models.attendance import LeaveUsage
    usage = await s.db.scalar(select(LeaveUsage).where(LeaveUsage.leave_record_id == rid))
    assert usage.state == 'used' and usage.calculation['minutes'] == 30


@pytest.mark.asyncio
async def test_options_follow_role_and_employee_scope(sample):
    s = sample
    path = '/api/v1/attendance/leaves/options'
    own, other = s.people[0].id, s.people[3].id
    s.set_scope('company', permissions=frozenset({'leave:read'}))
    assert (await s.client.get(path, params={'employee_id':own})).status_code == 403
    s.set_scope('self', permissions=frozenset({'leave:write'}))
    assert (await s.client.get(path, params={'employee_id':own})).status_code == 200
    assert (await s.client.get(path, params={'employee_id':other})).status_code == 404
