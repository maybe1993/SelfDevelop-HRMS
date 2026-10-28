"""接手审查的内存探针；不启动服务、不连接数据库、不访问网络。

执行：python -B docs/testing/takeover-audit/probe.py
仅复用源码中的目标函数，替换 I/O 边界；不是完整应用/真实库集成测试。
输出当前观察结果，不能作为功能回归通过报告。修复后应转为正式回归用例。
"""
from __future__ import annotations

import ast
import asyncio
import copy
import importlib.util
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]


def module(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result


def extract(relative, name, namespace):
    tree = ast.parse((ROOT / relative).read_text())
    node = copy.deepcopy(next(n for n in tree.body if getattr(n, 'name', '') == name))
    if hasattr(node, 'decorator_list'):
        node.decorator_list = []
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        # 调用时显式传入全部参数；不构造 FastAPI/数据库依赖默认值。
        node.args.defaults = [ast.Constant(value=None) for _ in node.args.defaults]
        node.args.kw_defaults = [ast.Constant(value=None) if value is not None else None
                                 for value in node.args.kw_defaults]
    unit = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), node], type_ignores=[])
    exec(compile(ast.fix_missing_locations(unit), str(ROOT / relative), 'exec'), namespace)
    return namespace[name]


class MemoryRedis:
    def __init__(self):
        self.data = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    async def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)


