"""原FR-SYS-03反例：新普通只读角色未授予金额显示权限。仅服务器独立库。"""
import json
import pytest
from sqlalchemy import select
from app.models.payroll import PayrollDetail
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions


@pytest.mark.asyncio
@pytest.mark.parametrize('domain', ['payroll', 'insurance'])
async def test_new_readonly_role_without_amount_permission_masks_fields(payroll_transactions, domain):
    s=payroll_transactions
    permission=domain+':read'
    r=await s.a.patch(f'/api/v1/rbac/roles/{s.rid}', json={'permission_codes':[permission]})
    assert r.status_code==200
    reader,r=await s.login();assert r.status_code==200
    me=(await reader.get('/api/v1/auth/me')).json()
    assert me['permissions']==[permission] and not me['is_super']
    if domain=='payroll':
        async with s.factory() as db:
            did=await db.scalar(select(PayrollDetail.id).where(PayrollDetail.task_id==s.tids[0]))
        r=await reader.get(f'/api/v1/payroll/details/{did}');assert r.status_code==200
        body=r.json()
        r=await reader.get('/api/v1/payroll/tasks',params={'period':'2026-11'});assert r.status_code==200
        task=next(row for row in r.json() if row['id']==s.tids[0])
        masked={'detail_gross':body['gross_pay'] in (None,'***'),
                'detail_net':body['net_pay'] in (None,'***'),
                'detail_tax':body['tax'] in (None,'***'),
                'task_total_net':task['total_net'] in (None,'***'),
                'item_amounts':all(row['amount'] in (None,'***') for row in body['items'])}
    else:
        r=await reader.get('/api/v1/insurance/enrollments',params={'employee_id':s.eid})
        assert r.status_code==200 and len(r.json())==1
        masked={'personal_declared_base':r.json()[0]['declared_base'] in (None,'***')}
    print(json.dumps(dict(proof='SENSITIVE_FIELD_VISIBILITY_BASELINE',domain=domain,
                         normal_login=True,role_permissions=me['permissions'],masked=masked)))
    assert all(masked.values()),'未授予敏感内容显示权限的普通只读角色仍收到原金额或个人参保基数'
