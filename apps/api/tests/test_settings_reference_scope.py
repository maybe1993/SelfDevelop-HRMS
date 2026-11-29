"""基本考勤设置的部门和职位范围，真实隔离数据库请求。"""
import json
import pytest
from sqlalchemy import select, func
from app.models.system import Position
from app.models.attendance import OutingRule
from tests.test_hs01_scope import sample

async def references(s, kind):
    if kind == 'department':
        return s.departments[0].id, s.departments[1].id
    rows = [Position(code=s.prefix+'-P'+str(i), name='Scope position '+str(i),
                     department_id=d.id, status='active') for i,d in enumerate(s.departments)]
    s.db.add_all(rows); await s.db.flush()
    return rows[0].id, rows[1].id

@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['department', 'position'])
async def test_department_manager_cannot_read_foreign_reference(sample, kind):
    s=sample; own, foreign=await references(s,kind)
    rows=[OutingRule(name=s.prefix+'-'+str(i),kind='outing',scope_type=kind,
                     scope_values=json.dumps([v])) for i,v in enumerate([own,foreign])]
    s.db.add_all(rows); await s.db.flush()
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    response=await s.client.get('/api/v1/attendance/settings/outing-rules')
    assert response.status_code==200
    ids={r['id'] for r in response.json()}
    assert rows[0].id in ids
    assert rows[1].id not in ids

@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['department', 'position'])
async def test_department_manager_cannot_create_foreign_reference(sample, kind):
    s=sample; own, foreign=await references(s,kind)
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    before=await s.db.scalar(select(func.count(OutingRule.id)))
    response=await s.client.post('/api/v1/attendance/settings/outing-rules',json=dict(
        name=s.prefix+'-outside',kind='outing',scope_type=kind,scope_values=[foreign]))
    assert response.status_code==404,response.text
    assert await s.db.scalar(select(func.count(OutingRule.id)))==before

@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['department', 'position'])
async def test_department_manager_cannot_move_reference_outside(sample, kind):
    s=sample; own,foreign=await references(s,kind)
    row=OutingRule(name=s.prefix+'-own',kind='outing',scope_type=kind,scope_values=json.dumps([own]))
    s.db.add(row);await s.db.flush()
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    response=await s.client.put('/api/v1/attendance/settings/outing-rules/'+str(row.id),json=dict(
        name=row.name,kind='outing',scope_type=kind,scope_values=[foreign]))
    assert response.status_code==404,response.text
    await s.db.refresh(row);assert json.loads(row.scope_values)==[own]

ROUTES = ['groups', 'makeup-rules', 'periods', 'compliances', 'comprehensive-hours', 'outing-rules']

def payload(s, route, kind, values):
    body=dict(name=s.prefix+'-'+route,scope_type=kind,scope_values=values)
    if route=='outing-rules':body['kind']='outing'
    if route=='periods':body.update(start_day=1,end_day=31)
    return body

@pytest.mark.asyncio
@pytest.mark.parametrize('route', ROUTES)
async def test_scoped_settings_positive_and_foreign_position(sample, route):
    s=sample;own,foreign=await references(s,'position')
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    path='/api/v1/attendance/settings/'+route
    rejected=await s.client.post(path,json=payload(s,route,'position',[foreign]))
    assert rejected.status_code==404,(route,rejected.text)
    accepted=await s.client.post(path,json=payload(s,route,'position',[own]))
    assert accepted.status_code==201,(route,accepted.text)
    listing=await s.client.get(path);assert listing.status_code==200
    assert accepted.json()['id'] in {r['id'] for r in listing.json()}

@pytest.mark.asyncio
@pytest.mark.parametrize('kind,values', [('all',[]),('department',[]),('position',[]),('employee',[])])
async def test_empty_or_company_scope_requires_company_role(sample, kind, values):
    s=sample;path='/api/v1/attendance/settings/outing-rules'
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    rejected=await s.client.post(path,json=payload(s,'outing-rules',kind,values))
    assert rejected.status_code==404
    s.set_scope('company',permissions=frozenset({'attendance:read','attendance:write'}))
    accepted=await s.client.post(path,json=payload(s,'outing-rules',kind,values))
    assert accepted.status_code==201,accepted.text
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    listing=await s.client.get(path)
    assert accepted.json()['id'] not in {r['id'] for r in listing.json()}

@pytest.mark.asyncio
async def test_secondary_group_positions_cannot_expand_scope(sample):
    s=sample;own,foreign=await references(s,'position')
    s.set_scope('dept',permissions=frozenset({'attendance:read','attendance:write'}))
    body=payload(s,'groups','employee',[s.people[0].id]);body['position_ids']=[own,foreign]
    rejected=await s.client.post('/api/v1/attendance/settings/groups',json=body)
    assert rejected.status_code==404,rejected.text
    body['position_ids']=[own]
    accepted=await s.client.post('/api/v1/attendance/settings/groups',json=body)
    assert accepted.status_code==201,accepted.text

@pytest.mark.asyncio
@pytest.mark.parametrize('scope', ['dept','company'])
async def test_unknown_position_is_rejected_even_with_company_scope(sample, scope):
    s=sample;s.set_scope(scope,permissions=frozenset({'attendance:read','attendance:write'}))
    response=await s.client.post('/api/v1/attendance/settings/outing-rules',json=
        payload(s,'outing-rules','position',[2147483647]))
    assert response.status_code==404,response.text
