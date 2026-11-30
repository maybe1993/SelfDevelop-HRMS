from tests.rbac_client import patch_user
"""工资和个税真实返回按角色显示；正常登录、原值保持、本人入口分别核对。"""
from copy import deepcopy
from decimal import Decimal
from uuid import uuid4
import pytest
from sqlalchemy import select, delete
from app.models.payroll import PayrollDetail, PayrollDetailItem, PayrollAdjustment, PayslipIssue, SalaryItem
from app.models.hr import SalaryProfile
from app.models.payroll_tax_config import PayrollTaxInput
from app.services.field_visibility import payroll_management_view
from app.services.permissions import Principal
from tests.test_hs02_sessions import accounts
from tests.test_payroll_transactions import payroll_transactions, read_state
from tests.test_insurance_piecework_visibility import role_login


def test_nested_payroll_projection_keeps_structure_and_original_values():
    raw = {'id': 11, 'gross_pay': '0', 'items': [{'code': 'BASE', 'formula': '12345', 'amount': '0'}],
        'tax_explanation': {'month_tax': '123', 'nested': [0, {'amount': '55'}]},
        'piecework_explanation': {'lines': [{'unit_price': '2', 'source': '填写的金额'}]},
        'attendance_explanation': {'actual_minutes': 480, 'absence_payroll_effect': '123'},
        'ledger': {'cumulative_income': '567', 'months_paid': 2}, 'parameters': {'other_deduction': '0'}}
    original = deepcopy(raw)
    result = payroll_management_view(raw, Principal(user_id=1, username='合成普通角色', employee_id=None))
    assert raw == original and result['id'] == 11
    assert result['gross_pay'] == result['items'][0]['formula'] == result['items'][0]['amount'] == '***'
    assert result['items'][0]['code'] == 'BASE' and result['amounts_hidden']
    assert result['tax_explanation']['nested'] == ['***', {'amount': '***'}]
    assert set(result['piecework_explanation']['lines'][0].values()) == {'***'}
    assert result['attendance_explanation'] == {'actual_minutes': 480, 'absence_payroll_effect': '***'}
    assert set(result['ledger'].values()) == {'***'} and result['parameters']['other_deduction'] == '***'


@pytest.mark.asyncio
async def test_payroll_lists_details_tax_inputs_hide_then_grant_and_revoke(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
        did = detail.id
        snapshot = deepcopy(detail.tax_snapshot)
        items = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == did))).all()
        originals = [(row.id, row.amount, row.formula_used) for row in items]
    reader = await role_login(s, ['payroll:read'], {})
    body = (await reader.get(f'/api/v1/payroll/details/{did}')).json()
    assert body['id'] == did and body['amounts_hidden']
    assert all(body[k] == '***' for k in ['gross_pay','net_pay','final_net_pay','tax','si_employee','hf_employee'])
    assert all(row['amount'] == row['formula'] == '***' for row in body['items'])
    assert body['tax_explanation'] and set(body['tax_explanation'].values()) == {'***'}
    tasks = (await reader.get('/api/v1/payroll/tasks', params={'period':'2026-11'})).json()
    task = next(t for t in tasks if t['id'] == s.tids[0])
    assert task['total_net'] == task['total_tax'] == '***' and task['employee_count'] == 1
    items = (await reader.get(f'/api/v1/payroll/schemes/{s.schemes[0]}/items')).json()
    assert items and all(row['formula'] == '***' for row in items)
    inputs = (await reader.get('/api/v1/payroll/tax/inputs', params={'period':'2026-11','employee_id':s.eid})).json()
    assert inputs['total'] == 1 and inputs['items'][0]['reason'] == '***'
    assert inputs['items'][0]['parameters']['other_deduction'] == '***'
    assert set(inputs['items'][0]['parameters']['opening'].values()) == {'***'}
    basis = (await reader.get(f'/api/v1/payroll/tax/employees/{s.eid}/basis', params={'period':'2026-11'})).json()
    assert basis['hire_date'] == basis['employed_months'] == '***'
    visible = await role_login(s, ['payroll:read'], {'payroll:view_amount':{'payroll':'visible'}})
    assert (await reader.get(f'/api/v1/payroll/details/{did}')).status_code == 401
    full = (await visible.get(f'/api/v1/payroll/details/{did}')).json()
    assert Decimal(full['gross_pay']) > 0 and full['tax_explanation'] == snapshot['explanation']
    # 工资金额许可不顺带开放任职日期；人员页日期许可也不串到工资入口。
    basis = (await visible.get(f'/api/v1/payroll/tax/employees/{s.eid}/basis', params={'period':'2026-11'})).json()
    assert basis['hire_date'] == '***'
    scoped = await role_login(s, ['payroll:read'], {'payroll:view_amount':{'approval':'visible'},
        'employee:view_dates':{'personnel':'visible','payroll':'visible'}})
    body = (await scoped.get(f'/api/v1/payroll/details/{did}')).json()
    assert body['gross_pay'] == '***'
    basis = (await scoped.get(f'/api/v1/payroll/tax/employees/{s.eid}/basis', params={'period':'2026-11'})).json()
    assert basis['hire_date'] == '2026-11-01' and basis['employed_months'] == 1
    async with s.factory() as db:
        detail = await db.get(PayrollDetail, did)
        assert detail.tax_snapshot == snapshot
        rows = (await db.scalars(select(PayrollDetailItem).where(PayrollDetailItem.detail_id == did))).all()
        assert [(row.id, row.amount, row.formula_used) for row in rows] == originals


