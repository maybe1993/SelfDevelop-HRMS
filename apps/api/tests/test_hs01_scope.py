from tests.rbac_client import patch_role
"""员工/薪资范围：真实 PostgreSQL 上的合成资料，用例结束回滚。

只允许隔离数据库；完整应用路由验证，不读取现有业务资料。
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import secrets
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_principal
from app.core import cache
from app.core.config import get_settings
from app.core.db import get_session
from app.core.security import hash_password
from app.main import app
from app.models.hr import Contract, SalaryProfile
from app.models.payroll import PayrollDetail, PayrollTask, PayslipIssue, SalaryItem, SalaryScheme
from app.models.system import Department, Employee, Permission, Role, RolePermission, User, UserRole
from app.services.payroll_state import idempotency_key
from app.services.permissions import Principal

PERMISSIONS = frozenset({'employee:read', 'employee:write', 'salary:write', 'payroll:read',
                         'payroll:calculate', 'payroll:lock', 'payroll:adjust', 'payroll:issue_payslip'})


@pytest_asyncio.fixture
async def sample(monkeypatch, request):
    from redis.asyncio import Redis
    from sqlalchemy.engine import make_url
    settings = get_settings()
    assert make_url(settings.DATABASE_URL).database.startswith(('isolated', 'hs01_')), '只能在隔离测试库执行'
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    connection = await engine.connect()
    transaction = await connection.begin()
    db = AsyncSession(bind=connection, expire_on_commit=False, join_transaction_mode='create_savepoint')
    redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    monkeypatch.setattr(cache, '_client', redis)
    old_overrides = dict(app.dependency_overrides)
    prefix = 'HS01-' + secrets.token_hex(5)
    departments = [Department(code=prefix+'-A', name='演示甲部', level=1, status='active'),
                   Department(code=prefix+'-B', name='演示乙部', level=1, status='active')]
    db.add_all(departments); await db.flush()
    child = Department(code=prefix+'-A1', name='演示甲部下级', parent_id=departments[0].id, level=2, status='active')
    db.add(child); await db.flush()
    depts = [departments[0].id, departments[0].id, child.id, departments[1].id, None]
    people = [Employee(employee_no=prefix+f'-{i}', name=f'隔离员工{i}', department_id=dept,
                       hire_date=datetime(2025, 1, 1, tzinfo=timezone.utc), status='active') for i, dept in enumerate(depts)]
    db.add_all(people); await db.flush()
    scheme = SalaryScheme(code=prefix, name='隔离月薪方案', version='v1', status='published', effective_from=date(2025, 1, 1))
    db.add(scheme); await db.flush()
    db.add(SalaryItem(scheme_id=scheme.id, code='BASE', name='基本工资', formula='base_salary', item_type='income', calc_order=1))
    contracts = []
    for i, emp in enumerate(people):
        c = Contract(employee_id=emp.id, contract_no=prefix+f'-C{i}', start_date=date(2025, 1, 1),
                     end_date=date.today()+timedelta(days=15), contract_type='fixed_term', terminated=False)
        contracts.append(c); db.add(c)
        db.add(SalaryProfile(employee_id=emp.id, effective_from=date(2025, 1, 1), monthly_salary=Decimal('10000'), status='active'))
    tasks, details = [], []
    # 范围检查的历史工资没有计税依据。完整算薪正例可从没有历史工资的员工开始。
    history = [('01', [0, 1, 2, 3, 4]), ('02', [0, 1]), ('03', [3])]
    if getattr(request, 'param', None) == 'no_history':
        history = []
    for month, indices in history:
        t = PayrollTask(period='2026-'+month, scheme_id=scheme.id, status='locked', rule_version='v1',
                        idempotency_key=idempotency_key(scheme.id, '2026-'+month, 'v1'),
                        created_by=people[0].id, employee_count=len(indices),
                        total_net=sum(Decimal((i+1)*10) for i in indices), total_tax=sum(Decimal(i+1) for i in indices))
        db.add(t); await db.flush(); tasks.append(t)
        for i in indices:
            d = PayrollDetail(task_id=t.id, employee_id=people[i].id, period=t.period, status='locked',
                              gross_pay=Decimal('100'), taxable_income=Decimal('80'),
                              net_pay=Decimal((i+1)*10), tax=Decimal(i+1))
            db.add(d); await db.flush(); details.append(d)
    await db.flush()

    # 旧范围用例也明确准备新要求的个税资料；不能为兼容测试恢复“缺资料默认零税”。
    from tests.payroll_tax_fixtures import seed_tax_configuration
    await seed_tax_configuration(db,[e.id for e in people],periods=[f'2026-{m:02}' for m in range(1,13)])

    async def session():
        yield db

    app.dependency_overrides[get_session] = session
    from app.services.field_visibility import legacy_policy, policy_pairs
    # 这份人员范围样本代表迁移前的旧角色；新建默认隐藏另用正常登录核对。
    current = Principal(1, 'isolated', people[0].id, PERMISSIONS, scopes=(('dept', frozenset()),),
                        field_visibility=policy_pairs(legacy_policy(PERMISSIONS)))
    app.dependency_overrides[get_current_principal] = lambda: current
    client = AsyncClient(transport=ASGITransport(app=app), base_url='https://scope.test', headers={'Origin': 'https://scope.test'})
    from tests.trusted_attendance_client import install_trusted_attendance_requests, register_trusted_override
    install_trusted_attendance_requests(client, monkeypatch)
    register_trusted_override(client, app.dependency_overrides[get_current_principal])

    def set_scope(scope, custom=(), own=True, superuser=False, permissions=PERMISSIONS, actor_id=1):
        nonlocal current
        current = Principal(actor_id, 'isolated', people[0].id if own else None, permissions,
                            is_super=superuser, scopes=((scope, frozenset(custom)),) if scope else (),
                            field_visibility=policy_pairs(legacy_policy(permissions, is_super=superuser)))

    data = SimpleNamespace(db=db, client=client, people=people, tasks=tasks, details=details,
                           scheme=scheme, contracts=contracts, departments=departments, child=child,
                           set_scope=set_scope, prefix=prefix, redis=redis, session_ids=[])
    try:
        yield data
    finally:
        for sid in getattr(data, 'session_ids', []):
            await redis.delete('session:'+sid, 'csrf:'+sid)
        await client.aclose()
        app.dependency_overrides.clear(); app.dependency_overrides.update(old_overrides)
        await db.close()
        if transaction.is_active: await transaction.rollback()
        await connection.close(); await engine.dispose(); await redis.aclose()


MATRIX = [('self', [0]), ('dept', [0, 1]), ('dept_and_children', [0, 1, 2]),
          ('dept_custom', [0, 3]), ('company', [0, 1, 2, 3, 4])]


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices', MATRIX)
async def test_employee_and_payroll_detail_matrix(sample, scope, indices):
    s = sample
    s.set_scope(scope, [s.departments[1].id] if scope == 'dept_custom' else [])
    for i, emp in enumerate(s.people):
        for path in [f'/api/v1/employees/{emp.id}', f'/api/v1/hr/employees/{emp.id}',
                     f'/api/v1/payroll/details/{s.details[i].id}']:
            r = await s.client.get(path)
            assert r.status_code == (200 if i in indices else 404), (path, scope, r.status_code)


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices', MATRIX)
async def test_lists_counts_and_contract_alerts_share_scope(sample, scope, indices):
    s = sample; s.set_scope(scope, [s.departments[1].id] if scope == 'dept_custom' else [])
    expected = {s.people[i].id for i in indices}
    for path in ['/api/v1/employees', '/api/v1/hr/roster', '/api/v1/hr/contracts']:
        response = await s.client.get(path, params={'page': 1, 'page_size': 100})
        assert response.status_code == 200
        result = response.json()
        assert result['total'] == len(expected), path
        got = {row['employee_id'] if 'employee_id' in row else row['id'] for row in result['items']}
        assert got == expected, path
    alerts = await s.client.get('/api/v1/hr/contracts/expiring')
    assert alerts.status_code == 200
    assert {r['employee_id'] for r in alerts.json()} == expected


@pytest.mark.asyncio
async def test_pagination_keyword_and_department_do_not_expand_scope(sample):
    s=sample; s.set_scope('dept')
    for path in ['/api/v1/employees', '/api/v1/hr/roster']:
        r=await s.client.get(path,params={'page':1,'page_size':1})
        assert r.json()['total']==2 and len(r.json()['items'])==1
        for params in [{'keyword':s.people[3].employee_no},{'department_id':s.departments[1].id}]:
            r=await s.client.get(path,params=params)
            assert r.json()=={'total':0,'items':[]}


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices', MATRIX)
async def test_task_totals_only_include_visible_people(sample,scope,indices):
    s=sample;s.set_scope(scope,[s.departments[1].id] if scope=='dept_custom' else [])
    r=await s.client.get('/api/v1/payroll/tasks');assert r.status_code==200
    rows={row['id']:row for row in r.json()}
    mixed=rows[s.tasks[0].id]
    assert mixed['employee_count']==len(indices)
    assert Decimal(mixed['total_net'])==sum(Decimal((i+1)*10) for i in indices)
    assert Decimal(mixed['total_tax'])==sum(Decimal(i+1) for i in indices)
    assert (s.tasks[2].id in rows)==(3 in indices)


@pytest.mark.asyncio
@pytest.mark.parametrize('action', ['profile','salary','lifecycle','contract_create','contract_update','contract_renew','contract_terminate','adjustment','payslip','lock','batch_issue','create_employee','transfer_out','calculate'])
async def test_outside_writes_are_rejected_before_any_change(sample,action):
    s=sample;s.set_scope('dept');foreign=s.people[3];contract=s.contracts[3];detail=s.details[3]
    jobs={
        'profile':('PUT',f'/hr/employees/{foreign.id}/profile',{'phone':'synthetic'}),
        'salary':('PUT',f'/hr/employees/{foreign.id}/salary-profile',{'effective_from':'2026-01-01','monthly_salary':1}),
        'lifecycle':('POST',f'/hr/employees/{foreign.id}/lifecycle',{'action':'transfer','effective_date':'2026-10-28','department_id':s.departments[0].id}),
        'contract_create':('POST',f'/hr/contracts?employee_id={foreign.id}',{'contract_no':s.prefix+'-new','start_date':'2027-01-01'}),
        'contract_update':('PUT',f'/hr/contracts/{contract.id}',{'remark':'synthetic'}),
        'contract_renew':('POST',f'/hr/contracts/{contract.id}/renew',{'start_date':'2027-01-01','end_date':'2028-12-31'}),
        'contract_terminate':('POST',f'/hr/contracts/{contract.id}/terminate',{}),
        'adjustment':('POST',f'/payroll/details/{detail.id}/adjustments',{'adjust_type':'supplement','amount':'1.00','reason':'synthetic'}),
        'payslip':('POST',f'/payroll/details/{detail.id}/payslip',{}),
        'lock':('POST',f'/payroll/tasks/{s.tasks[0].id}/lock',{}),
        'batch_issue':('POST',f'/payroll/tasks/{s.tasks[0].id}/issue-payslips',{}),
        'create_employee':('POST','/hr/employees',{'employee_no':s.prefix+'-new','name':'隔离新员工','hire_date':'2026-01-01','department_id':s.departments[1].id}),
        'transfer_out':('POST',f'/hr/employees/{s.people[0].id}/lifecycle',{'action':'transfer','effective_date':'2026-10-28','department_id':s.departments[1].id}),
        'calculate':('POST','/payroll/calculate',{'period':'2026-04','scheme_id':s.scheme.id,'employee_ids':[s.people[0].id,foreign.id]}),
    }
    before=[(await s.db.execute(select(func.count(model.id)))).scalar_one() for model in [Employee,Contract,SalaryProfile,PayrollTask,PayslipIssue]]
    method,path,body=jobs[action];r=await s.client.request(method,'/api/v1'+path,json=body)
    assert r.status_code==404,(action,r.status_code)
    if action == 'calculate':
        assert r.json()['message'] == '员工不存在或无权处理本次试算'
    after=[(await s.db.execute(select(func.count(model.id)))).scalar_one() for model in [Employee,Contract,SalaryProfile,PayrollTask,PayslipIssue]]
    assert before==after,action
    await s.db.refresh(s.people[0]);await s.db.refresh(foreign);await s.db.refresh(contract)
    assert s.people[0].department_id==s.departments[0].id
    assert foreign.department_id==s.departments[1].id and not contract.terminated


@pytest.mark.asyncio
async def test_all_visible_batch_is_allowed_and_idempotent(sample):
    s=sample;s.set_scope('dept')
    for _ in range(2):
        response=await s.client.post(f'/api/v1/payroll/tasks/{s.tasks[1].id}/issue-payslips',json={})
        assert response.status_code==200
    assert (await s.db.execute(select(func.count(PayslipIssue.id)))).scalar_one()==2
    response=await s.client.post(f'/api/v1/payroll/tasks/{s.tasks[1].id}/lock',json={})
    assert response.status_code==200


@pytest.mark.asyncio
async def test_missing_and_invisible_details_look_identical(sample):
    s=sample;s.set_scope('self')
    for existing,absent in [(f'/hr/employees/{s.people[3].id}','/hr/employees/2147483647'),
                            (f'/payroll/details/{s.details[3].id}','/payroll/details/2147483647')]:
        a=await s.client.get('/api/v1'+existing);b=await s.client.get('/api/v1'+absent)
        assert a.status_code==b.status_code==404
        assert (a.json()['code'],a.json()['message'])==(b.json()['code'],b.json()['message'])


@pytest.mark.asyncio
async def test_unlinked_without_scope_has_no_records_or_totals(sample):
    s=sample;s.set_scope('',own=False)
    assert (await s.client.get('/api/v1/employees')).json()=={'total':0,'items':[]}
    assert (await s.client.get('/api/v1/payroll/tasks')).json()==[]
    r=await s.client.get(f'/api/v1/hr/employees/{s.people[0].id}');assert r.status_code==404


@pytest.mark.asyncio
async def test_function_permission_is_required_even_with_company_scope(sample):
    s=sample;s.set_scope('company',permissions=frozenset())
    for path in ['/api/v1/employees','/api/v1/hr/roster','/api/v1/payroll/tasks',f'/api/v1/payroll/details/{s.details[0].id}']:
        assert (await s.client.get(path)).status_code==403


@pytest.mark.asyncio
async def test_superuser_can_read_employees_without_departments(sample):
    s=sample;s.set_scope('',own=False,superuser=True)
    assert (await s.client.get(f'/api/v1/hr/employees/{s.people[4].id}')).status_code==200
    assert len((await s.client.get('/api/v1/payroll/tasks')).json())==3


@pytest.mark.asyncio
@pytest.mark.parametrize('scope', ['dept', 'dept_custom', 'multi', 'disabled'])
async def test_real_login_uses_role_setting_and_ignores_stale_legacy_rule(sample, scope):
    from app.models.system import DataScopeRule
    s=sample
    role=Role(code=s.prefix+'-role',name='隔离部门角色',data_scope_type='dept_custom' if scope in ('dept_custom','multi') else 'dept',status='disabled' if scope=='disabled' else 'active')
    s.db.add(role);await s.db.flush()
    perm=Permission(code=s.prefix+'-unused',name='隔离权限',module='test')
    # 只按应用已登记权限授予，使用本事务的真实权限行。
    s.db.add(perm)
    actual=(await s.db.execute(select(Permission).where(Permission.code=='employee:read'))).scalar_one_or_none()
    if actual is None:
        actual=Permission(code='employee:read',name='查看员工',module='employee');s.db.add(actual);await s.db.flush()
    s.db.add(RolePermission(role_id=role.id,permission_id=actual.id))
    # 历史 company 规则不应覆盖页面上已经收窄到 dept 的选择。
    s.db.add(DataScopeRule(role_id=role.id,scope_type='company'))
    if scope in ('dept_custom','multi'):
        s.db.add(DataScopeRule(role_id=role.id,scope_type='dept_custom',target_department_id=s.departments[1].id))
    password=secrets.token_urlsafe(24)
    user=User(username=s.prefix,password_hash=hash_password(password),employee_id=s.people[0].id,status='active',must_change_password=False)
    s.db.add(user);await s.db.flush();s.db.add(UserRole(user_id=user.id,role_id=role.id));await s.db.flush()
    if scope == 'multi':
        extra=Role(code=s.prefix+'-extra',name='隔离部门追加角色',data_scope_type='dept',status='active')
        s.db.add(extra);await s.db.flush();s.db.add(UserRole(user_id=user.id,role_id=extra.id));await s.db.flush()
    app.dependency_overrides.pop(get_current_principal)
    r=await s.client.post('/api/v1/auth/login',json={'username':user.username,'password':password});assert r.status_code==200
    s.session_ids=[s.client.cookies.get('session_id')]
    result=await s.client.get('/api/v1/employees',params={'page_size':100})
    if scope == 'disabled':
        assert result.status_code==403
        return
    assert result.status_code==200
    expected={'dept':[0,1], 'dept_custom':[0,3], 'multi':[0,1,3]}[scope]
    assert {row['id'] for row in result.json()['items']}=={s.people[i].id for i in expected}
    # 角色更新必须撤销已经建立的真实会话。
    s.set_scope('company',superuser=True)
    app.dependency_overrides[get_current_principal] = lambda: Principal(1,'test-admin',None,frozenset(),is_super=True)
    s.client.headers['X-CSRF-Token']=s.client.cookies.get('csrf_token')
    changed=await patch_role(s.client, role.id, {'data_scope_type':'self'})
    assert changed.status_code==200,changed.text
    app.dependency_overrides.pop(get_current_principal)
    assert (await s.client.get('/api/v1/employees')).status_code==401


@pytest.mark.asyncio
async def test_custom_role_selection_roundtrip_and_invalid_change_is_atomic(sample):
    from app.models.system import DataScopeRule
    s=sample;s.set_scope('company',superuser=True)
    body={'code':'hs01_'+secrets.token_hex(6),'name':'隔离指定部门角色','data_scope_type':'dept_custom',
          'department_ids':[s.departments[1].id,s.departments[1].id]}
    r=await s.client.post('/api/v1/rbac/roles',json=body);assert r.status_code==201,r.text
    role_id=r.json()['id']
    r=await s.client.get('/api/v1/rbac/roles')
    row=next(item for item in r.json() if item['id']==role_id)
    assert row['department_ids']==[s.departments[1].id]
    for departments in [[],[2147483647]]:
        r=await patch_role(s.client, role_id, {'department_ids':departments,'name':'不应保存'})
        assert r.status_code==404
        await s.db.refresh(role:=await s.db.get(Role,role_id));assert role.name==body['name']
        assert list((await s.db.execute(select(DataScopeRule.target_department_id).where(DataScopeRule.role_id==role_id))).scalars())==[s.departments[1].id]
    r=await patch_role(s.client, role_id, {'department_ids':[s.departments[0].id]})
    assert r.status_code==200
    r=await s.client.get('/api/v1/rbac/roles')
    assert next(item for item in r.json() if item['id']==role_id)['department_ids']==[s.departments[0].id]


@pytest.mark.asyncio
async def test_allowed_profile_and_contract_writes_still_work(sample,monkeypatch):
    # 本样本覆盖身份依赖，只核对部门范围；合同真实登录和等待收权
    # 由 test_contract_waiting_access 的独立 accounts 夹具验证。
    import app.api.hr as hr_api
    async def trusted_scope_identity(*args,**kwargs):return None
    monkeypatch.setattr(hr_api,'current_login',trusted_scope_identity)
    from app.models.contract_effect import ContractManualChange
    s=sample
    operator=User(username=s.prefix+'-contract',password_hash='!',employee_id=s.people[0].id,status='active')
    s.db.add(operator)
    await s.db.flush()
    s.set_scope('dept', actor_id=operator.id)
    r=await s.client.put(f'/api/v1/hr/employees/{s.people[1].id}/profile',json={'phone':'13800000000'})
    assert r.status_code==200,r.text
    r=await s.client.put(f'/api/v1/hr/contracts/{s.contracts[1].id}',json={'remark':'隔离维护测试'})
    assert r.status_code==200,r.text
    await s.db.refresh(s.contracts[1]);assert s.contracts[1].remark=='隔离维护测试'
    assert (await s.db.scalars(select(ContractManualChange.operator_id).where(
        ContractManualChange.contract_id == s.contracts[1].id))).one() == operator.id


@pytest.mark.asyncio
async def test_calculate_cannot_reuse_foreign_task_or_default_to_all(sample):
    s=sample;s.set_scope('dept')
    before=(await s.db.execute(select(func.count(PayrollTask.id)))).scalar_one()
    for body,message in [({'period':'2026-01','scheme_id':s.scheme.id,'employee_ids':[s.people[0].id]},'算薪任务不存在或无权处理'),
                         ({'period':'2026-04','scheme_id':s.scheme.id},'员工不存在或无权处理本次试算'),
                         ({'period':'2026-04','scheme_id':s.scheme.id,'employee_ids':[]},'请选择需要试算的员工')]:
        r=await s.client.post('/api/v1/payroll/calculate',json=body)
        assert r.status_code==404 and r.json()['message']==message,r.text
    assert (await s.db.execute(select(func.count(PayrollTask.id)))).scalar_one()==before


def test_role_scope_union_and_disabled_roles():
    from app.services.permissions import scopes_for_roles
    def role(i,scope,status='active'):
        return SimpleNamespace(id=i,data_scope_type=scope,status=status)
    rules=[SimpleNamespace(role_id=2,scope_type='dept_custom',target_department_id=23),
           SimpleNamespace(role_id=3,scope_type='company',target_department_id=None)]
    assert scopes_for_roles([role(1,'self'),role(2,'dept_custom'),role(3,'company','disabled'),role(4,'dept')],rules)=={
        'self':[],'dept_custom':[23],'dept':[]}


@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices', MATRIX)
async def test_adjusted_task_total_keeps_only_current_visible_people(sample, scope, indices):
    from app.models.payroll import PayrollAdjustment
    s = sample
    for i, row in enumerate(s.details[:5]):
        for diff in (i + 2, -1):
            s.db.add(PayrollAdjustment(detail_id=row.id, amount=Decimal(diff), reason='演示调整',
                                       adjust_type='supplement' if diff > 0 else 'reversal'))
    await s.db.flush()
    s.set_scope(scope, [s.departments[1].id] if scope == 'dept_custom' else [])
    response = await s.client.get('/api/v1/payroll/tasks')
    assert response.status_code == 200
    mixed = next(row for row in response.json() if row['id'] == s.tasks[0].id)
    assert mixed['employee_count'] == len(indices)
    assert Decimal(mixed['total_net']) == sum(Decimal((i + 1) * 11) for i in indices)
    assert Decimal(mixed['total_tax']) == sum(Decimal(i + 1) for i in indices)
    assert s.tasks[0].total_net == 150
