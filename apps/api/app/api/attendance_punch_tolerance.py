"""考勤管理员保存草稿，并单独启用或停用员工的打卡宽限规则。"""
from datetime import date, datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Date, Integer, column, func, literal, select, true
from sqlalchemy.orm import selectinload

from app.api.attendance_settings import _recheck_settings_write, _require_read, _require_write
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.attendance_punch_tolerance import (
    AttendancePunchTolerance as Rule,
    AttendancePunchToleranceEmployee as Member,
)
from app.models.system import Employee
from app.services.attendance_freshness import lock_employees, lock_sources
from app.services.attendance_locks import protect
from app.services.attendance_punch_tolerance import has_active_overlap
from app.services.employee_access import employee_access
from app.services.secondment import attendance_date_scope, ensure_payroll_open, require_attendance_dates


router = APIRouter(prefix='/api/v1/attendance/settings/punch-tolerances', tags=['attendance-settings'])
RULE_NOT_FOUND = '打卡宽限规则不存在或无权处理。'
DATE_RANGE_MESSAGE = '请按先后顺序选择起止排班日，起止日期合计最多 366 天。'
EmployeeId = Annotated[int, Field(strict=True, gt=0, le=2147483647)]
RuleId = Annotated[int, Path(gt=0, le=2147483647)]


