"""考勤管理员保存草稿，并单独启用或停用员工的打卡宽限规则。"""
from datetime import date, datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.attendance_settings import _recheck_settings_write, _require_read, _require_write
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.attendance_punch_tolerance import (
    AttendancePunchTolerance as Rule,
    AttendancePunchToleranceEmployee as Member,
)
from app.services.attendance_freshness import lock_employees, lock_sources
from app.services.attendance_locks import protect
from app.services.attendance_punch_tolerance import has_active_overlap
from app.services.employee_access import employee_access
from app.services.secondment import ensure_payroll_open


router = APIRouter(prefix='/api/v1/attendance/settings/punch-tolerances', tags=['attendance-settings'])
RULE_NOT_FOUND = '打卡宽限规则不存在或无权处理。'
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
            raise ValueError('请按先后顺序选择起止排班日，起止日期合计最多 366 天。')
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


def _view(row: Rule) -> PunchToleranceView:
    return PunchToleranceView(
        id=row.id, name=row.name, employee_ids=[member.employee_id for member in row.employees],
        start_date=row.start_date, end_date=row.end_date, late_tolerance=row.late_tolerance,
        early_tolerance=row.early_tolerance, status=row.status,
    )


def _visible_rules(access):
    query = select(Rule).options(selectinload(Rule.employees)).where(Rule.employees.any())
    if access.unrestricted:
        return query
    return query.where(~Rule.employees.any(Member.employee_id.not_in(access.employee_ids())))


def _require_action(principal):
    _require_write(principal)
    if not principal.has_permission('attendance:calculate'):
        raise Forbidden('attendance:calculate')


async def _lock_people(request, db, principal, employee_ids):
    ids = set(employee_ids)
    await (await employee_access(db, principal)).require_ids(db, ids)
    if principal.employee_id is not None:
        ids.add(principal.employee_id)
    # 人员范围可能在等待员工行锁时变化。
    await lock_employees(db, ids, no_key=True)
    await current_login(request, db)
    await (await employee_access(db, principal)).require_ids(db, employee_ids)


async def _confirm_write(request, db, principal, employee_ids):
    # 保存可能继续等待数据库写锁。先刷入事务，再锁登录并重新核对人员。
    await _recheck_settings_write(request, db, principal)
    await (await employee_access(db, principal)).require_ids(db, employee_ids)


def _payroll_conflict(message):
    return ApiError('PUNCH_TOLERANCE_PAYROLL_LOCKED', message, 409)


@router.get('', response_model=list[PunchToleranceView])
async def list_rules(db: DbSession, principal: CurrentPrincipal):
    _require_read(principal)
    query = _visible_rules(await employee_access(db, principal)).order_by(Rule.id.desc())
    return [_view(row) for row in await db.scalars(query)]


@router.post('', status_code=201, response_model=PunchToleranceView)
async def create_rule(payload: PunchToleranceInput, request: Request, db: DbSession, principal: CurrentPrincipal):
    _require_write(principal)
    await lock_sources(db)
    employee_ids = sorted(payload.employee_ids)
    await _lock_people(request, db, principal, employee_ids)
    row = Rule(**payload.model_dump(exclude={'employee_ids'}), status='draft', created_by=principal.user_id,
               employees=[Member(employee_id=employee_id) for employee_id in employee_ids])
    db.add(row)
    await _confirm_write(request, db, principal, employee_ids)
    result = _view(row)
    await db.commit()
    return result


async def _change_status(rule_id, payload, request, db, principal, *, activate):
    _require_action(principal)
    await lock_sources(db)
    query = _visible_rules(await employee_access(db, principal)).where(Rule.id == rule_id).with_for_update()
    row = await db.scalar(query)
    if row is None:
        raise NotFound(RULE_NOT_FOUND)

    employee_ids = [member.employee_id for member in row.employees]
    await _lock_people(request, db, principal, employee_ids)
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
    await _confirm_write(request, db, principal, employee_ids)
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
