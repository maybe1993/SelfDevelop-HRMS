"""财务读取补验：真账号、真Cookie、已存在业务资料，不修改认证或生产函数。

仅由主任务在服务器隔离库执行。已有等待与旧业务断言原样保留。
"""
from decimal import Decimal
import json
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.models.payroll import PayrollDetail, PayslipIssue
from app.models.piecework import PieceworkVersion
from tests.rbac_client import patch_role, patch_user
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401
from tests.test_insurance_piecework_visibility import role_login
from tests.test_piecework_tax_waiting_access import piece_tax_writer, business_state, post_ok  # noqa: F401

ROOT = '/api/v1'
READS = ['payroll:read', 'payroll:piecework_read', 'insurance:read']
FULL = {'payroll:view_amount': {'payroll': 'visible', 'piecework': 'visible'},
        'insurance:view_base': {'insurance': 'visible'},
        'employee:view_dates': {'payroll': 'visible'}}
WRONG_CONTEXT = {'payroll:view_amount': {'approval': 'visible'},
                 'insurance:view_base': {'approval': 'visible'},
                 'employee:view_dates': {'personnel': 'visible'}}
MODES = ['company', 'self', 'outside', 'no_function', 'hidden', 'wrong_context']


@pytest_asyncio.fixture
async def financial_reads(piece_tax_writer):
    s = piece_tax_writer
    # 一个有描述、有公式的实际公司方案，避免用空值证明隐藏成功。
    scheme = await post_ok(s, ROOT + '/payroll/schemes', dict(
        code='FR-' + uuid4().hex[:12], name='读取权限专用公司方案',
        description='合成工资资料核对说明 100000', effective_from='2026-01-01'), 201)
    s.schemes.append(scheme['id'])
    await post_ok(s, f'{ROOT}/payroll/schemes/{scheme["id"]}/items', dict(
        code='CHECK', name='合成工资项目', formula='base_salary', item_type='income'), 201)
    async with s.factory() as db:
        detail = await db.scalar(select(PayrollDetail).where(PayrollDetail.task_id == s.pt_task))
        version = await db.get(PieceworkVersion, s.pt_protected)
        assert detail is not None and detail.status == 'locked' and detail.tax > 0
        s.fr_detail, s.fr_sheet, s.fr_scheme = detail.id, version.sheet_id, scheme['id']
    # 目标员工、经办原绑定员工是两个实际存在的人；后者没有目标工资。
    assert s.eid != s.pt_people[0]
    yield s


async def login_mode(s, mode, permissions=READS):
    assert mode in MODES
    bound = s.pt_people[0] if mode == 'outside' else s.eid
    assert (await patch_user(s.a, s.uid, {'employee_id': bound})).status_code == 200
    scope = 'self' if mode in ('self', 'outside') else 'company'
    assert (await patch_role(s.a, s.rid, {'data_scope_type': scope})).status_code == 200
    visibility = {} if mode == 'hidden' else WRONG_CONTEXT if mode == 'wrong_context' else FULL
    reader = await role_login(s, ['portal:access'] if mode == 'no_function' else permissions, visibility)
    me = await reader.get(ROOT + '/auth/me')
    assert me.status_code == 200 and me.json()['user_id'] == s.uid
    assert me.json()['employee_id'] == bound and not me.json()['is_super']
    assert reader.cookies.get('session_id'), '必须使用正常登录取得的真实Cookie'
    return reader


def routes(s):
    return {
        'salary_history': (f'/hr/employees/{s.eid}/salary-profiles', {}),
        'wage_detail': (f'/payroll/details/{s.fr_detail}', {}),
        'wage_tasks': ('/payroll/tasks', {'period': '2026-11', 'limit': 100}),
        'wage_task_details': (f'/payroll/tasks/{s.pt_task}/details', {}),
        'tax_inputs': ('/payroll/tax/inputs', {'period': '2026-11', 'employee_id': s.eid}),
        'tax_basis': (f'/payroll/tax/employees/{s.eid}/basis', {'period': '2026-11'}),
        'insurance_enrollments': ('/insurance/enrollments', {'employee_id': s.eid}),
        'piece_versions': (f'/payroll/piecework/sheets/{s.fr_sheet}/versions', {}),
        'company_schemes': ('/payroll/schemes', {}),
        'company_scheme_items': (f'/payroll/schemes/{s.fr_scheme}/items', {}),
        'company_variable_catalog': ('/payroll/variable-catalog', {}),
        'company_tax_policies': ('/payroll/tax/policies', {'page_size': 200}),
        'company_insurance_policies': ('/insurance/policies', {}),
    }