class PunchToleranceInput(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    name: str = Field(min_length=1, max_length=64)
    employee_ids: list[EmployeeId] = Field(min_length=1, max_length=2000)
    start_date: date
    end_date: date
    late_tolerance: int = Field(strict=True, ge=0, le=1440)
    early_tolerance: int = Field(strict=True, ge=0, le=1440)

    @model_validator(mode='after')
    def check_range_and_employees(self):
        if not 0 <= (self.end_date - self.start_date).days <= 365:
            raise ValueError(DATE_RANGE_MESSAGE)
        if len(set(self.employee_ids)) != len(self.employee_ids):
            raise ValueError('员工名单有重复，请核对后再保存。')
        return self


class PunchToleranceAction(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    reason: str = Field(min_length=1, max_length=300)


class PunchToleranceView(BaseModel):
    id: int
    name: str
    employee_ids: list[int]
    start_date: date
    end_date: date
    late_tolerance: int
    early_tolerance: int
    status: Literal['draft', 'active', 'inactive']


class PunchToleranceEmployeeView(BaseModel):
    id: int
    employee_no: str
    name: str


def _view(row: Rule) -> PunchToleranceView:
    return PunchToleranceView(
        id=row.id, name=row.name, employee_ids=[member.employee_id for member in row.employees],
        start_date=row.start_date, end_date=row.end_date, late_tolerance=row.late_tolerance,
        early_tolerance=row.early_tolerance, status=row.status,
    )


def _rules_query():
    return select(Rule).options(selectinload(Rule.employees)).where(Rule.employees.any())


def _rule_spans(row):
    return [(member.employee_id, row.start_date, row.end_date) for member in row.employees]


def _require_action(principal):
    _require_write(principal)
    if not principal.has_permission('attendance:calculate'):
        raise Forbidden('attendance:calculate')


async def _lock_people(request, db, principal, spans):
    await require_attendance_dates(db, await employee_access(db, principal), spans)
    ids = {employee_id for employee_id, _, _ in spans}
    if principal.employee_id is not None:
        ids.add(principal.employee_id)
    # 员工档案和本人部门可能在等待员工行锁时变化。
    await lock_employees(db, ids, no_key=True)
    await current_login(request, db)
    await require_attendance_dates(db, await employee_access(db, principal), spans)


async def _confirm_write(request, db, principal, spans):
    # 保存可能继续等待数据库写锁。先刷入事务，再锁登录并重新核对范围。
    await _recheck_settings_write(request, db, principal)
    await require_attendance_dates(db, await employee_access(db, principal), spans)


def _payroll_conflict(message):
    return ApiError('PUNCH_TOLERANCE_PAYROLL_LOCKED', message, 409)


@router.get('', response_model=list[PunchToleranceView])
async def list_rules(db: DbSession, principal: CurrentPrincipal):
    _require_read(principal)
    access = await employee_access(db, principal)
    query = _rules_query().order_by(Rule.id.desc())
    if access.unrestricted:
        return [_view(row) for row in await db.scalars(query)]

    # 先排除首日越界的规则，再逐条核对所有日期，只有整条规则可见时才返回。
    hidden = select(Member.rule_id).join(Rule, Rule.id == Member.rule_id).where(
        ~attendance_date_scope(access, Member.employee_id, Rule.start_date))
    result = []
    for row in await db.scalars(query.where(Rule.id.not_in(hidden))):
        try:
            await require_attendance_dates(db, access, _rule_spans(row))
        except NotFound:
            continue
        result.append(_view(row))
    return result


@router.get('/eligible-employees', response_model=list[PunchToleranceEmployeeView])
async def eligible_employees(db: DbSession, principal: CurrentPrincipal, start_date: date, end_date: date):
    _require_write(principal)
    span = (end_date - start_date).days
    if not 0 <= span <= 365:
        raise ApiError('PUNCH_TOLERANCE_INVALID_DATES', DATE_RANGE_MESSAGE, 422)
    access = await employee_access(db, principal)
    query = select(Employee.id, Employee.employee_no, Employee.name).order_by(Employee.id)
    if not access.unrestricted:
        candidates = select(Employee.id).where(attendance_date_scope(access, Employee.id, start_date)).cte()
        days = func.generate_series(0, span).table_valued(column('day_offset', Integer)).render_derived()
        day = literal(start_date, type_=Date()) + days.c.day_offset
        covered = select(candidates.c.id).select_from(candidates.join(days, true())).where(
            attendance_date_scope(access, candidates.c.id, day)
        ).group_by(candidates.c.id).having(func.count() == span + 1)
        query = query.where(Employee.id.in_(covered))
    return [PunchToleranceEmployeeView(id=employee_id, employee_no=number, name=name)
            for employee_id, number, name in await db.execute(query)]


@router.post('', status_code=201, response_model=PunchToleranceView)
async def create_rule(payload: PunchToleranceInput, request: Request, db: DbSession, principal: CurrentPrincipal):
    _require_write(principal)
    await lock_sources(db)
    employee_ids = sorted(payload.employee_ids)
    spans = [(employee_id, payload.start_date, payload.end_date) for employee_id in employee_ids]
    await _lock_people(request, db, principal, spans)
    row = Rule(**payload.model_dump(exclude={'employee_ids'}), status='draft', created_by=principal.user_id,
               employees=[Member(employee_id=employee_id) for employee_id in employee_ids])
    db.add(row)
    await _confirm_write(request, db, principal, spans)
    result = _view(row)
    await db.commit()
    return result


async def _change_status(rule_id, payload, request, db, principal, *, activate):
    _require_action(principal)
    await lock_sources(db)
    query = _rules_query().where(Rule.id == rule_id).with_for_update()
    row = await db.scalar(query)
    if row is None:
        raise NotFound(RULE_NOT_FOUND)

    spans = _rule_spans(row)
    employee_ids = [employee_id for employee_id, _, _ in spans]
    try:
        await _lock_people(request, db, principal, spans)
    except NotFound:
        raise NotFound(RULE_NOT_FOUND) from None
    expected_status = 'draft' if activate else 'active'
    if row.status != expected_status:
        raise ApiError('PUNCH_TOLERANCE_STATUS_CHANGED', '规则状态已变化，请刷新后核对。', 409)

    await protect(db, employee_ids, row.start_date, row.end_date)
    for employee_id in employee_ids:
        await ensure_payroll_open(
            db, employee_id, row.start_date, row.end_date, conflict=_payroll_conflict,
            overlap_message='这条规则涉及已锁定工资，请由薪资专员核对原记录。',
        )
    if activate and await has_active_overlap(db, employee_ids, row.start_date, row.end_date):
        raise ApiError('PUNCH_TOLERANCE_OVERLAP', '所选员工在这个日期范围内已有启用的打卡宽限规则，请核对后再启用。', 409)

    now = datetime.now(timezone.utc)
    if activate:
        row.status = 'active'
        row.activated_by = principal.user_id
        row.activated_at = now
        row.activation_reason = payload.reason
    else:
        row.status = 'inactive'
        row.deactivated_by = principal.user_id
        row.deactivated_at = now
        row.deactivation_reason = payload.reason
    try:
        await _confirm_write(request, db, principal, spans)
    except NotFound:
        raise NotFound(RULE_NOT_FOUND) from None
    result = _view(row)
    await db.commit()
    return result


@router.post('/{rule_id}/activate', response_model=PunchToleranceView)
async def activate_rule(rule_id: RuleId, payload: PunchToleranceAction, request: Request,
                        db: DbSession, principal: CurrentPrincipal):
    return await _change_status(rule_id, payload, request, db, principal, activate=True)


@router.post('/{rule_id}/deactivate', response_model=PunchToleranceView)
async def deactivate_rule(rule_id: RuleId, payload: PunchToleranceAction, request: Request,
                          db: DbSession, principal: CurrentPrincipal):
    return await _change_status(rule_id, payload, request, db, principal, activate=False)
