"""HR核对工资个税参数和逐人逐月资料；权限与员工范围独立检查。"""
from datetime import date
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select,func
from app.core.employment_dates import employment_day
from app.api.deps import CurrentPrincipal,DbSession,Forbidden,NotFound
from app.models.payroll import TaxLedger
from app.models.payroll_tax_config import PayrollTaxInput,PayrollTaxPolicy
from app.models.system import Employee, User
from app.core.login_access import current_login
from app.services.employee_access import employee_access
from app.services.field_visibility import payroll_management_view, require_visible, field_mode, display_value
from app.services.attendance_freshness import lock_sources,lock_employees
from app.services.payroll_tax_settlement import policy_parameters,input_parameters,months_for_payment,TaxSettlementError,BALANCES

router=APIRouter(prefix='/api/v1/payroll/tax',tags=['payroll'])


async def _recheck_tax_write(request,db,principal,employee_ids=None):
    # 完成政策或个人资料的SQL/FK等待后，再核对当前办理人；不改变原业务锁顺序。
    await db.flush()
    await db.scalar(select(User.id).where(User.id==principal.user_id).with_for_update())
    # User等待结束后重新读取Redis会话和登录版本，不能沿用等待前的缓存结果。
    await current_login(request,db,lock=True)
    if not principal.has_permission('payroll:write'):raise Forbidden('payroll:write')
    require_visible(principal,'payroll:view_amount','payroll')
    if employee_ids is not None:
        if principal.employee_id is not None:
            await db.scalar(select(Employee).where(Employee.id==principal.employee_id)
                            .execution_options(populate_existing=True))
        access=await employee_access(db,principal)
        await access.require_ids(db,employee_ids)


class PolicyCreate(BaseModel):
    name: str=Field(min_length=1,max_length=100)
    effective_from: date
    parameters: dict
    source: str=Field(min_length=1,max_length=500)


class InputCreate(BaseModel):
    employee_id: int=Field(gt=0)
    period: str=Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    policy_id: int=Field(gt=0)
    parameters: dict
    reason: str=Field(min_length=1,max_length=500)


def checked(call,*args):
    try:return call(*args)
    except TaxSettlementError as exc:raise NotFound(str(exc))
    except ValueError:raise NotFound('所填日期或金额无效，请重新核对')


async def checked_months(db, employee, period):
    try:
        return await months_for_payment(db, employee, period)
    except (TaxSettlementError, ValueError) as exc:
        raise NotFound(str(exc)) from None


def policy_view(row):
    return dict(id=row.id,name=row.name,effective_from=row.effective_from.isoformat(),parameters=row.parameters,source=row.source)


def input_view(row):
    return dict(id=row.id,employee_id=row.employee_id,period=row.period,version=row.version,policy_id=row.policy_id,
                parameters=row.parameters,reason=row.reason,created_at=row.created_at.isoformat())


@router.get('/policies')
async def policies(db:DbSession,principal:CurrentPrincipal,page:int=Query(1,ge=1),page_size:int=Query(100,ge=1,le=200)):
    if not principal.has_permission('payroll:read'):raise Forbidden('payroll:read')
    total=(await db.execute(select(func.count(PayrollTaxPolicy.id)))).scalar_one()
    rows=(await db.execute(select(PayrollTaxPolicy).order_by(PayrollTaxPolicy.id.desc()).offset((page-1)*page_size).limit(page_size))).scalars().all()
    return dict(total=total,items=[policy_view(r) for r in rows])


@router.post('/policies',status_code=201)
async def create_policy(payload:PolicyCreate,request:Request,db:DbSession,principal:CurrentPrincipal):
    if not principal.has_permission('payroll:write'):raise Forbidden('payroll:write')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    if not payload.name.strip() or not payload.source.strip():raise NotFound('请填写个税参数名称和政策依据')
    parameters=checked(policy_parameters,payload.parameters)
    row=PayrollTaxPolicy(name=payload.name.strip(),effective_from=payload.effective_from,parameters=parameters,
                         source=payload.source.strip(),created_by=principal.user_id)
    db.add(row)
    await _recheck_tax_write(request,db,principal)
    await db.commit();return policy_view(row)


