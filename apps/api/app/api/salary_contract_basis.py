"""薪资专员登记首份月薪的劳动合同依据，正文和附件继续由原保管人留存。"""
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.api.hr import _current_employee_access
from app.models.hr import Contract
from app.models.salary_contract_basis import SalaryContractBasis
from app.models.system import Employee, User
from app.services import salary_contract_basis as basis
from app.services.contract_approval import contract_version
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible

router = APIRouter(prefix='/api/v1/hr/employees/{employee_id}/salary-profiles/{profile_id}/contract-basis', tags=['payroll'])
LABOR = ('labor','labor_renewal')


class Registration(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)
    expected_version: int = Field(ge=0,strict=True)
    source_kind: Literal['system','paper']
    agreed_monthly_salary: Decimal = Field(ge=0,max_digits=14,decimal_places=2)
    contract_id: int | None = Field(default=None,gt=0,strict=True)
    expected_contract_version: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')
    archive_no: str | None = Field(default=None,min_length=1,max_length=128)
    clause_location: str | None = Field(default=None,max_length=240)

    @model_validator(mode='after')
    def chosen_source(self):
        if self.source_kind=='system' and (self.contract_id is None or not self.expected_contract_version or self.archive_no):
            raise ValueError('请选择这名员工的劳动合同。')
        if self.source_kind=='paper' and (not self.archive_no or self.contract_id is not None or self.expected_contract_version):
            raise ValueError('请填写纸质劳动合同的归档编号。')
        return self


async def allowed(db, principal, employee_id, *, write=False):
    if not principal.has_permission('payroll:read'):
        raise Forbidden('payroll:read')
    if write and not principal.has_permission('salary:write'):
        raise Forbidden('salary:write')
    require_visible(principal,'payroll:view_amount','payroll')
    access = await employee_access(db,principal)
    await access.employee(db,employee_id)


@router.get('')
async def read(employee_id:int, profile_id:int, db:DbSession, principal:CurrentPrincipal):
    await allowed(db,principal,employee_id)
    result = await basis.source(db,employee_id,profile_id)
    return basis.summary(profile_id,*result,principal.has_permission('salary:write'))


@router.get('/contracts')
async def contracts(employee_id:int, profile_id:int, db:DbSession, principal:CurrentPrincipal,
                    page:int=Query(default=1,ge=1),page_size:int=Query(default=100,ge=1,le=200)):
    await allowed(db,principal,employee_id,write=True)
    root, _, _, eligible = await basis.source(db,employee_id,profile_id)
    if profile_id!=root.id or not eligible:
        raise ApiError('SALARY_BASIS_FIRST_ONLY','请选择该员工的首份月薪档案登记合同依据。',409)
    query = select(Contract).where(Contract.employee_id==employee_id,Contract.contract_category.in_(LABOR))
    rows = (await db.scalars(query.order_by(Contract.start_date.desc(),Contract.id.desc())
        .offset((page-1)*page_size).limit(page_size+1))).all()
    return {'items':[dict(id=c.id,contract_no=c.contract_no,start_date=c.start_date.isoformat(),
        end_date=c.end_date.isoformat() if c.end_date else None,contract_version=contract_version(c))
        for c in rows[:page_size]],'has_more':len(rows)>page_size}


@router.post('',status_code=201)
async def register(employee_id:int, profile_id:int, payload:Registration, request:Request, db:DbSession, principal:CurrentPrincipal):
    await allowed(db,principal,employee_id,write=True)
    await db.execute(select(Employee.id).where(Employee.id==employee_id).with_for_update(key_share=True))
    root, chain, history, eligible = await basis.source(db,employee_id,profile_id)
    if profile_id!=root.id or not eligible or not basis.monthly(root):
        raise ApiError('SALARY_BASIS_FIRST_ONLY','请选择该员工的首份月薪档案登记合同依据。',409)
    version = history[0].version if history else 0
    latest = history[0] if history else None
    clause = payload.clause_location or None
    repeated = (latest is not None and latest.version==payload.expected_version+1 and
        latest.verified_by==principal.user_id and latest.source_kind==payload.source_kind and
        latest.agreed_monthly_salary==payload.agreed_monthly_salary and latest.contract_id==payload.contract_id and
        latest.contract_version==payload.expected_contract_version and latest.archive_no==payload.archive_no and
        latest.clause_location==clause)
    if repeated:
        access = await _current_employee_access(request,db,principal)
        await access.employee(db,employee_id)
        return basis.summary(profile_id,root,chain,history,eligible,True)
    if version != payload.expected_version:
        raise ApiError('SALARY_BASIS_CHANGED','合同依据已有新的核对记录，请刷新后再登记。',409)
    snapshot = None
    if payload.source_kind=='system':
        c = await db.scalar(select(Contract).where(Contract.id==payload.contract_id,Contract.employee_id==employee_id,
            Contract.contract_category.in_(LABOR)).with_for_update().execution_options(populate_existing=True))
        if c is None:
            raise NotFound('没有找到这名员工的劳动合同，请重新选择。')
        if contract_version(c) != payload.expected_contract_version:
            raise ApiError('SALARY_BASIS_CONTRACT_CHANGED','劳动合同已经变更，请核对最新合同后登记。',409)
        snapshot = dict(contract_no=c.contract_no,start_date=c.start_date.isoformat(),
                        end_date=c.end_date.isoformat() if c.end_date else None)
    operator = await db.get(User,principal.user_id)
    row = SalaryContractBasis(profile_id=root.id,version=version+1,source_kind=payload.source_kind,
        contract_id=payload.contract_id,contract_version=payload.expected_contract_version,contract_snapshot=snapshot,
        archive_no=payload.archive_no,clause_location=clause,agreed_monthly_salary=payload.agreed_monthly_salary,
        profile_monthly_salary=root.monthly_salary,verified_by=principal.user_id,verified_by_name=operator.display_name or operator.username)
    db.add(row)
    await db.flush()
    access = await _current_employee_access(request,db,principal)
    await access.employee(db,employee_id)
    await db.refresh(row)
    result = basis.summary(profile_id,root,chain,[row,*history],eligible,True)
    await db.commit()
    return result