def target_task(s, data):
    return next(row for row in data if row['id'] == s.pt_task)


def hidden_leaves(value):
    if isinstance(value, dict):
        assert value
        for item in value.values():
            hidden_leaves(item)
    elif isinstance(value, list):
        for item in value:
            hidden_leaves(item)
    else:
        assert value in ('***', None, '')


def check_personal_value(s, name, data, original, hidden):
    if name == 'salary_history':
        assert data['total'] > 0 and data['employee_id'] == s.eid
        assert data['items'][0]['monthly_salary'] == ('***' if hidden else original['items'][0]['monthly_salary'])
        if not hidden:
            assert Decimal(data['items'][0]['monthly_salary']) == 100000
    elif name == 'wage_detail':
        assert data['id'] == s.fr_detail and data['employee_id'] == s.eid and data['status'] == 'locked'
        for field in ('gross_pay', 'tax', 'net_pay', 'si_employee', 'hf_employee', 'final_net_pay'):
            assert data[field] == ('***' if hidden else original[field])
        assert data['items']
        for item in data['items']:
            assert item['amount'] == ('***' if hidden else next(row['amount'] for row in original['items'] if row['code'] == item['code']))
            assert item['formula'] == ('***' if hidden else next(row['formula'] for row in original['items'] if row['code'] == item['code']))
        if hidden:
            hidden_leaves(data['tax_explanation'])
            hidden_leaves(data['piecework_explanation'])
    elif name == 'wage_tasks':
        actual, before = target_task(s, data), target_task(s, original)
        assert actual['status'] == 'locked' and actual['employee_count'] == 1
        for field in ('total_net', 'total_tax'):
            assert actual[field] == ('***' if hidden else before[field])
        if hidden:
            assert all(row['total_net'] == row['total_tax'] == '***' for row in data)
    elif name == 'wage_task_details':
        assert data['total'] == 1 and data['items'][0]['id'] == s.fr_detail
        row, before = data['items'][0], original['items'][0]
        for field in ('gross_pay', 'tax', 'net_pay', 'final_net_pay'):
            assert row[field] == ('***' if hidden else before[field])
        assert row['items']
        if hidden:
            assert all(item['amount'] == '***' for item in row['items'])
        else:
            assert row == before
    elif name == 'tax_inputs':
        assert data['total'] == 1 and data['items'][0]['employee_id'] == s.eid
        assert data['items'][0]['id'] == original['items'][0]['id']
        if hidden:
            hidden_leaves(data['items'][0]['parameters'])
            assert data['items'][0]['reason'] == '***'
        else:
            assert data['items'] == original['items']
    elif name == 'tax_basis':
        assert data['employee_id'] == s.eid and original['ledger']
        if hidden:
            hidden_leaves(data['ledger'])
            assert data['hire_date'] == data['employed_months'] == '***'
        else:
            assert data == original
    elif name == 'insurance_enrollments':
        assert len(data) == len(original) == 1 and data[0]['employee_id'] == s.eid
        assert data[0]['id'] == original[0]['id']
        assert data[0]['declared_base'] == ('***' if hidden else original[0]['declared_base'])
        if not hidden:
            assert Decimal(data[0]['declared_base']) == 10000
    elif name == 'piece_versions':
        assert data['total'] == 1 and data['items'][0]['id'] == s.pt_protected
        row, before = data['items'][0], original['items'][0]
        assert row['status'] == 'approved' and row['review']['actor_id'] == s.uid
        if hidden:
            assert row['amount'] == row['reason'] == row['review']['reason'] == '***'
        else:
            assert row == before and Decimal(row['amount']) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', MODES)
