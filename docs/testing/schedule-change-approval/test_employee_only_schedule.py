"""在已冻结的同一服务器镜像上补查只有员工中心权限的账号，仅挂载本文件。"""
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.approval import FlowNodeInstance
from tests.test_schedule_change_approval import (BASE, accounts, change, contract_directory_reads, enable,
                                                  ok, payload, pending)
from tests.test_insurance_piecework_visibility import role_login


@pytest.mark.asyncio
async def test_portal_only_employee_sees_own_effective_shift_before_vote_and_after(change):
    s = change
    await enable(s)
    other = s.cd_people[1]
    ok(await s.a.post(BASE+'/assign', json={'items':[{
        'employee_id':other, 'work_date':s.day, 'shift_id':s.new}]}))
    iid = ok(await s.a.post(BASE+'/change-requests', json={
        **payload(s),'request_id':str(uuid4())}),201)['instance_id']
    employee = await role_login(s,['portal:access'],{})
    me = ok(await employee.get('/api/v1/auth/me'))
    assert set(me['permissions']) == {'portal:access'} and not me['is_super']
    path = '/api/v1/my/attendance/summary'
    period = {'period':s.day[:7],'employee_id':other}
    result = ok(await employee.get(path,params=period))
    assert [(row['work_date'],row['shift_id']) for row in result['schedule']]==[(s.day,s.old)]
    assert (await employee.get(BASE,params={'start_date':s.day,'end_date':s.day})).status_code==403
    assert (await employee.get(f'/api/v1/my/requests/{iid}')).status_code==404
    nid = await pending(s,iid)
    ok(await s.a.post(f'/api/v1/my/todo/{nid}/act',json={'action':'approve'}))
    result = ok(await employee.get(path,params=period))
    assert [(row['work_date'],row['shift_name'],row['end_day_offset']) for row in result['schedule']]==[
        (s.day,'演示夜班',1)]
    async with s.factory() as db:
        assert (await db.scalar(select(FlowNodeInstance.status).where(FlowNodeInstance.id==nid))) == 'approved'