@pytest.mark.asyncio
async def test_hidden_amounts_cannot_modify_calculate_lock_adjust_issue_or_salary_profile(payroll_transactions):
    s = payroll_transactions
    reader = await role_login(s, ['payroll:read','payroll:write','payroll:calculate','payroll:lock',
        'payroll:adjust','payroll:issue_payslip','salary:write'], {})
    before = await read_state(s)
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.tids[0]))
        did = detail.id
        item = await db.scalar(select(SalaryItem).where(SalaryItem.scheme_id == s.schemes[0]))
        item_id = item.id
        tax_input = await db.scalar(select(PayrollTaxInput).where(PayrollTaxInput.employee_id == s.eid))
        tax_parameters = deepcopy(tax_input.parameters); policy_id = tax_input.policy_id
        profile_ids = list(await db.scalars(select(SalaryProfile.id).where(SalaryProfile.employee_id == s.eid)))
    sid = s.schemes[0]
    operations = [
        ('POST','/payroll/schemes',{'code':'FV'+uuid4().hex[:10],'name':'合成新方案','effective_from':'2026-01-01'}),
        ('POST',f'/payroll/schemes/{sid}/items',{'code':'NEW','name':'新增分项','formula':'1'}),
        ('PUT',f'/payroll/schemes/{sid}/items/{item_id}',{'formula':'1'}),
        ('DELETE',f'/payroll/schemes/{sid}/items/{item_id}',None),
        *[('POST',f'/payroll/schemes/{sid}/{action}',None) for action in ['validate','publish','unpublish']],
        ('POST','/payroll/calculate',{'period':'2026-11','scheme_id':sid,'employee_ids':[s.eid]}),
        ('POST',f'/payroll/tasks/{s.tids[0]}/lock',{}),
        ('POST',f'/payroll/details/{did}/adjustments',{'adjust_type':'supplement','amount':'1','reason':'合成更正'}),
        ('POST',f'/payroll/details/{did}/payslip',None),
        ('POST',f'/payroll/tasks/{s.tids[0]}/issue-payslips',None),
        ('POST','/payroll/tax/inputs',{'employee_id':s.eid,'period':'2026-11','policy_id':policy_id,'parameters':tax_parameters,'reason':'合成核对'}),
        ('PUT',f'/hr/employees/{s.eid}/salary-profile',{'effective_from':'2026-11-01','monthly_salary':123}),
    ]
    for method, path, body in operations:
        response = await reader.request(method,'/api/v1'+path,json=body)
        assert response.status_code == 403, (method, path, response.status_code)
        assert response.json()['permission'] == 'payroll:view_amount'
    assert await read_state(s) == before
    async with s.factory() as db:
        assert list(await db.scalars(select(SalaryProfile.id).where(SalaryProfile.employee_id == s.eid))) == profile_ids
        assert not list(await db.scalars(select(PayrollAdjustment.id).where(PayrollAdjustment.detail_id == did)))
        assert not list(await db.scalars(select(PayslipIssue.id).where(PayslipIssue.detail_id == did)))


