"""计件单价设置及录入前按员工、实际工作部门询价。"""
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.api.piecework import WRITE, _recheck_piecework_write, checked
from app.models.piecework import PieceworkPrice
from app.models.system import Department
from app.services.attendance_freshness import lock_sources
from app.services.employee_access import employee_access
from app.services.field_visibility import require_visible
from app.services.payroll_attendance_periods import attendance_windows
from app.services.piecework import PieceworkError, checked_period, clean_text, decimal4
from app.services.piecework_prices import covers_departments, rates_for, production_options, select_work_term, same_scope, select_month, select_price

router = APIRouter(prefix='/api/v1/payroll/piecework', tags=['payroll'])
MANAGE = 'payroll:piecework_price_manage'


class PriceInput(BaseModel):
    project: str = Field(max_length=100)
    unit: str = Field(max_length=20)
    effective_period: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    employee_id: int | None = Field(default=None, strict=True, gt=0)
    department_id: int | None = Field(default=None, strict=True, gt=0)
    unit_price: str
    reason: str = Field(max_length=500)
    expected_price_id: int | None = Field(default=None, strict=True, gt=0)


def require(principal, permission):
    if not principal.has_permission(permission):
        raise Forbidden(permission)
    require_visible(principal, 'payroll:view_amount', 'piecework')


def price_view(row):
    return dict(id=row.id, project=row.project, unit=row.unit, effective_period=row.effective_period,
                employee_id=row.employee_id, department_id=row.department_id, scope=row.scope,
                unit_price=format(row.unit_price, '.4f'), reason=row.reason)


async def require_target(db, access, employee_id, department_id):
    if employee_id is not None:
        if department_id is not None:
            raise PieceworkError('个人价和部门价请分开设置。')
        await access.employee(db, employee_id)
    elif department_id is not None:
        await access.require_department(db, department_id)
    elif not access.unrestricted:
        raise NotFound('公司单价只能由负责全公司的薪资专员设置。')


@router.get('/price-departments')
async def price_departments(db: DbSession, principal: CurrentPrincipal):
    require(principal, MANAGE)
    access = await employee_access(db, principal)
    query = select(Department.id, Department.name).order_by(Department.id)
    if not access.unrestricted:
        query = query.where(Department.id.in_(access.departments))
    return dict(items=[dict(id=i, name=n) for i, n in await db.execute(query)],
                can_manage_company=access.unrestricted)


@router.get('/prices')
async def prices(db: DbSession, principal: CurrentPrincipal, project: str = '', unit: str = '',
                 page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100)):
    require(principal, MANAGE)
    access = await employee_access(db, principal)
    filters = []
    if not access.unrestricted:
        filters.append(or_(PieceworkPrice.employee_id.in_(access.employee_ids()),
                           PieceworkPrice.department_id.in_(access.departments)))
    if project.strip():
        filters.append(PieceworkPrice.project == project.strip())
    if unit.strip():
        filters.append(PieceworkPrice.unit == unit.strip())
    total = await db.scalar(select(func.count(PieceworkPrice.id)).where(*filters))
    rows = await db.scalars(select(PieceworkPrice).where(*filters).order_by(
        PieceworkPrice.effective_period.desc(), PieceworkPrice.id.desc()).offset((page-1)*page_size).limit(page_size))
    return dict(total=total, items=[price_view(row) for row in rows])


@router.post('/prices', status_code=201)
async def save_price(body: PriceInput, db: DbSession, principal: CurrentPrincipal, request: Request):
    require(principal, MANAGE)
    with checked():
        checked_period(body.effective_period)
        project = clean_text(body.project, '计件项目', 100)
        unit = clean_text(body.unit, '计量单位', 20)
        price = decimal4(body.unit_price, '计件单价')
        reason = clean_text(body.reason, '定价说明', 500)
        await lock_sources(db)
        await require_target(db, await employee_access(db, principal), body.employee_id, body.department_id)
        latest = await db.scalar(select(PieceworkPrice).where(
            same_scope(body.employee_id, body.department_id), PieceworkPrice.project == project,
            PieceworkPrice.unit == unit, PieceworkPrice.effective_period == body.effective_period,
        ).order_by(PieceworkPrice.id.desc()).limit(1))
        if (latest.id if latest else None) != body.expected_price_id:
            raise PieceworkError('这个月的计件单价已有变更，请刷新并核对后再保存。')
        row = PieceworkPrice(project=project, unit=unit, effective_period=body.effective_period,
                             employee_id=body.employee_id, department_id=body.department_id,
                             unit_price=price, created_by=principal.user_id, reason=reason)
        db.add(row)
        await _recheck_piecework_write(request, db, principal, [body.employee_id] if body.employee_id else [], MANAGE)
        await require_target(db, await employee_access(db, principal), body.employee_id, body.department_id)
        result = price_view(row)
        await db.commit()
        return result


async def department_options(db, principal, employee_id, period):
    require(principal, WRITE)
    access = await employee_access(db, principal)
    employee = await access.employee(db, employee_id)
    checked_period(period)
    try:
        window = (await attendance_windows(db, [employee.id], period))[employee.id]
    except ValueError as exc:
        raise PieceworkError(str(exc)) from None
    months, ranges = await production_options(db, employee, window)
    visible = {m: {d for d in ds if covers_departments(access, employee.id, {d})} for m, ds in months.items()}
    filtered = []
    for term in ranges:
        ids = sorted(visible[term['production_month']].intersection(term['department_ids']))
        if ids:
            filtered.append(dict(term, department_ids=ids))
    return visible, filtered


@router.get('/price-options')
async def price_options(db: DbSession, principal: CurrentPrincipal, employee_id: int, period: str,
                        production_month: str | None = None):
    with checked():
        months, ranges = await department_options(db, principal, employee_id, period)
        ids = months[select_month(months, production_month)] if production_month else set().union(*months.values())
        rows = await db.execute(select(Department.id, Department.name).where(Department.id.in_(ids)).order_by(Department.id))
        selected = [t for t in ranges if not production_month or t['production_month'] == production_month]
        return dict(items=[dict(id=i, name=n) for i, n in rows], production_months=sorted(m for m, ds in months.items() if ds),
                    **({'work_terms':selected} if selected else {}))


@router.get('/quote')
async def quote(db: DbSession, principal: CurrentPrincipal, employee_id: int, period: str,
                department_id: int, project: str, unit: str, production_month: str | None = None, work_term: str | None = None):
    with checked():
        options, ranges = await department_options(db, principal, employee_id, period)
        month = select_month(options, production_month)
        if department_id not in options[month]:
            raise NotFound('没有找到该员工本期的实际工作部门。')
        select_work_term(ranges, month, work_term, department_id)
        project = clean_text(project, '计件项目', 100)
        unit = clean_text(unit, '计量单位', 20)
        rates = await rates_for(db, [project], month, employee_id, [department_id])
        rate = select_price(rates, employee_id, department_id, project, unit)
        return dict(price_id=rate.id, scope=rate.scope, effective_period=rate.effective_period,
                    unit_price=format(rate.unit_price, '.4f'), department_id=department_id, production_month=month,
                    **({'work_term':work_term} if work_term is not None else {}))
