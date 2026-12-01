"""按所选月份分别办理社保和公积金；真实账号、服务器隔离资料。"""
import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.insurance_change import InsuranceMonthlyChange as Change, InsuranceMonthlyComponent as Component
from app.services.insurance import InsuranceConfigError
from app.services.insurance_coverage import monthly_contributions, month_end
from tests.rbac_client import patch_role
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_personnel_field_visibility import personnel_state  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_enrollment_period_registration import close, register, registration  # noqa: F401


HR = '/api/v1/insurance/monthly-changes'


@pytest_asyncio.fixture
async def monthly_changes(registration):
    s = registration
    try:
        yield s
    finally:
        async with s.factory() as db:
            ids = select(Change.id).where(Change.employee_id.in_([s.eid,s.other_eid]))
            await db.execute(delete(Component).where(Component.change_id.in_(ids)))
            await db.execute(delete(Change).where(Change.employee_id.in_([s.eid,s.other_eid])))
            await db.commit()


async def view(s, month, client=None, eid=None):
    response = await (client or s.clerk).get(HR,params={'effective_month':month,'employee_id':eid or s.eid})
    assert response.status_code==200
    return response.json()


async def body(s, month, *components):
    read = await view(s, month)
    return dict(employee_id=s.eid, effective_month=month, components=list(components),
                expected_configuration_token=read['configuration_token'], request_id=str(uuid4()), reason='HR 核对参保办理')


async def covered(s, month):
    async with s.factory() as db:
        return (await monthly_contributions(db,[s.eid],month_end(month)))[s.eid]


def stop(part):
    return {'component':part, 'status':'stopped'}


def active(s, part, amount):
    return {'component':part,'status':'active','policy_id':s.test_policy,'declared_base':amount}


async def submit(s, month, *components):
    response = await s.clerk.post(HR,json=await body(s,month,*components))
    assert response.status_code==201
    return response.json()['id']


@pytest.mark.asyncio
async def test_selected_month_and_independent_components_preserve_previous_and_future_choices(monthly_changes):
    s=monthly_changes
    assert (await register(s,'2026-01-01')).status_code==201
    future=await submit(s,'2027-04',active(s,'hf','8000'))
    retro=await submit(s,'2027-02',stop('si'))
    original=await covered(s,'2027-01')
    assert original['basis'] is None
    assert Decimal(original['si_employee'])==200 and Decimal(original['hf_employee'])==40
    feb=await covered(s,'2027-02')
    assert feb['basis']=={'si':retro,'hf':None}
    assert Decimal(feb['si_employee'])==Decimal(feb['si_employer'])==Decimal(feb['si_base'])==0
    assert Decimal(feb['hf_employee'])==40 and Decimal(feb['hf_employer'])==80 and Decimal(feb['hf_base'])==4000
    apr=await covered(s,'2027-04')
    assert apr['basis']=={'si':retro,'hf':future}
    assert Decimal(apr['hf_employee'])==80 and Decimal(apr['hf_employer'])==160 and Decimal(apr['si_employee'])==0
    preview=await s.clerk.post('/api/v1/insurance/preview',params={'period':'2027-04'})
    assert preview.status_code==200
    entry=next(r for r in preview.json() if r['employee_id']==s.eid)
    assert entry['ok'] and entry['hf_employee']==apr['hf_employee'] and entry['si_employee']==apr['si_employee']
    assert entry['employee_total']==apr['employee_total']


@pytest.mark.asyncio
async def test_explicit_stopped_means_zero_but_unregistered_component_still_requires_review(monthly_changes):
    s=monthly_changes
    await submit(s,'2027-01',stop('si'))
    state=await view(s,'2027-03')
    assert state['coverage']['hf']['status']=='missing' and state['coverage']['si']['status']=='stopped'
    with pytest.raises(InsuranceConfigError,match='公积金'):
        await covered(s,'2027-03')
    await submit(s,'2027-02',stop('hf'))
    both=await covered(s,'2027-03')
    assert all(Decimal(both[k])==0 for k in ['si_employee','hf_employee','si_employer','hf_employer','employee_total','employer_total'])
    assert all(Decimal(item)==0 for item in both['items'].values())


@pytest.mark.asyncio
async def test_repeated_and_stale_forms_preserve_one_record_and_history(monthly_changes):
    s=monthly_changes
    old=await body(s,'2027-01',stop('si'))
    current=await body(s,'2027-01',active(s,'si','5000'),stop('hf'))
    a,b=await asyncio.gather(s.clerk.post(HR,json=current),s.clerk.post(HR,json=current))
    assert a.status_code==b.status_code==201
    assert a.json()['id']==b.json()['id'] and sorted([a.json()['idempotent'],b.json()['idempotent']])==[False,True]
    assert (await s.clerk.post(HR,json=old)).status_code==409
    assert (await s.clerk.post(HR,json={**current,'reason':'另一项办理'})).status_code==409
    before=await view(s,'2027-01')
    assert len(before['items'])==1
    replacement=await submit(s,'2027-01',active(s,'si','6000'))
    history=(await view(s,'2027-01'))['items']
    assert history[1:]==before['items']
    updated=await covered(s,'2027-01')
    assert updated['basis']=={'si':replacement,'hf':a.json()['id']}
    assert Decimal(updated['si_base'])==6000 and Decimal(updated['hf_base'])==0