@router.get('/inputs')
async def inputs(db:DbSession,principal:CurrentPrincipal,period:str=Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$'),
                 employee_id:int|None=None,page:int=Query(1,ge=1),page_size:int=Query(100,ge=1,le=200)):
    if not principal.has_permission('payroll:read'):raise Forbidden('payroll:read')
    access=await employee_access(db,principal)
    conditions=[PayrollTaxInput.period==period,PayrollTaxInput.employee_id.in_(access.employee_ids())]
    if employee_id is not None:
        await access.employee(db,employee_id);conditions.append(PayrollTaxInput.employee_id==employee_id)
    total=(await db.execute(select(func.count(PayrollTaxInput.id)).where(*conditions))).scalar_one()
    rows=(await db.execute(select(PayrollTaxInput).where(*conditions).order_by(PayrollTaxInput.id.desc()).offset((page-1)*page_size).limit(page_size))).scalars().all()
    people=(await db.execute(select(Employee).where(Employee.id.in_([r.employee_id for r in rows])))).scalars().all()
    names={x.id:x for x in people}
    return payroll_management_view(dict(total=total,items=[{**input_view(r),'employee_name':names[r.employee_id].name,
        'employee_no':names[r.employee_id].employee_no} for r in rows]), principal)


@router.post('/inputs',status_code=201)
async def create_input(payload:InputCreate,request:Request,db:DbSession,principal:CurrentPrincipal):
    if not principal.has_permission('payroll:write'):raise Forbidden('payroll:write')
    require_visible(principal, 'payroll:view_amount', 'payroll')
    access=await employee_access(db,principal);employee=await access.employee(db,payload.employee_id)
    if not payload.reason.strip():raise NotFound('请填写本次核对说明')
    parameters=checked(input_parameters,payload.parameters)
    policy=await db.get(PayrollTaxPolicy,payload.policy_id)
    period_date=checked(date.fromisoformat,payload.period+'-01')
    if policy is None or policy.effective_from>period_date:raise NotFound('个税参数不存在或在该期间尚未生效')
    checked(policy_parameters,policy.parameters)
    await lock_sources(db);await lock_employees(db,[employee.id])
    await checked_months(db,employee,payload.period)
    previous=(await db.execute(select(PayrollTaxInput).where(PayrollTaxInput.employee_id==employee.id,
        PayrollTaxInput.period==payload.period).order_by(PayrollTaxInput.version.desc()).limit(1))).scalar_one_or_none()
    if previous and previous.policy_id==payload.policy_id and previous.parameters==parameters and previous.reason==payload.reason.strip():
        await _recheck_tax_write(request,db,principal,[payload.employee_id])
        return {**input_view(previous),'unchanged':True}
    row=PayrollTaxInput(employee_id=employee.id,period=payload.period,version=previous.version+1 if previous else 1,
        policy_id=payload.policy_id,parameters=parameters,reason=payload.reason.strip(),created_by=principal.user_id)
    db.add(row)
    await _recheck_tax_write(request,db,principal,[payload.employee_id])
    await db.commit();return {**input_view(row),'unchanged':False}


@router.get('/employees/{employee_id}/basis')
async def employee_basis(employee_id:int,db:DbSession,principal:CurrentPrincipal,
                         period:str=Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')):
    if not principal.has_permission('payroll:read'):raise Forbidden('payroll:read')
    employee=await (await employee_access(db,principal)).employee(db,employee_id)
    checked(date.fromisoformat,period+'-01');months=await checked_months(db,employee,period)
    ledger=(await db.execute(select(TaxLedger).where(TaxLedger.employee_id==employee.id,TaxLedger.tax_year==int(period[:4])))).scalar_one_or_none()
    return payroll_management_view(dict(employee_id=employee.id,employee_no=employee.employee_no,name=employee.name,period=period,
        employed_months=display_value(months,field_mode(principal,'employee:view_dates','payroll')),
        hire_date=display_value(employment_day(employee.hire_date).isoformat(),field_mode(principal,'employee:view_dates','payroll')),
        ledger=None if ledger is None else dict(**{k:str(getattr(ledger,k)) if getattr(ledger,k) is not None else None for k in BALANCES},
            months_paid=ledger.months_paid,verified=isinstance(ledger.tax_basis,dict) and ledger.tax_basis.get('version')==1 and ledger.cumulative_tax_free is not None)), principal)
