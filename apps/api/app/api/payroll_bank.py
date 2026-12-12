"""薪资专员维护收款资料，并按导出当天的有效账号制作银行代发文件。"""
import re

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import func, insert, select
from sqlalchemy.exc import DBAPIError
from starlette.concurrency import run_in_threadpool

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.api.payroll import _accessible_task
from app.core.config import get_settings
from app.core.login_access import current_login
from app.models.payroll import PayrollAdjustment, PayrollDetail, PayrollTask
from app.models.payroll_bank import PayrollBankAccount, PayrollBankExport, PayrollBankExportLine
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.payroll_state import TASK_LOCKED, net_after_adjustments
from app.services.text_workbook import make_text_workbook

MANAGE = 'payroll:bank_account_manage'
EXPORT = 'payroll:bank_export'
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class PrivateBankRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                response = await handler(request)
            except DBAPIError:
                # 不向日志或页面传递可能含有收款资料的数据库参数。
                raise ApiError('BANK_DATA_UNAVAILABLE', '暂时无法读取或保存收款资料，请联系系统管理员。', 503) from None
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        return guarded


router = APIRouter(prefix='/api/v1/payroll', tags=['payroll-bank'], route_class=PrivateBankRoute)


class AccountInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    holder: str = Field(min_length=1, max_length=120)
    account: SecretStr
    expected_version_id: int | None = Field(gt=0)

    @field_validator('holder')
    @classmethod
    def valid_holder(cls, value):
        if not value.strip() or not value.strip().isprintable():
            raise ValueError('请填写收款户名')
        return value.strip()

    @field_validator('account')
    @classmethod
    def valid_number(cls, value):
        if not re.fullmatch('[0-9]{6,34}', value.get_secret_value()):
            raise ValueError('请填写完整的数字收款账号')
        return value


def bank_key():
    key = get_settings().PAYROLL_BANK_KEY
    if key is None:
        raise ApiError('BANK_KEY_REQUIRED', '收款资料保管尚未设置，请联系系统管理员。', 503)
    return key.get_secret_value()


async def check_storage_key(db, key):
    # 验证已有账号可以用本次密钥读取，避免配置误改后把新账号以另一把密钥写入。
    A = PayrollBankAccount
    probe = (select(func.length(func.pgp_sym_decrypt(A.encrypted_number, key)))
             .order_by(A.id).limit(1))
    if await db.scalar(probe) is None:
        # 首次登记不同员工也须使用同一把密钥。等先登记的事务结束后再看一次。
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtext('hrms:initial-payroll-bank-key'))))
        await db.scalar(probe)


def authorize(principal, permission):
    for code in ('payroll:read', permission):
        if not principal.has_permission(code):
            raise Forbidden(code)
    require_visible(principal, 'employee:view_bank', 'payroll')
    if permission == EXPORT:
        require_visible(principal, 'payroll:view_amount', 'payroll')


async def protect_employees(db, principal, ids):
    # 与工资调整和人员变动采用同一加锁顺序，同时固定操作人的当前部门。
    scope_ids = set(ids)
    if principal.employee_id is not None:
        scope_ids.add(principal.employee_id)
    return await lock_employees(db, scope_ids, no_key=True)


async def latest_account(db, employee_id):
    return await db.scalar(select(PayrollBankAccount).where(PayrollBankAccount.employee_id == employee_id)
                           .order_by(PayrollBankAccount.id.desc()).limit(1))


def account_view(account):
    if account is None:
        return None
    return dict(version_id=account.id, holder=account.holder, last_four=account.last_four, saved_at=account.created_at)


@router.get('/bank-accounts/{employee_id}')
async def read_account(employee_id: int, db: DbSession, principal: CurrentPrincipal):
    authorize(principal, MANAGE)
    await (await employee_access(db, principal)).employee(db, employee_id)
    return {'account': account_view(await latest_account(db, employee_id))}


@router.put('/bank-accounts/{employee_id}')
async def save_account(employee_id: int, payload: AccountInput, request: Request, db: DbSession, principal: CurrentPrincipal):
    authorize(principal, MANAGE)
    await (await employee_access(db, principal)).employee(db, employee_id)
    await protect_employees(db, principal, [employee_id])
    await current_login(request, db, lock=True)
    await (await employee_access(db, principal)).require_ids(db, [employee_id])
    previous = await latest_account(db, employee_id)
    number = payload.account.get_secret_value()
    key = bank_key()
    await check_storage_key(db, key)
    if previous and previous.holder == payload.holder and previous.last_four == number[-4:]:
        identical = await db.scalar(select(func.pgp_sym_decrypt(PayrollBankAccount.encrypted_number, key) == number)
                                    .where(PayrollBankAccount.id == previous.id))
        if identical:
            return {'account': account_view(previous)}
    if (previous.id if previous else None) != payload.expected_version_id:
        raise ApiError('BANK_ACCOUNT_CHANGED', '收款资料已更新，请重新打开并核对后再保存。', 409)
    account = PayrollBankAccount(employee_id=employee_id, holder=payload.holder, last_four=number[-4:],
                                 encrypted_number=func.pgp_sym_encrypt(number, key),
                                 created_by=principal.user_id)
    db.add(account)
    await db.flush()
    result = account_view(account)
    await db.commit()
    return {'account': result}


async def locked_task(db, principal, task_id):
    access = await employee_access(db, principal)
    task = await _accessible_task(db, principal, access, task_id)
    if task.status != TASK_LOCKED:
        raise ApiError('BANK_PAYROLL_NOT_LOCKED', '请先核对并锁定这批工资，再导出银行代发文件。', 409)
    return task