@pytest.mark.asyncio
async def test_own_payslip_remains_visible_without_management_amount_grant(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        did = await db.scalar(select(PayrollDetail.id).where(PayrollDetail.task_id == s.tids[0]))
    assert (await s.a.post(f'/api/v1/payroll/tasks/{s.tids[0]}/lock', json={})).status_code == 200
    assert (await s.a.post(f'/api/v1/payroll/details/{did}/payslip')).status_code == 201
    try:
        assert (await patch_user(s.a, s.uid, {'employee_id':s.eid})).status_code == 200
        worker = await role_login(s, ['portal:access'], {})
        rows = (await worker.get('/api/v1/payroll/my/payslips')).json()
        assert len(rows) == 1 and Decimal(rows[0]['gross_pay']) > 0
        detail = (await worker.get(f'/api/v1/payroll/my/payslips/{did}')).json()
        assert Decimal(detail['gross_pay']) > 0 and detail['tax_explanation']
        assert (await worker.get(f'/api/v1/payroll/details/{did}')).status_code == 403
        assert (await patch_user(s.a, s.uid, {'clear_employee':True})).status_code == 200
        worker, r = await s.login();assert r.status_code == 200
        assert (await worker.get(f'/api/v1/payroll/my/payslips/{did}')).status_code == 403
    finally:
        async with s.factory() as db:
            await db.execute(delete(PayslipIssue).where(PayslipIssue.detail_id == did));await db.commit()


@pytest.mark.asyncio
async def test_real_multiple_roles_combine_same_page_only_and_disabled_role_stops_display(payroll_transactions):
    from uuid import uuid4
    from sqlalchemy import delete
    from app.models.system import Role,RolePermission,UserRole
    from tests.rbac_client import patch_role,patch_user
    from tests.test_payroll_transactions import read_state
    s=payroll_transactions
    assert (await patch_role(s.a,s.rid,{'permission_codes':['payroll:read','insurance:read'],
        'field_visibility':{'payroll:view_amount':{'payroll':'hidden'},'insurance:view_base':{'insurance':'hidden'}},
        'expected_field_visibility':{}})).status_code==200
    created=await s.a.post('/api/v1/rbac/roles',json={'code':'multi_'+uuid4().hex[:12],'name':'合成显示角色',
        'field_visibility':{'payroll:view_amount':{'approval':'visible'},'insurance:view_base':{'insurance':'visible'}}})
    assert created.status_code==201;extra=created.json()['id']
    before=await read_state(s)
    try:
        assert (await patch_user(s.a,s.uid,{'role_ids':[s.rid,extra]})).status_code==200
        worker,r=await s.login();assert r.status_code==200
        me=(await worker.get('/api/v1/auth/me')).json();assert not me['is_super']
        async with s.factory() as db:
            did=await db.scalar(select(PayrollDetail.id).where(PayrollDetail.task_id==s.tids[0]))
        assert (await worker.get(f'/api/v1/payroll/details/{did}')).json()['gross_pay']=='***'
        enrollment=(await worker.get('/api/v1/insurance/enrollments',params={'employee_id':s.eid})).json()[0]
        assert Decimal(enrollment['declared_base'])==Decimal('10000')
        assert (await worker.get(f'/api/v1/hr/employees/{s.eid}')).status_code==403
        assert (await patch_role(s.a,extra,{'field_visibility':{'payroll:view_amount':{'approval':'visible','payroll':'visible'},
            'insurance:view_base':{'insurance':'visible'}},'expected_field_visibility':{
            'payroll:view_amount':{'approval':'visible'},'insurance:view_base':{'insurance':'visible'}}})).status_code==200
        assert (await worker.get('/api/v1/auth/me')).status_code==401
        worker,r=await s.login();assert r.status_code==200
        assert Decimal((await worker.get(f'/api/v1/payroll/details/{did}')).json()['gross_pay'])>0
        assert (await patch_role(s.a,extra,{'status':'disabled'})).status_code==200
        assert (await worker.get('/api/v1/auth/me')).status_code==401
        worker,r=await s.login();assert r.status_code==200
        assert (await worker.get(f'/api/v1/payroll/details/{did}')).json()['gross_pay']=='***'
        assert (await worker.get('/api/v1/insurance/enrollments',params={'employee_id':s.eid})).json()[0]['declared_base']=='***'
        assert await read_state(s)==before
    finally:
        assert (await patch_user(s.a,s.uid,{'role_ids':[s.rid]})).status_code==200
        async with s.factory() as db:
            await db.execute(delete(UserRole).where(UserRole.role_id==extra))
            await db.execute(delete(RolePermission).where(RolePermission.role_id==extra))
            await db.execute(delete(Role).where(Role.id==extra));await db.commit()