async def test_financial_reads_with_existing_resources_and_real_configured_role(financial_reads, mode):
    s = financial_reads
    endpoints = routes(s)
    originals = {}
    # 先由管理员确认实际正常资源200且有内容；后续404都引用这些同一资源。
    for name, (path, params) in endpoints.items():
        response = await s.a.get(ROOT + path, params=params)
        assert response.status_code == 200, name
        originals[name] = response.json()
    assert originals['company_scheme_items'] and originals['company_variable_catalog']
    assert next(row for row in originals['company_schemes'] if row['id'] == s.fr_scheme)['description']
    assert originals['company_tax_policies']['items'] and originals['company_insurance_policies']
    before = await business_state(s)
    reader = await login_mode(s, mode)
    observations = []
    for name, (path, params) in endpoints.items():
        shared = name.startswith('company_')
        expected = 403 if mode == 'no_function' else 404 if mode == 'outside' and not shared and name not in (
            'wage_tasks', 'insurance_enrollments') else 200
        response = await reader.get(ROOT + path, params=params)
        observations.append({'endpoint': name, 'status': response.status_code, 'expected': expected})
        print(json.dumps(dict(proof='FINANCIAL_READ_ENDPOINT', mode=mode, endpoint=name,
            actual_resource_confirmed=True, status=response.status_code, expected=expected)))
        assert response.status_code == expected, name
        if expected != 200:
            continue
        data, hidden = response.json(), mode in ('hidden', 'wrong_context')
        if shared:
            if name == 'company_schemes':
                actual = next(row for row in data if row['id'] == s.fr_scheme)
                original = next(row for row in originals[name] if row['id'] == s.fr_scheme)
                assert actual['description'] == ('***' if hidden else original['description'])
            elif name == 'company_scheme_items':
                assert len(data) == 1 and data[0]['formula'] == ('***' if hidden else 'base_salary')
            else:
                # 统一变量/个税参数/社保政策不是个人金额，不杜撰人员过滤或显示规则。
                assert data == originals[name]
        elif mode == 'outside':
            assert data == []
        else:
            check_personal_value(s, name, data, originals[name], hidden)
    after = await business_state(s)
    print(json.dumps(dict(proof='FINANCIAL_READ_REAL_COOKIE_MATRIX', mode=mode,
        actual_resources_confirmed=True, observations=observations, business_unchanged=after == before)))
    assert after == before


@pytest.mark.asyncio
async def test_real_self_scope_filters_lists_without_hiding_existing_own_rows(financial_reads):
    s = financial_reads
    before = await business_state(s)
    company = await login_mode(s, 'company')
    picker = ROOT + '/staff-options/insurance-coverage'
    company_picker = await company.get(picker)
    assert company_picker.status_code == 200
    assert {s.eid, *s.pt_people} <= {row['id'] for row in company_picker.json()['items']}
    full_tax = await company.get(ROOT + '/payroll/tax/inputs', params={'period': '2026-11', 'page_size': 200})
    full_piece = await company.get(ROOT + '/payroll/piecework/sheets', params={'period': '2026-11', 'page_size': 100})
    assert full_tax.status_code == full_piece.status_code == 200
    assert {s.eid, s.pt_people[1]} <= {row['employee_id'] for row in full_tax.json()['items']}
    assert {s.eid, *s.pt_people[1:]} <= {row['employee_id'] for row in full_piece.json()['items']}
    own = await login_mode(s, 'self')
    own_picker = await own.get(picker)
    assert own_picker.status_code == 200 and own_picker.json()['total'] == 1
    own_option, = own_picker.json()['items']
    assert set(own_option) == {'id','name','employee_no'} and own_option['id'] == s.eid
    assert (await company.get(ROOT + '/payroll/tasks')).status_code == 401
    for path, params in [('/payroll/tax/inputs', {'period': '2026-11', 'page_size': 200}),
                         ('/payroll/piecework/sheets', {'period': '2026-11', 'page_size': 100})]:
        response = await own.get(ROOT + path, params=params)
        assert response.status_code == 200 and response.json()['total'] == 1
        assert {row['employee_id'] for row in response.json()['items']} == {s.eid}
    for path in ('/insurance/enrollments',):
        response = await own.get(ROOT + path)
        assert response.status_code == 200 and response.json()
        assert {row['employee_id'] for row in response.json()} == {s.eid}
    outside = await login_mode(s, 'outside')
    reassigned_picker = await outside.get(picker)
    assert reassigned_picker.status_code == 200 and reassigned_picker.json()['total'] == 1
    assert [row['id'] for row in reassigned_picker.json()['items']] == [s.pt_people[0]]
    for path, params in [('/payroll/tax/inputs', {'period': '2026-11'}),
                         ('/payroll/piecework/sheets', {'period': '2026-11'})]:
        response = await outside.get(ROOT + path, params=params)
        assert response.status_code == 200 and response.json()['total'] == 0 and response.json()['items'] == []
    assert (await outside.get(ROOT + '/insurance/enrollments')).json() == []
    assert await business_state(s) == before