@router.post('/tasks/{task_id}/bank-exports')
async def export_payroll(task_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    from app.services.payroll_current_detail import current_payroll_detail

    authorize(principal, EXPORT)
    await locked_task(db, principal, task_id)
    by_task = select(PayrollDetail).where(PayrollDetail.task_id == task_id, current_payroll_detail())
    ids = (await db.scalars(by_task.with_only_columns(PayrollDetail.employee_id))).all()
    people = await protect_employees(db, principal, ids)
    await db.scalar(select(PayrollTask).where(PayrollTask.id == task_id).with_for_update()
                    .execution_options(populate_existing=True))
    _, user = await current_login(request, db, lock=True)
    task = await locked_task(db, principal, task_id)
    details = (await db.scalars(by_task.order_by(PayrollDetail.employee_id))).all()
    if not details:
        raise ApiError('BANK_PAYROLL_EMPTY', '这批工资没有员工明细。', 409)
    if {d.employee_id for d in details} != set(ids) or any(d.status not in ('locked', 'adjusted') for d in details):
        raise ApiError('BANK_PAYROLL_CHANGED', '工资明细发生变化，请刷新后核对这批工资。', 409)
    if any(detail.revision_no > 1 for detail in details):
        raise ApiError('BANK_PAYROLL_REVISED_TASK', '这批工资已有修订，请先按员工核对原付款和差额。', 409)
    emp_numbers = {person.id: person.employee_no for person in people}
    A = PayrollBankAccount
    latest = select(func.max(A.id)).where(A.employee_id.in_(ids)).group_by(A.employee_id)
    accounts = {row.employee_id: row for row in (await db.execute(
        select(A.id, A.employee_id, A.holder, func.pgp_sym_decrypt(A.encrypted_number, bank_key()).label('number'))
        .where(A.id.in_(latest)))).all()}
    missing = [emp_numbers[emp] for emp in ids if emp not in accounts]
    if missing:
        raise ApiError('BANK_ACCOUNTS_MISSING', f'有 {len(missing)} 人缺收款资料（工号：{"、".join(sorted(missing)[:10])}）。请在薪资档案补齐后再导出整批。', 409)
    adjustments = dict((await db.execute(select(PayrollAdjustment.detail_id, func.sum(PayrollAdjustment.amount))
                       .where(PayrollAdjustment.detail_id.in_(by_task.with_only_columns(PayrollDetail.id)))
                       .group_by(PayrollAdjustment.detail_id))).all())
    lines, excel_rows = [], []
    for detail in sorted(details, key=lambda d: emp_numbers[d.employee_id]):
        account = accounts[detail.employee_id]
        amount = net_after_adjustments(detail.net_pay, [adjustments.get(detail.id, 0)])
        if amount < 0:
            raise ApiError('BANK_AMOUNT_NEGATIVE', '这批工资中有负数实发金额，请核对调整单后再导出。', 409)
        number = emp_numbers[detail.employee_id]
        lines.append(dict(detail_id=detail.id, account_version_id=account.id, employee_no=number, net_pay=amount))
        excel_rows.append((number, account.holder, account.number, amount))
    data = await run_in_threadpool(make_text_workbook, '银行代发', ['工号', '户名', '收款账号', '实发金额'], excel_rows)
    record = PayrollBankExport(task_id=task.id, created_by=user.id, operator_name=user.display_name or user.username)
    db.add(record)
    await db.flush()
    await db.execute(insert(PayrollBankExportLine), [dict(export_id=record.id, **line) for line in lines])
    await current_login(request, db, lock=True)
    await locked_task(db, principal, task_id)
    filename = f'bank-payroll-{task.period}-{record.id}.xlsx'
    await db.commit()
    return Response(data, media_type=XLSX, headers={'Content-Disposition': f'attachment; filename="{filename}"'})


@router.get('/tasks/{task_id}/bank-exports')
async def export_history(task_id: int, db: DbSession, principal: CurrentPrincipal, before: int | None = Query(None, gt=0)):
    authorize(principal, EXPORT)
    await locked_task(db, principal, task_id)
    E, L = PayrollBankExport, PayrollBankExportLine
    query = (select(E.id, E.created_at, E.operator_name, func.count(L.detail_id).label('people'),
                    func.sum(L.net_pay).label('total_amount')).join(L, L.export_id == E.id)
             .where(E.task_id == task_id).group_by(E.id).order_by(E.id.desc()).limit(21))
    if before is not None:
        query = query.where(E.id < before)
    rows = (await db.execute(query)).mappings().all()
    return {'items': [dict(row) for row in rows[:20]], 'next_before': rows[19]['id'] if len(rows) > 20 else None}


@router.get('/tasks/{task_id}/bank-exports/{export_id}/lines')
async def export_lines(task_id: int, export_id: int, db: DbSession, principal: CurrentPrincipal,
                       after: int = Query(0, ge=0)):
    from app.api.deps import NotFound

    authorize(principal, EXPORT)
    await locked_task(db, principal, task_id)
    record = await db.scalar(select(PayrollBankExport.id).where(PayrollBankExport.task_id == task_id,
                                                                 PayrollBankExport.id == export_id))
    if record is None:
        raise NotFound('没有找到这次导出记录。')
    L, A = PayrollBankExportLine, PayrollBankAccount
    query = (select(L.detail_id, L.employee_no, L.net_pay, A.id.label('version_id'), A.holder, A.last_four)
             .join(A, A.id == L.account_version_id).where(L.export_id == record, L.detail_id > after)
             .order_by(L.detail_id).limit(51))
    rows = (await db.execute(query)).mappings().all()
    return {'items': [dict(row) for row in rows[:50]], 'next_after': rows[49]['detail_id'] if len(rows) > 50 else None}
