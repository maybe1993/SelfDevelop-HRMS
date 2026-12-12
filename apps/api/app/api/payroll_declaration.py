"""按本月实际锁定版本提供申报核对资料，不向外部机构发送。"""
import hashlib
import hmac
import json
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.core.config import get_settings
from app.core.login_access import current_login
from app.models.payroll import PayrollDetail, PayrollTask
from app.models.payroll_declaration import PayrollDeclarationExport as Export
from app.models.system import Department, Employee
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.payroll_current_detail import current_payroll_detail
from app.services.payroll_state import TASK_LOCKED, DETAIL_LOCKED, DETAIL_ADJUSTED
from app.services.payroll_tax_settlement import BALANCES
from app.services.secondment import split_payroll_predicate
from app.services.text_workbook import make_text_workbook

router = APIRouter(prefix='/api/v1/payroll/declarations', tags=['payroll-declarations'])
Kind = Literal['tax', 'insurance']
Period = Annotated[str, Path(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')]
TITLES = {'tax': '个税申报核对', 'insurance': '社保申报核对'}
COLUMNS = {
    'tax': ['本期收入', '本期免税收入', '本期专项扣除', '本期专项附加扣除', '本期其他扣除', '本期预扣个税'],
    'insurance': ['社保申报基数', '个人社保', '单位社保', '公积金申报基数', '个人公积金', '单位公积金'],
}
PRIVATE = {'Cache-Control': 'private, no-store'}


class Confirm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    token: str = Field(pattern='^[a-f0-9]{64}$')


def authorize(principal, kind):
    if kind == 'tax':
        permissions = ('payroll:read', 'payroll:tax_export')
        field, context = 'payroll:view_amount', 'payroll'
    else:
        permissions = ('insurance:read', 'insurance:declaration_export')
        field, context = 'insurance:view_base', 'insurance'
    for code in permissions:
        if not principal.has_permission(code):
            raise Forbidden(code)
    require_visible(principal, field, context)


def amount(value):
    if value is None or isinstance(value, (bool, float)):
        raise ValueError()
    number = Decimal(value)
    if not number.is_finite() or number < 0 or number != number.quantize(Decimal('0.0001')):
        raise ValueError()
    return number


def figures(row, kind, period):
    try:
        data = row.saved
        if data['version'] != 1 or data['period'] != period:
            raise ValueError()
        if kind == 'tax':
            if data['employee_id'] != row.employee_id or amount(data['month_tax']) != row.tax:
                raise ValueError()
            # 只使用锁定时的两份累计金额，避免取到后续月的台账。
            values = [amount(data['after'][k]) - amount(data['opening'][k]) for k in BALANCES]
            if any(v < 0 for v in values) or values[-1] != row.tax:
                raise ValueError()
            return values
        values = [amount(data['amounts'][k]) for k in
                  ('si_base', 'si_employee', 'si_employer', 'hf_base', 'hf_employee', 'hf_employer')]
        if values[1] != row.si_employee or values[4] != row.hf_employee:
            raise ValueError()
        return values
    except (KeyError, TypeError, ValueError, ArithmeticError):
        raise ApiError('DECLARATION_BASIS_MISSING',
                       f'工号 {row.employee_no} 的已锁定{TITLES[kind]}资料不完整或金额不符，请核对原工资。', 409) from None


async def selection(db, principal, kind, period):
    authorize(principal, kind)
    access = await employee_access(db, principal)
    scope = '全公司已锁定工资'
    d = PayrollDetail
    cols = ((d.tax, d.tax_snapshot.label('saved')) if kind == 'tax'
            else (d.si_employee, d.hf_employee, d.insurance_basis.label('saved')))
    query = (select(d.id, d.employee_id, d.task_id, Employee.employee_no, Employee.name,
                    Employee.department_id, Department.name.label('department_name'), *cols)
             .join(Employee, Employee.id == d.employee_id).join(PayrollTask, PayrollTask.id == d.task_id)
             .outerjoin(Department, Department.id == Employee.department_id)
             .where(current_payroll_detail(), d.period == period, PayrollTask.period == period,
                    PayrollTask.status == TASK_LOCKED, d.status.in_([DETAIL_LOCKED, DETAIL_ADJUSTED]))
             .order_by(d.employee_id, d.id))
    if not access.unrestricted:
        # 员工可查看本人工资条，不代表本人属于其负责申报的部门。
        query = query.where(Employee.department_id.in_(access.departments), ~split_payroll_predicate())
    rows = (await db.execute(query)).all()
    if not access.unrestricted:
        included = {r.department_id: r.department_name for r in rows}
        names = '、'.join(included[key] for key in sorted(included))
        label = names if 0 < len(names) <= 90 else f'负责范围内的 {len(included)} 个部门'
        scope = f'{label}的已锁定工资（不含借调分段工资）' if included else '负责部门内的已锁定工资（不含借调分段工资）'
    if len({r.employee_id for r in rows}) != len(rows):
        raise ApiError('DECLARATION_DUPLICATE', '有员工在多批工资中同时锁定，请核对后再导出，避免重复申报。', 409)
    values = [[period, scope, len(rows), r.employee_no, r.name, *figures(r, kind, period),
               r.department_name or '未设置部门'] for r in rows]
    detail_ids = [r.id for r in rows]
    source = json.dumps([kind, period, principal.user_id, scope, detail_ids, [r.department_id for r in rows], values],
                        ensure_ascii=False, default=str, separators=(',', ':')).encode()
    token = hmac.new(get_settings().SECRET_KEY.encode(), source, hashlib.sha256).hexdigest()
    return rows, values, scope, token


@router.get('/{kind}/{period}')
async def preview(kind: Kind, period: Period, db: DbSession, principal: CurrentPrincipal, response: Response):
    rows, _, scope, token = await selection(db, principal, kind, period)
    # 重新锁定后旧明细仍是当次导出的凭据。只向现在仍能查看整笔人员范围的操作人展示记录。
    visible = select(PayrollDetail.id).where(
        PayrollDetail.period == period, PayrollDetail.employee_id.in_([row.employee_id for row in rows]),
        PayrollDetail.status.in_([DETAIL_LOCKED, DETAIL_ADJUSTED]))
    if not (await employee_access(db, principal)).unrestricted:
        visible = visible.where(~split_payroll_predicate())
    ids = set((await db.scalars(visible)).all())
    items = []
    records = select(Export).where(Export.created_by == principal.user_id, Export.kind == kind,
                                  Export.period == period).order_by(Export.id.desc())
    async for record in await db.stream_scalars(records.execution_options(yield_per=20)):
        if record.detail_ids and ids.issuperset(record.detail_ids):
            items.append(dict(id=record.id, operator=record.operator, created_at=record.created_at.isoformat(),
                              employee_count=record.employee_count, scope=record.scope))
            if len(items) == 20:
                break
    response.headers.update(PRIVATE)
    return dict(kind=kind, period=period, scope=scope, employee_count=len(rows), token=token, items=items)


def confirm(token, expected):
    if not hmac.compare_digest(token, expected):
        raise ApiError('DECLARATION_CHANGED', '工资资料或人员范围有变化，请重新核对导出人数。', 409)


@router.post('/{kind}/{period}')
async def download(kind: Kind, period: Period, body: Confirm, request: Request, db: DbSession,
                   principal: CurrentPrincipal):
    rows, values, scope, token = await selection(db, principal, kind, period)
    confirm(body.token, token)
    if not rows:
        raise ApiError('DECLARATION_EMPTY', '这个月在您负责的范围内没有已锁定的工资。', 409)
    headings = ['工资月份', '导出范围', '导出人数', '工号', '姓名', *COLUMNS[kind], '所在部门']
    content = await run_in_threadpool(make_text_workbook, TITLES[kind], headings, values)
    # 先生成文件，之后再按现有算薪顺序锁住员工、批次和账号，核对期间发生的重算和调动。
    ids = {r.employee_id for r in rows}
    if principal.employee_id:
        ids.add(principal.employee_id)
    await lock_employees(db, ids, no_key=True)
    await db.execute(select(PayrollTask.id).where(PayrollTask.id.in_({r.task_id for r in rows}))
                     .order_by(PayrollTask.id).with_for_update())
    _, user = await current_login(request, db, lock=True)
    if user.id != principal.user_id:
        raise Forbidden('payroll:tax_export' if kind == 'tax' else 'insurance:declaration_export')
    confirm(token, (await selection(db, principal, kind, period))[3])
    db.add(Export(kind=kind, period=period, created_by=user.id, operator=user.display_name or user.username,
                  scope=scope, employee_count=len(rows), detail_ids=[r.id for r in rows],
                  file_sha256=hashlib.sha256(content).hexdigest()))
    await db.flush()
    await current_login(request, db, lock=True)
    await db.commit()
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={**PRIVATE, 'Content-Disposition': f'attachment; filename="{kind}-{period}.xlsx"'})
