"""考勤管理员发出周期摘要，员工本人回复，原锁定入口继续有效。"""
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.api.rule_versions import require_manager
from app.core.login_access import current_login
from app.models.attendance_period_review import AttendancePeriodReview as Review
from app.models.system import Employee
from app.services import attendance_period_review as service
from app.services.attendance_freshness import lock_sources
from app.services.employee_access import employee_access


manager = APIRouter(prefix='/api/v1/attendance/settings/period-reviews', tags=['period-reviews'])
own = APIRouter(prefix='/api/v1/my/attendance/period-reviews', tags=['period-reviews'])


class PublishIn(BaseModel):
    employee_id: StrictInt = Field(gt=0)
    start_date: date
    end_date: date
    deadline: date
    reason: str = Field(min_length=1, max_length=300)
    request_id: UUID
    expected_revision_id: StrictInt | None = Field(default=None, gt=0)


class RespondIn(BaseModel):
    revision_id: StrictInt = Field(gt=0)
    action: Literal['confirmed', 'feedback']
    comment: str | None = Field(default=None, max_length=500)


class DecisionIn(BaseModel):
    revision_id: StrictInt = Field(gt=0)
    response_id: StrictInt | None = Field(default=None, gt=0)
    action: Literal['lock', 'keep']
    reason: str = Field(min_length=1, max_length=300)


def require(principal, permission):
    if not principal.has_permission(permission):
        raise Forbidden(permission)


async def managed_review(db, principal, review_id):
    access = await employee_access(db, principal)
    row = await db.scalar(select(Review).join(Employee, Employee.id == Review.employee_id)
                          .where(Review.id == review_id, access.predicate()))
    if row is None:
        raise NotFound('该考勤确认记录不存在或无权查看。')
    person = await access.employee(db, row.employee_id)
    return row, person


async def own_review(db, person, review_id):
    row = await db.scalar(select(Review).where(Review.id == review_id, Review.employee_id == person.id))
    if row is None:
        raise NotFound('该考勤确认记录不存在或无权查看。')
    return row


@manager.get('')
async def manager_list(db: DbSession, principal: CurrentPrincipal, due_only: bool = False,
                       page: int = Query(default=1, ge=1), page_size: int = Query(default=30, ge=1, le=100)):
    require(principal, 'attendance:read')
    access = await employee_access(db, principal)
    return await service.listing(db, access.predicate(), page=page, page_size=page_size,
                                 managed=True, due_only=due_only)


@manager.get('/{review_id}/history')
async def manager_history(review_id: int, db: DbSession, principal: CurrentPrincipal):
    require(principal, 'attendance:read')
    row, person = await managed_review(db, principal, review_id)
    return await service.history(db, row, employee_name=person.name)


@manager.post('/publish')
async def manager_publish(payload: PublishIn, db: DbSession, principal: CurrentPrincipal, request: Request):
    require(principal, 'attendance:read')
    require(principal, 'attendance:write')
    await (await employee_access(db, principal)).employee(db, payload.employee_id)
    await lock_sources(db)
    await current_login(request, db)
    person = await (await employee_access(db, principal)).employee(db, payload.employee_id)
    await db.refresh(person)
    row, revision = await service.publish(db, person, payload, principal.user_id)
    await current_login(request, db, lock=True)
    await (await employee_access(db, principal)).employee(db, person.id)
    return await service.one(db, row, revision, employee_name=person.name)


@manager.post('/{review_id}/decision')
async def manager_decision(review_id: int, payload: DecisionIn, db: DbSession, principal: CurrentPrincipal, request: Request):
    require(principal, 'attendance:read')
    require(principal, 'attendance:write')
    await managed_review(db, principal, review_id)
    if payload.action == 'lock':
        await require_manager(db, principal)
    await lock_sources(db)
    await current_login(request, db)
    row, person = await managed_review(db, principal, review_id)
    await db.refresh(person)
    revision = await service.decide(db, person, row, payload, principal.user_id)
    await current_login(request, db, lock=True)
    await managed_review(db, principal, review_id)
    if payload.action == 'lock':
        await require_manager(db, principal)
    return await service.one(db, row, revision, employee_name=person.name)


@own.get('')
async def own_list(db: DbSession, principal: CurrentPrincipal,
                   page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    from app.api.employee import _require_employee

    person = await _require_employee(db, principal)
    return await service.listing(db, Employee.id == person.id, page=page, page_size=page_size)


@own.get('/{review_id}/history')
async def own_history(review_id: int, db: DbSession, principal: CurrentPrincipal):
    from app.api.employee import _require_employee

    person = await _require_employee(db, principal)
    row = await own_review(db, person, review_id)
    return await service.history(db, row)


@own.post('/{review_id}/respond')
async def own_respond(review_id: int, payload: RespondIn, db: DbSession, principal: CurrentPrincipal, request: Request):
    from app.api.employee import _require_employee

    person = await _require_employee(db, principal)
    await own_review(db, person, review_id)
    await lock_sources(db)
    _, user = await current_login(request, db)
    if user.employee_id != person.id:
        raise NotFound('该考勤确认记录不存在或无权回复。')
    await db.refresh(person)
    row = await own_review(db, person, review_id)
    revision = await service.respond(db, person, row, payload, principal.user_id)
    _, user = await current_login(request, db, lock=True)
    if user.employee_id != person.id:
        raise NotFound('该考勤确认记录不存在或无权回复。')
    return await service.one(db, row, revision)
