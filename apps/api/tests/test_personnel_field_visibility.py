from tests.rbac_client import patch_role, patch_user
"""普通角色真实登录核对人员列表、详情、部分显示和保存原值。"""
from copy import deepcopy
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select, delete
from app.models.hr import PersonnelProfile, LifecycleEvent
from app.models.system import Employee, User
from app.services.field_visibility import legacy_policy
from tests.test_hs02_sessions import accounts
from tests.test_insurance_piecework_visibility import role_login

FULL = {code: {'personnel': 'visible'} for code in ['employee:view_contact','employee:view_identity',
        'employee:view_dates','employee:view_other_sensitive']}
FULL['employee:view_dates']['organization'] = 'visible'


@pytest_asyncio.fixture
async def personnel_state(accounts):
    s = accounts;s.a, response = await s.login(is_admin=True);assert response.status_code == 200
    ids = []
    try:
        for name in ['本人', '范围外']:
            response = await s.a.post('/api/v1/hr/employees',json={'employee_no':'FV'+uuid4().hex[:12],
                'name':'人员显示合成'+name,'hire_date':'2026-01-01'})
            assert response.status_code == 201
            ids.append(response.json()['id'])
        s.eid, s.other_eid = ids
        s.original = dict(gender='male',birth_date='1990-01-01',phone='13812348000',email='example@example.test',
            address='合成测试地址',emergency_contact='合成联系人',emergency_phone='13912348000',
            id_card='310101199001011234',previous_employer='合成过往单位',remark='合成人员备注')
        assert (await s.a.put(f'/api/v1/hr/employees/{s.eid}/profile',json=s.original)).status_code == 200
        assert (await patch_user(s.a, s.uid, {'employee_id':s.eid})).status_code == 200
        yield s
    finally:
        async with s.factory() as db:
            user = await db.get(User,s.uid);user.employee_id = None
            await db.flush()
            await db.execute(delete(PersonnelProfile).where(PersonnelProfile.employee_id.in_(ids)))
            await db.execute(delete(LifecycleEvent).where(LifecycleEvent.employee_id.in_(ids)))
            await db.execute(delete(Employee).where(Employee.id.in_(ids)));await db.commit()


async def profile_state(s):
    async with s.factory() as db:
        row = await db.scalar(select(PersonnelProfile).where(PersonnelProfile.employee_id == s.eid))
        return {col.name:deepcopy(getattr(row,col.name)) for col in PersonnelProfile.__table__.columns}


@pytest.mark.asyncio
async def test_new_role_hides_personnel_and_basic_dates_without_changing_records(personnel_state):
    s = personnel_state;before = await profile_state(s)
    reader = await role_login(s,['employee:read'],{})
    detail = (await reader.get(f'/api/v1/hr/employees/{s.eid}')).json()
    assert detail['hire_date'] == '***' and set(detail['tenure'].values()) == {'***'}
    assert detail['profile']['id_card_masked'] == detail['profile']['phone'] == detail['profile']['birth_date'] == '***'
    assert detail['profile']['remark'] == detail['profile']['previous_employer'] == '***'
    assert detail['lifecycle'][0]['effective_date'] == '***'
    roster = (await reader.get('/api/v1/hr/roster',params={'page_size':200})).json()
    own = next(row for row in roster['items'] if row['id'] == s.eid)
    assert own['phone'] == own['id_card_masked'] == own['hire_date'] == '***'
    basic = (await reader.get(f'/api/v1/employees/{s.eid}')).json()
    assert basic['hire_date'] == '***'
    basic_list = (await reader.get('/api/v1/employees',params={'page_size':200})).json()
    assert next(row for row in basic_list['items'] if row['id'] == s.eid)['hire_date'] == '***'
    assert await profile_state(s) == before


@pytest.mark.asyncio
async def test_partial_and_legacy_visibility_do_not_expand_identity_or_other_context(personnel_state):
    s = personnel_state
    partial = {'employee:view_contact':{'personnel':'masked'},'employee:view_identity':{'personnel':'masked'},
               'employee:view_dates':{'organization':'visible'}}
    reader = await role_login(s,['employee:read','employee:write'],partial)
    detail = (await reader.get(f'/api/v1/hr/employees/{s.eid}')).json()
    assert detail['profile']['phone'] == '138****8000'
    assert detail['profile']['email'] == 'e***@example.test' and detail['profile']['address'] == '***'
    assert detail['profile']['id_card_masked'] == '310101********1234'
    assert detail['hire_date'] == '***' and detail['profile']['remark'] == '***'
    assert (await reader.get(f'/api/v1/employees/{s.eid}')).json()['hire_date'].startswith('2026-01-01')
    legacy = await role_login(s,['employee:read','employee:write'],legacy_policy(['employee:read','employee:write']))
    assert (await reader.get(f'/api/v1/hr/employees/{s.eid}')).status_code == 401
    detail = (await legacy.get(f'/api/v1/hr/employees/{s.eid}')).json()
    assert detail['profile']['phone'] == s.original['phone'] and detail['profile']['remark'] == s.original['remark']
    assert detail['profile']['id_card_masked'] == '310101********1234'
    full = await role_login(s,['employee:read','employee:write'],FULL)
    assert (await full.get(f'/api/v1/hr/employees/{s.eid}')).json()['profile']['id_card_masked'] == s.original['id_card']
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'self'})).status_code == 200
    full, response = await s.login();assert response.status_code == 200
    assert (await full.get(f'/api/v1/hr/employees/{s.other_eid}')).status_code == 404
    assert (await full.get(f'/api/v1/employees/{s.other_eid}')).status_code == 404


@pytest.mark.asyncio
async def test_unreadable_profile_fields_not_cleared_but_other_allowed_edits_work(personnel_state):
    s = personnel_state;reader = await role_login(s,['employee:read','employee:write'],{})
    before = await profile_state(s)
    for data in [{'phone':None},{'id_card':None},{'birth_date':None},{'remark':None}]:
        assert (await reader.put(f'/api/v1/hr/employees/{s.eid}/profile',json=data)).status_code == 403
        assert await profile_state(s) == before
    assert (await reader.put(f'/api/v1/hr/employees/{s.eid}/profile',json={'gender':'female'})).status_code == 200
    after = await profile_state(s)
    assert after['gender'] == 'female'
    assert all(after[key] == value for key,value in before.items() if key not in {'gender','updated_at'})
    assert (await reader.post(f'/api/v1/hr/employees/{s.eid}/lifecycle',json={'action':'confirm','effective_date':'2026-11-29'})).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize('data',[{'phone':'138****8000'},{'email':'e***@example.test'},
    {'id_card':'310101********1234'},{'remark':'***'}])
async def test_masked_placeholders_never_overwrite_real_profile(personnel_state,data):
    s = personnel_state;reader = await role_login(s,['employee:read','employee:write'],FULL)
    before = await profile_state(s)
    response = await reader.put(f'/api/v1/hr/employees/{s.eid}/profile',json=data)
    assert response.status_code == 404 and '遮挡' in response.json()['message']
    assert await profile_state(s) == before
