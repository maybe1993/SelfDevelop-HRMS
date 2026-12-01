"""合同维护的真实等待和收权检查；不与纯范围矩阵的模拟身份混算。"""
import asyncio
import json
from copy import deepcopy
from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete,select,text

from app.models.contract_effect import ContractManualChange
from app.models.hr import Contract
from app.models.system import Employee
from tests.test_hs02_sessions import accounts
from tests.test_training_write_access import training_writer,login_role,wait_for_holder
from tests.rbac_client import patch_role


@pytest_asyncio.fixture
async def contract_writer(training_writer):
    s=training_writer
    async with s.factory() as db:
        contract=Contract(employee_id=s.people[1],contract_no='CP-'+uuid4().hex[:16],
            contract_type='fixed_term',start_date=date(2026,1,1),end_date=date(2030,12,31),
            contract_category='labor',renewal_count=0,terminated=False,remark='保留原合同合成备注')
        db.add(contract);await db.commit();s.contract=contract.id
    try:
        s.contract_worker=await login_role(s,['employee:read','employee:write'])
        yield s
    finally:
        async with s.factory() as db:
            await db.execute(delete(ContractManualChange).where(ContractManualChange.contract_id == s.contract))
            await db.execute(delete(Contract).where(Contract.id==s.contract));await db.commit()


async def contract_state(s):
    async with s.factory() as db:
        contract=await db.get(Contract,s.contract)
        employee=await db.get(Employee,s.people[1])
        return dict(contract={c.name:deepcopy(getattr(contract,c.name)) for c in Contract.__table__.columns},
            employee={c.name:deepcopy(getattr(employee,c.name)) for c in Employee.__table__.columns})


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['none','permission'])
async def test_contract_update_waiting_permission_change(contract_writer,change):
    s=contract_writer;before=await contract_state(s);value='本次经办核对后填写的合成合同备注'
    holder=s.factory();await holder.begin()
    await holder.execute(select(Contract.id).where(Contract.id==s.contract).with_for_update())
    pid=await holder.scalar(text('SELECT pg_backend_pid()'))
    pending=asyncio.create_task(s.contract_worker.put(f'/api/v1/hr/contracts/{s.contract}',json={'remark':value}))
    try:
        await wait_for_holder(s,pid,pending)
        if change=='permission':
            response=await patch_role(s.admin,s.rid,dict(permission_codes=['employee:read']))
            assert response.status_code==200
    finally:
        await holder.rollback();await holder.close()
        response=await asyncio.wait_for(pending,30)
    after=await contract_state(s)
    print(json.dumps(dict(proof='CONTRACT_WAIT_ACCESS',operation='contract_update',change=change,status=response.status_code,original_records_unchanged=after==before)))
    assert response.status_code==(200 if change=='none' else 401)
    if change=='permission':
        assert after==before
    else:
        expected=deepcopy(before);expected['contract']['remark']=value
        expected['contract']['updated_at']=after['contract']['updated_at']
        assert after==expected