async def main():
    from fastapi import status
    from pydantic import BaseModel, Field
    from starlette.responses import JSONResponse

    session = module('audit_session', 'apps/api/app/core/session.py')
    security = module('audit_security', 'apps/api/app/core/security.py')
    permissions = module('audit_permissions', 'apps/api/app/services/permissions.py')
    importing = module('audit_importing', 'apps/api/app/services/attendance_import.py')
    results = []

    # A: 无 Origin、无 Cookie 的服务端 HMAC 请求，在导入处理器之前被拦。
    namespace = dict(JSONResponse=JSONResponse, status=status,
                     get_settings=lambda: NS(CORS_ORIGINS=[]),
                     SAFE_METHODS={'GET', 'HEAD', 'OPTIONS'},
                     is_same_origin=security.is_same_origin)
    guard = extract('apps/api/app/main.py', 'csrf_origin_guard', namespace)
    reached = []

    async def downstream(request):
        reached.append(True)
        return JSONResponse({'reached': True})

    request = NS(method='POST', url=NS(path='/api/v1/external/v1/attendance/import/punches'),
                 headers={'X-HRMS-Signature': 'synthetic-not-a-real-credential'}, cookies={})
    response = await guard(request, downstream)
    results.append(dict(id='S04A', observed=dict(status=response.status_code,
                        code=json.loads(response.body)['code'], handler_reached=bool(reached))))

    # B: 直接调用外部导入核心：一条有效行返回成功，但核心未调用写库边界。
    namespace = dict(BaseModel=BaseModel, Field=Field,
                     build_batch_no=importing.build_batch_no,
                     build_precheck_report=importing.build_precheck_report)
    for name in ('ErrorItem', 'PrecheckOut', 'ImportOut', 'ImportRequest'):
        extract('apps/api/app/api/attendance.py', name, namespace)
    for name in ('ErrorItem', 'PrecheckOut', 'ImportOut', 'ImportRequest'):
        namespace[name].model_rebuild(force=True, _types_namespace=namespace)
    namespace['DEFAULT_MAPPING'] = importing.FieldMapping(
        version='v1', mapping={key: key for key in ('external_id', 'employee_no', 'work_date', 'punch_minute', 'punch_type')},
        required_fields=('external_id', 'employee_no', 'work_date', 'punch_minute'))

    async def known(db):
        return {'AUDIT-ONLY': NS(id=1)}

    namespace['_known_employee_nos'] = known
    core = extract('apps/api/app/api/attendance.py', '_import_core', namespace)

    class WriteCounter:
        writes = 0

        def add(self, item):
            self.writes += 1

        async def execute(self, query):
            self.writes += 1

    db = WriteCounter()
    payload = namespace['ImportRequest'](client_batch_no='AUDIT-MEMORY', source_system='AUDIT', records=[
        dict(external_id='memory-1', employee_no='AUDIT-ONLY', work_date='2026-10-28', punch_minute='09:00', punch_type='punch_in')])
    outcome = await core(db, payload)
    results.append(dict(id='S04B', observed=dict(success_rows=outcome.success_rows, writes_in_core=db.writes)))

    # C: 两个会话同时存在，执行原 change_password 后另一个仍可读取。
    redis = MemoryRedis()
    for sid in ('memory-current', 'memory-other'):
        await session.store_session(redis, sid, {'user_id': 7, 'issued_at': datetime.now(timezone.utc).isoformat()}, 60)
    user = NS(id=7, password_hash='synthetic-hash', must_change_password=True)

    class UserDB:
        async def get(self, model, key):
            return user

        async def commit(self):
            return None

    class ApiError(Exception):
        pass

    namespace = dict(get_settings=lambda: NS(SESSION_ABSOLUTE_TTL=3600), get_redis=lambda: redis,
                     load_session=session.load_session, is_session_expired=session.is_session_expired,
                     verify_password=lambda *args: True, hash_password=lambda value: 'synthetic-new-hash',
                     invalidate_session=session.invalidate_session, User=object, ApiError=ApiError,
                     logger=NS(info=lambda *args, **kwargs: None, warning=lambda *args, **kwargs: None))
    change = extract('apps/api/app/api/auth.py', 'change_password', namespace)
    await change(NS(old_password='synthetic-old-value', new_password='synthetic-new-value'),
                 NS(cookies={'session_id': 'memory-current'}), UserDB())
    results.append(dict(id='S02', observed=dict(current_session_exists=bool(await session.load_session(redis, 'memory-current')),
                        other_session_exists=bool(await session.load_session(redis, 'memory-other')))))

    # D: 服务端主体解析忽略会话里带的“必须改密”状态，仍给出业务权限。
    principal_payload = dict(user_id=7, username='audit', employee_id=1,
                             permission_codes=['payroll:read'], role_codes=[], is_super=False,
                             scopes={'dept_custom': [1]}, issued_at=datetime.now(timezone.utc).isoformat(),
                             must_change_password=True)
    await session.store_session(redis, 'memory-forced-change', principal_payload, 60)
    namespace = dict(get_settings=lambda: NS(SESSION_ABSOLUTE_TTL=3600), get_redis=lambda: redis,
                     load_session=session.load_session, is_session_expired=session.is_session_expired,
                     Principal=permissions.Principal, Unauthenticated=RuntimeError)
    principal_fn = extract('apps/api/app/api/deps.py', 'get_current_principal', namespace)
    principal = await principal_fn(NS(cookies={'session_id': 'memory-forced-change'}))
    results.append(dict(id='S03', observed=dict(business_permission_granted=principal.has_permission('payroll:read'))))

    # E: 有 payroll:read 但只可见部门 1 的主体，详情处理器仍返回部门 2 员工。
    class Query:
        def where(self, *args):
            return self

        def order_by(self, *args):
            return self

    detail = NS(id=9, employee_id=22, period='2026-10', status='draft',
                gross_pay=Decimal('1'), si_employee=Decimal('0'), hf_employee=Decimal('0'),
                tax=Decimal('0'), net_pay=Decimal('1'))
    employee = NS(id=22, department_id=2, name='synthetic-employee')
    DetailModel, EmployeeModel = object(), object()
    item_model = NS(detail_id=0, id=0)

    class DetailDB:
        async def get(self, model, key):
            return detail if model is DetailModel else employee

        async def execute(self, query):
            return NS(scalars=lambda: NS(all=lambda: []))

    namespace = dict(PayrollDetail=DetailModel, Employee=EmployeeModel, PayrollDetailItem=item_model,
                     PayrollAdjustment=item_model, select=lambda *args: Query(),
                     net_after_adjustments=lambda value, adjustments: value + sum(adjustments),
                     Forbidden=RuntimeError, NotFound=RuntimeError)
    get_detail = extract('apps/api/app/api/payroll.py', 'get_detail', namespace)
    outcome = await get_detail(9, DetailDB(), principal)
    results.append(dict(id='S01', observed=dict(allowed_departments=[1], returned_employee_department=employee.department_id,
                        payroll_detail_returned=outcome['employee_id'] == 22)))

    # F: 多来源白名单仍解析到同一个秘密，不输出秘密值。
    secret_for = extract('apps/api/app/api/attendance.py', '_secret_for', {})
    settings = NS(ATTENDANCE_IMPORT_CLIENT_IDS=['audit-a', 'audit-b'], ATTENDANCE_IMPORT_SHARED_SECRET='synthetic-memory-only')
    results.append(dict(id='S05', observed=dict(two_clients_resolve_same_key=secret_for(settings, 'audit-a') == secret_for(settings, 'audit-b'))))

    print(json.dumps(dict(mode='in_memory_extracted_functions_not_full_application', findings=results), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
