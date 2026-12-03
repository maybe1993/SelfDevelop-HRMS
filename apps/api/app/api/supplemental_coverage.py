"""社保管理员登记和查询负责员工的商业保险。"""
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.core.login_access import current_login
from app.models.insurance import SupplementalCoverage
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access

router = APIRouter(prefix='/api/v1/insurance/supplemental-coverage', tags=['insurance'])


class CoverageInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    employee_id: int = Field(gt=0, strict=True)
    kind: str = Field(min_length=1, max_length=100)
    insurer: str = Field(min_length=1, max_length=150)
    start_date: date
    end_date: date
    request_id: UUID

    @model_validator(mode='after')
    def validate_dates(self):
        if self.end_date < self.start_date:
            raise ValueError('保障结束日期不能早于开始日期。')
        return self


def details(row):
    return dict(id=row.id, employee_id=row.employee_id, kind=row.kind, insurer=row.insurer,
                start_date=row.start_date, end_date=row.end_date)


@router.get('')
async def list_coverage(employee_id: int, db: DbSession, principal: CurrentPrincipal,
                        page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    if not principal.has_permission('insurance:read'):
        raise Forbidden('insurance:read')
    access = await employee_access(db, principal)
    await access.employee(db, employee_id)
    query = select(SupplementalCoverage).where(SupplementalCoverage.employee_id == employee_id,
                                                SupplementalCoverage.employee_id.in_(access.employee_ids()))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.scalars(query.order_by(SupplementalCoverage.start_date.desc(), SupplementalCoverage.id.desc())
                            .limit(page_size).offset((page-1)*page_size))
    return dict(total=total, items=[details(row) for row in rows])


@router.post('')
async def register_coverage(body: CoverageInput, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('insurance:write'):
        raise Forbidden('insurance:write')
    await (await employee_access(db, principal)).employee(db, body.employee_id)
    await lock_employees(db, [body.employee_id], no_key=True)
    await current_login(request, db, lock=True)
    await (await employee_access(db, principal)).employee(db, body.employee_id)
    request_id = str(body.request_id)
    existing = await db.scalar(select(SupplementalCoverage).where(
        SupplementalCoverage.employee_id == body.employee_id, SupplementalCoverage.request_id == request_id))
    values = body.model_dump(exclude={'request_id'})
    if existing:
        if existing.recorded_by != principal.user_id or any(getattr(existing, k) != v for k, v in values.items()):
            raise ApiError('COVERAGE_REQUEST_CHANGED', '这次登记已有记录，内容不同。请刷新后核对。', 409)
        return details(existing)
    row = SupplementalCoverage(**values, request_id=request_id, recorded_by=principal.user_id)
    db.add(row)
    await db.flush()
    result = details(row)
    await db.commit()
    return result