@pytest.mark.asyncio
async def test_employee_reads_own_state_and_estimated_payment_even_without_base_visibility(monthly_changes):
    s=monthly_changes
    await submit(s,'2027-01',active(s,'si','5000'),stop('hf'))
    worker=await role_login(s,['portal:access'],{})
    result=await worker.get('/api/v1/my/insurance-coverage',params={'effective_month':'2027-01'})
    assert result.status_code==200
    mine=result.json()
    assert mine['coverage']['si']['status']=='active' and mine['coverage']['hf']['status']=='stopped'
    assert Decimal(mine['si_employee'])==250 and Decimal(mine['hf_employee'])==0
    assert all(k not in mine['coverage'][p] for p in ('si','hf') for k in ('declared_base','base_used','change_id','policy_id'))
    assert 'HR 核对参保办理' not in str(mine)
    denied=await worker.post('/api/v1/my/requests',json={'request_type':'si_change','title':'参保变更',
        'request_id':str(uuid4()),'detail':{'effective_month':'2027-01'}})
    assert denied.status_code==403
    assert (await worker.get(HR,params={'employee_id':s.eid,'effective_month':'2027-01'})).status_code==403


@pytest.mark.asyncio
async def test_missing_or_invalid_effective_month_never_replaced_by_current_month(monthly_changes):
    s=monthly_changes
    payload=await body(s,'2027-01',stop('si'))
    for value in ('2027-00','2027-13','2027-1','2027-01-01','0000-01',''):
        response=await s.clerk.post(HR,json={**payload,'effective_month':value})
        assert response.status_code==422
    missing={k:v for k,v in payload.items() if k!='effective_month'}
    assert (await s.clerk.post(HR,json=missing)).status_code==422
    assert (await view(s,'2027-01'))['items']==[]


@pytest.mark.asyncio
async def test_role_controls_staff_scope_and_who_can_read_or_change_bases(monthly_changes):
    s = monthly_changes
    month = '2027-01'
    await submit(s, month, active(s, 'si', '5000'), stop('hf'))
    replacement = await body(s, month, stop('si'))
    permissions = ['insurance:read', 'insurance:write', 'portal:access']
    assert (await patch_role(s.a, s.rid, {'data_scope_type':'self'})).status_code == 200
    reader = await role_login(s, permissions, {})
    own = await view(s, month, reader)
    assert own['items'][0]['reason'] == '***'
    assert '5000' not in str(own['items'][0]['components'])
    assert 'declared_base' not in own['coverage']['si']
    assert (await reader.post(HR, json=replacement)).status_code == 403
    params = {'effective_month':month, 'employee_id':s.other_eid}
    assert (await reader.get(HR, params=params)).status_code == 404

    viewer = await role_login(s, permissions, {'insurance:view_base':{'insurance':'visible'}})
    assert (await viewer.get(HR, params=params)).status_code == 404
    assert (await viewer.post(HR, json={**replacement, 'employee_id':s.other_eid})).status_code == 404
    mine = await viewer.get('/api/v1/my/insurance-coverage', params={'effective_month':month})
    assert mine.status_code == 200
    assert Decimal(mine.json()['coverage']['si']['declared_base']) == 5000
    assert Decimal(mine.json()['coverage']['si']['base_used']) == 5000
    assert len((await view(s, month, viewer))['items']) == 1


@pytest.mark.asyncio
async def test_old_interval_and_monthly_change_each_keep_their_dates(monthly_changes):
    s = monthly_changes
    await submit(s, '2027-02', active(s, 'hf', '5000'))
    old = await register(s, '2027-01-01')
    assert old.status_code == 201 and '按月变更' in old.json()['message']
    record = old.json()['enrollment_id']
    after = await close(s, record, '2027-03-01')
    assert '这份参保记录' in after['message'] and '按月变更' in after['message']
    assert Decimal((await covered(s, '2027-01'))['hf_employee']) == 40
    february = await covered(s, '2027-02')
    assert Decimal(february['hf_employee']) == 50 and Decimal(february['si_employee']) == 200
    march = await view(s, '2027-03')
    assert march['coverage']['si']['status'] == 'missing'
    assert march['coverage']['hf']['status'] == 'active'
    assert Decimal(march['coverage']['hf']['declared_base']) == 5000
    invalid = await s.clerk.post('/api/v1/insurance/preview', params={'period':'0000-01'})
    assert invalid.status_code == 404 and '年份' in invalid.json()['message']


@pytest.mark.asyncio
async def test_different_insurance_limits_do_not_show_one_common_contribution_base(monthly_changes):
    s = monthly_changes
    assert (await register(s, '2027-01-01')).status_code == 201
    changed = await s.a.put(f'/api/v1/insurance/policies/{s.test_policy}',
                            json={'rates':[{'kind':'medical','base_floor':'6000'}]})
    assert changed.status_code == 200
    result = await covered(s, '2027-02')
    assert Decimal(result['si_base']) == Decimal(result['hf_base']) == 4000
    assert result['base_used'] is None
    assert Decimal(result['si_employee']) == 220 and Decimal(result['hf_employee']) == 40
    groups = (await view(s, '2027-02'))['coverage']
    assert groups['si']['base_used'] is None and Decimal(groups['hf']['base_used']) == 4000