@pytest.mark.asyncio
async def test_personal_issued_wage_uses_portal_identity_not_management_amount_visibility(financial_reads):
    s = financial_reads
    try:
        issued = await s.a.post(f'{ROOT}/payroll/details/{s.fr_detail}/payslip', json={})
        assert issued.status_code == 201
        before = await business_state(s)
        # 本人查看工资条沿原规则，不要求管理工资金额许可。
        assert (await patch_user(s.a, s.uid, {'employee_id': s.eid})).status_code == 200
        assert (await patch_role(s.a, s.rid, {'data_scope_type': 'self'})).status_code == 200
        own = await role_login(s, ['portal:access'], {})
        listed = await own.get(ROOT + '/payroll/my/payslips')
        detail = await own.get(f'{ROOT}/payroll/my/payslips/{s.fr_detail}')
        assert listed.status_code == detail.status_code == 200
        assert [row['detail_id'] for row in listed.json()] == [s.fr_detail]
        assert Decimal(detail.json()['gross_pay']) > 0 and detail.json()['items']
        assert (await own.get(f'{ROOT}/payroll/details/{s.fr_detail}')).status_code == 403
        denied = await role_login(s, ['payroll:read'], FULL)
        assert (await denied.get(ROOT + '/payroll/my/payslips')).status_code == 403
        assert (await denied.get(f'{ROOT}/payroll/my/payslips/{s.fr_detail}')).status_code == 403
        assert (await patch_user(s.a, s.uid, {'employee_id': s.pt_people[0]})).status_code == 200
        other = await role_login(s, ['portal:access'], FULL)
        assert (await other.get(ROOT + '/payroll/my/payslips')).json() == []
        assert (await other.get(f'{ROOT}/payroll/my/payslips/{s.fr_detail}')).status_code == 404
        assert await business_state(s) == before
    finally:
        async with s.factory() as db:
            await db.execute(delete(PayslipIssue).where(PayslipIssue.detail_id == s.fr_detail))
            await db.commit()

@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["none", "display", "permission", "logout"])
async def test_locked_wage_read_rechecks_login_after_wait(financial_reads, change):
    """只在独立演示库操作。检查工资取回过程中隐藏金额、收回权限及主动退出。"""
    import asyncio
    from sqlalchemy import text
    from tests.test_training_write_access import wait_for_holder

    s = financial_reads
    reader = await login_mode(s, "company")
    path = ROOT + routes(s)["wage_detail"][0]
    current = await reader.get(path)
    assert current.status_code == 200
    original = current.json()
    assert original["status"] == "locked" and Decimal(original["net_pay"]) > 0
    before = await business_state(s)
    async with s.factory() as holder:
        await holder.execute(text("LOCK TABLE payroll_detail IN ACCESS EXCLUSIVE MODE"))
        pid = await holder.scalar(text("SELECT pg_backend_pid()"))
        pending = asyncio.create_task(reader.get(path))
        try:
            await wait_for_holder(s, pid, pending)
            if change == "logout":
                assert (await reader.post(ROOT + "/auth/logout")).status_code == 200
            elif change != "none":
                fields = ({"field_visibility": {}} if change == "display" else
                          {"permission_codes": ["portal:access"], "field_visibility": {}})
                changed = await asyncio.wait_for(patch_role(s.a, s.rid, fields), timeout=15)
                assert changed.status_code == 200
            assert not pending.done()
        finally:
            await holder.rollback()
            response = await asyncio.wait_for(pending, timeout=30)
    if change != "none":
        assert (await reader.get(path)).status_code == 401
        again, logged_in = await s.login()
        assert logged_in.status_code == 200
        fresh = await again.get(path)
        if change == "permission":
            assert fresh.status_code == 403
        else:
            assert fresh.status_code == 200
            check_personal_value(s, "wage_detail", fresh.json(), original, change == "display")
    observer, logged_in = await s.login(is_admin=True)
    assert logged_in.status_code == 200
    checked = await observer.get(path)
    assert checked.status_code == 200 and checked.json() == original
    assert await business_state(s) == before
    if change == "none":
        assert response.status_code == 200 and response.json() == original
    else:
        assert response.status_code == 401
        assert "net_pay" not in response.text and "items" not in response.json()
