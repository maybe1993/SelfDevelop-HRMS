"""使用正常账号核对首份月薪的纸本和系统合同依据，旧工资与税费保持。"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.hr import Contract, SalaryProfile
from app.models.contract_effect import ContractManualChange
from app.models.salary_contract_basis import SalaryContractBasis
from app.services.salary_contract_basis import disputed_profile_ids
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts
from tests.test_personnel_field_visibility import personnel_state
from tests.test_insurance_piecework_visibility import role_login
from tests.test_salary_profile_history import FULL, salary_state, save
from tests.test_payroll_transactions import payroll_transactions
from tests.test_training_write_access import training_writer
from tests.training_approval_fixtures import training_flow_case
from tests.test_salary_adjust_business_flow import salary_case, visible_salary, old_wages, basis, submit, todo


def path(eid,pid):
    return f'/api/v1/hr/employees/{eid}/salary-profiles/{pid}/contract-basis'


def paper(amount='21750', version=0):
    return dict(expected_version=version,source_kind='paper',archive_no='纸本档案-八月-017',
                clause_location='第三页第二条',agreed_monthly_salary=amount)


async def clear(db,eid):
    profiles=select(SalaryProfile.id).where(SalaryProfile.employee_id==eid)
    await db.execute(delete(SalaryContractBasis).where(SalaryContractBasis.profile_id.in_(profiles)))


@pytest_asyncio.fixture
async def sample(salary_state):
    s=salary_state
    first=await save(s.a,s.eid)
    assert first.status_code==200
    s.first=first.json()['id']
    try:
        yield s
    finally:
        async with s.factory() as db:
            await clear(db,s.eid)
            contract_ids=select(Contract.id).where(Contract.employee_id.in_([s.eid,s.other_eid]))
            await db.execute(delete(ContractManualChange).where(ContractManualChange.contract_id.in_(contract_ids)))
            await db.execute(delete(Contract).where(Contract.employee_id.in_([s.eid,s.other_eid])))
            await db.commit()


@pytest.mark.asyncio
async def test_paper_disagreement_recheck_and_retry_preserve_old_salary(sample):
    s=sample
    url=path(s.eid,s.first)
    before=(await s.a.get(f'/api/v1/hr/employees/{s.eid}/salary-profiles')).json()
    original=(await s.a.get(url)).json()
    assert original['status']=='unrecorded' and original['items']==[] and original['can_register']
    mismatch=await s.a.post(url,json=paper('21500'))
    assert mismatch.status_code==201
    row=mismatch.json()['items'][0]
    assert row['status']=='mismatch' and not row['amount_matches'] and str(row['profile_monthly_salary'])=='21750.00'
    assert row['contract_id'] is None and row['verified_by_name'] and row['archive_no']==paper()['archive_no']
    async with s.factory() as db:
        assert await disputed_profile_ids(db,s.eid,[s.first])=={s.first}
        assert not await disputed_profile_ids(db,s.other_eid,[s.first])
        assert not await disputed_profile_ids(db,s.eid,[])
    assert (await s.a.post(url,json=paper('21500'))).json()['version']==1
    assert (await s.a.post(url,json=paper('21200'))).status_code==409
    confirmed=await s.a.post(url,json=paper(version=1))
    assert confirmed.status_code==201 and [r['status'] for r in confirmed.json()['items']]==['confirmed','mismatch']
    assert (await s.a.get(f'/api/v1/hr/employees/{s.eid}/salary-profiles')).json()==before
    async with s.factory() as db:
        assert not await disputed_profile_ids(db,s.eid,[s.first])


async def labor(s,eid,kind='labor'):
    response=await s.a.post('/api/v1/hr/contracts',params={'employee_id':eid},json={
        'contract_no':'核对-'+uuid4().hex[:12],'start_date':'2025-11-01','end_date':'2027-10-31','contract_category':kind})
    assert response.status_code==201
    return response.json()['id']


@pytest.mark.asyncio
async def test_salary_writer_selects_only_own_labor_contract_and_freezes_approved_reference(sample):
    s=sample
    mine=await labor(s,s.eid)
    await labor(s,s.eid,'confidentiality')
    other=await labor(s,s.other_eid)
    url=path(s.eid,s.first)
    writer=await role_login(s,['payroll:read','salary:write'],FULL)
    assert (await writer.get('/api/v1/hr/contracts')).status_code==403
    options=await writer.get(url+'/contracts')
    assert options.status_code==200
    rows=options.json()['items']
    assert len(rows)==1 and rows[0]['id']==mine and set(rows[0])=={'id','contract_no','contract_version','start_date','end_date'}
    data=dict(source_kind='system',expected_version=0,contract_id=mine,expected_contract_version=rows[0]['contract_version'],
              agreed_monthly_salary='21750.00')
    assert (await writer.post(url,json={**data,'contract_id':other})).status_code==404
    changed=await s.a.put(f'/api/v1/hr/contracts/{mine}',json={'remark':'仅供人事核对的旧备注'})
    assert changed.status_code==200
    assert (await writer.post(url,json=data)).status_code==409
    current=(await writer.get(url+'/contracts')).json()['items'][0]
    data['expected_contract_version']=current['contract_version']
    result=await writer.post(url,json=data)
    assert result.status_code==201 and result.json()['status']=='confirmed'
    assert result.json()['items'][0]['contract_no']==current['contract_no']
    assert '仅供人事' not in result.text
    assert (await s.a.put(f'/api/v1/hr/contracts/{mine}',json={'end_date':'2028-01-01'})).status_code==200
    archived=(await writer.get(url)).json()['items'][0]
    assert archived['contract_end_date']==current['end_date'] and archived['contract_version']==data['expected_contract_version']


@pytest.mark.asyncio
@pytest.mark.parametrize('mode',['read_only','hidden','approval_amount_only','ordinary_employee','outside'])
async def test_basis_uses_salary_roles_scope_and_amount_display(sample,mode):
    s=sample
    read=mode=='read_only'
    role=['payroll:read'] if read else ['portal:access'] if mode=='ordinary_employee' else ['payroll:read','salary:write']
    policy={} if mode=='hidden' else {'payroll:view_amount':{'approval':'visible'}} if mode=='approval_amount_only' else FULL
    if mode=='outside':
        assert (await patch_user(s.a,s.uid,{'employee_id':s.other_eid})).status_code==200
        assert (await patch_role(s.a,s.rid,{'data_scope_type':'self'})).status_code==200
    client=await role_login(s,role,policy)
    url=path(s.eid,s.first)
    before = await s.a.get(url)
    assert before.status_code == 200 and before.json()['items'] == []
    r=await client.get(url)
    assert r.status_code==(200 if read else 404 if mode=='outside' else 403)
    if read:
        assert not r.json()['can_register']
    assert (await client.post(url,json=paper())).status_code==(404 if mode=='outside' else 403)
    assert (await client.get(url+'/contracts')).status_code==(404 if mode=='outside' else 403)
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] != client.cookies['session_id']
    after = await reader.get(url)
    assert after.status_code == 200 and after.json() == before.json()


@pytest.mark.asyncio
async def test_contract_basis_requires_salary_read_for_selection_and_registration(sample):
    s = sample
    url = path(s.eid, s.first)
    before = await s.a.get(url)
    assert before.status_code == 200
    client = await role_login(s, ['salary:write'], FULL)
    assert (await client.get(url + '/contracts')).status_code == 403
    refused = await client.post(url, json=paper())
    reader, login = await s.login(is_admin=True)
    assert login.status_code == 200 and reader.cookies['session_id'] != client.cookies['session_id']
    after = await reader.get(url)
    assert refused.status_code == 403 and after.status_code == 200 and after.json() == before.json()
    editor = await role_login(s, ['payroll:read', 'salary:write'], FULL)
    assert (await editor.get(url + '/contracts')).status_code == 200
    assert (await editor.post(url, json=paper())).status_code == 201
    assert (await reader.get(url)).json()['status'] == 'confirmed'


@pytest.mark.asyncio
async def test_first_monthly_profile_only_other_old_profiles_are_not_inferred(sample):
    s=sample
    second=await save(s.a,s.eid,monthly_salary='22000',effective_from='2027-01-01')
    assert second.status_code==200
    data=(await s.a.get(path(s.eid,second.json()['id']))).json()
    assert not data['can_register'] and data['status']=='unrecorded' and len(data['chain'])==1
    assert (await s.a.post(path(s.eid,second.json()['id']),json=paper('22000'))).status_code==409
    assert (await s.a.post(path(s.eid,s.first),json={**paper(),'archive_no':'  '})).status_code==422


@pytest.mark.asyncio
@visible_salary
async def test_approved_new_salary_reads_original_basis_without_attaching_old_difference_to_new_amount(salary_case):
    s=salary_case
    wages=await old_wages(s)
    async with s.factory() as db:
        root=await db.scalar(select(SalaryProfile).where(SalaryProfile.employee_id==s.eid)
            .order_by(SalaryProfile.effective_from,SalaryProfile.id).limit(1))
        first=root.id
    try:
        saved=await s.admin.post(path(s.eid,first),json=paper('90000'))
        assert saved.status_code==201 and saved.json()['status']=='mismatch'
        submitted=await submit(s,{**await basis(s),'new_amount':'125000.12'})
        assert submitted.status_code==201
        iid=submitted.json()['instance_id']
        task=await todo(s,iid)
        acted=await s.tf_reviewer.post(f"/api/v1/my/todo/{task['node_id']}/act",json={'action':'approve'})
        assert acted.status_code==200
        own=await s.tf_worker.get(f'/api/v1/my/requests/{iid}')
        pid=own.json()['salary_adjust_effect']['profile_id']
        actual=await s.admin.get(path(s.eid,pid))
        assert actual.status_code==200
        data=actual.json()
        assert data['root_profile_id']==first and [r['profile_id'] for r in data['chain']]==[pid,first]
        assert data['status']=='mismatch' and not data['can_register']
        assert paper()['archive_no'] not in own.text
        async with s.factory() as db:
            assert not await disputed_profile_ids(db,s.eid,[pid])
            assert await disputed_profile_ids(db,s.eid,[pid,first])=={first}
        assert await old_wages(s)==wages
    finally:
        async with s.factory() as db:
            await clear(db,s.eid)
            await db.commit()


@pytest.mark.asyncio
async def test_two_confirmations_of_same_version_keep_exactly_one_result(sample):
    import asyncio
    s=sample
    url=path(s.eid,s.first)
    left,right=await asyncio.gather(s.a.post(url,json=paper()),s.a.post(url,json={**paper(),'archive_no':'另一纸本归档号'}))
    assert sorted([left.status_code,right.status_code])==[201,409]
    current=(await s.a.get(url)).json()
    winner=left if left.status_code==201 else right
    assert current['version']==1 and len(current['items'])==1
    assert current['items']==winner.json()['items']
