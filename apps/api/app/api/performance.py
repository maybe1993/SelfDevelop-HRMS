"""绩效负责人按考核期登记其他成绩，按当期分配的培训任务自动计算。"""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.system import Employee
from app.models.training_performance import PerformanceOtherScore, PerformancePeriod
from app.services.attendance_freshness import lock_employees
from app.services.employee_access import employee_access
from app.services.training_performance import TrainingPeriodTotals, TrainingWeights, performance_score

router = APIRouter(prefix='/api/v1/performance', tags=['performance'])
Score = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]


class PeriodIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date
    training: Score
    completion: Score
    exams: Score
    hours: Score


class ScoreRow(BaseModel):
    employee_no: str = Field(min_length=1, max_length=100)
    score: Score
    expected_version: int = Field(default=0, ge=0)


class ScoreBatch(BaseModel):
    rows: list[ScoreRow] = Field(min_length=1, max_length=5000)


def require(principal, permission='performance:read'):
    if not principal.has_permission(permission):
        raise Forbidden(permission)


def weights(row):
    return TrainingWeights(row.training, row.completion, row.exams, row.hours)


def period_view(row):
    return {key: getattr(row, key) for key in
            ('id', 'name', 'start_date', 'end_date', 'training', 'completion', 'exams', 'hours')}


@router.get('/periods')
async def periods(db: DbSession, principal: CurrentPrincipal):
    require(principal)
    return [period_view(p) for p in (await db.scalars(
        select(PerformancePeriod).order_by(PerformancePeriod.start_date.desc(), PerformancePeriod.id.desc()))).all()]


@router.post('/periods', status_code=201)
async def create(payload: PeriodIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    require(principal)
    require(principal, 'performance:configure')
    if not payload.name.strip() or payload.start_date > payload.end_date:
        raise ApiError('INVALID_PERIOD', '请填写考核名称，并核对起止日期。', 422)
    try:
        weights(payload)
    except ValueError as exc:
        raise ApiError('INVALID_WEIGHTS', str(exc), 422) from None
    row = PerformancePeriod(**{**payload.model_dump(), 'name': payload.name.strip()}, actor_id=principal.user_id)
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ApiError('PERIOD_EXISTS', '相同名称和日期的考核期已经存在。', 409) from None
    await current_login(request, db, lock=True)
    await db.commit()
    return period_view(row)


@router.post('/periods/{period_id}/scores')
async def enter_scores(period_id: int, payload: ScoreBatch, request: Request, db: DbSession, principal: CurrentPrincipal):
    require(principal)
    require(principal, 'performance:score')
    numbers = [row.employee_no.strip() for row in payload.rows]
    if '' in numbers or len(numbers) != len(set(numbers)):
        raise ApiError('DUPLICATE_EMPLOYEE', '请核对表格中的工号，每名员工只填一行。', 422)
    if await db.get(PerformancePeriod, period_id) is None:
        raise NotFound('考核期不存在')
    access = await employee_access(db, principal)
    employees = dict((await db.execute(select(Employee.employee_no, Employee.id).where(
        Employee.employee_no.in_(numbers), access.predicate()))).all())
    if len(employees) != len(numbers):
        raise NotFound('工号不存在或超出负责范围，请核对后整批重新提交。')
    ids = sorted(employees.values())
    employee_locks = set(ids)
    if not access.unrestricted and principal.employee_id is not None:
        # 保存成绩时同时核对绩效负责人的部门，避免调动期间写入原部门成绩。
        employee_locks.add(principal.employee_id)
    await lock_employees(db, employee_locks, no_key=True)
    await current_login(request, db, lock=True)
    access = await employee_access(db, principal)
    refreshed = dict((await db.execute(select(Employee.employee_no, Employee.id).where(
        Employee.id.in_(ids), access.predicate()))).all())
    if employees != refreshed:
        raise NotFound('员工资料已变动，请重新核对工号和负责范围。')
    versions = dict((await db.execute(select(PerformanceOtherScore.employee_id, func.max(PerformanceOtherScore.version))
        .where(PerformanceOtherScore.period_id == period_id, PerformanceOtherScore.employee_id.in_(ids))
        .group_by(PerformanceOtherScore.employee_id))).all())
    for number, item in zip(numbers, payload.rows):
        person = employees[number]
        version = versions.get(person, 0)
        if item.expected_version != version:
            raise ApiError('SCORE_CHANGED', '已有成绩或成绩已变动，本次整批未保存。请刷新后逐人核对。', 409)
        db.add(PerformanceOtherScore(period_id=period_id, employee_id=person, score=item.score,
                                    version=version + 1, actor_id=principal.user_id))
    await db.flush()
    await current_login(request, db, lock=True)
    await db.commit()
    return {'saved': len(numbers)}


@router.get('/periods/{period_id}/results')
async def results(period_id: int, db: DbSession, principal: CurrentPrincipal, q: str = Query('', max_length=100),
                  page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)):
    require(principal)
    period = await db.get(PerformancePeriod, period_id)
    if period is None:
        raise NotFound('考核期不存在')
    access = await employee_access(db, principal)
    query = select(Employee.id, Employee.employee_no, Employee.name).where(access.predicate())
    if q.strip():
        query = query.where(or_(Employee.employee_no.contains(q.strip(), autoescape=True),
                                Employee.name.contains(q.strip(), autoescape=True)))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    people = (await db.execute(query.order_by(Employee.employee_no, Employee.id)
                              .offset((page - 1) * page_size).limit(page_size))).all()
    ids = [person.id for person in people]
    from app.services.training_learning import training_learning_facts
    facts = defaultdict(list)
    for row in await training_learning_facts(db, ids, period.start_date, period.end_date):
        facts[row['employee_id']].append(row)
    recent = (await db.scalars(select(PerformanceOtherScore).where(
        PerformanceOtherScore.period_id == period.id, PerformanceOtherScore.employee_id.in_(ids))
        .distinct(PerformanceOtherScore.employee_id)
        .order_by(PerformanceOtherScore.employee_id, PerformanceOtherScore.version.desc()))).all()
    marks = {mark.employee_id: mark for mark in recent}
    items = []
    for person in people:
        tasks = facts[person.id]
        totals = TrainingPeriodTotals(len(tasks), sum(bool(t['completed']) for t in tasks),
            sum(bool(t['exam_required']) for t in tasks), sum(bool(t['exam_passed']) for t in tasks),
            sum(t['target_minutes'] for t in tasks), sum(t['effective_minutes'] for t in tasks))
        mark = marks.get(person.id)
        score = mark.score if mark else None
        items.append(dict(employee_no=person.employee_no, name=person.name, assigned=len(tasks),
                          other_score=score, version=mark.version if mark else 0,
                          **performance_score(weights(period), totals, score)))
    return {'total': total, 'items': items}
