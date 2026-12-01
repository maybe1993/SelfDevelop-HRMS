"""加班规则核对版本入口：仅负责全公司考勤的管理员可管理，不改变计算。"""
from datetime import date
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.attendance import OvertimeRule
from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent
from app.models.system import Employee
from app.services.employee_access import employee_access
from app.services.permissions import OVERTIME_RULE_MANAGE
from app.services import rule_versions as service

router = APIRouter(prefix='/api/v1/attendance/rule-versions', tags=['rule-versions'])


async def require_manager(db, principal, permission='attendance:write'):
    if not principal.has_permission(permission): raise Forbidden(permission)
    if not (await employee_access(db, principal)).unrestricted:
        raise NotFound('核对版本需要全公司考勤管理范围，请联系管理员')


async def _recheck_manager_write(request, db, principal, permission='attendance:write'):
    # 来源、版本及启停记录的实际写入等待结束后，再核对登录和管理范围。
    await db.flush()
    await current_login(request, db, lock=True)
    if principal.employee_id is not None:
        await db.scalar(select(Employee).where(Employee.id == principal.employee_id)
                        .execution_options(populate_existing=True))
    await require_manager(db, principal, permission)


def out(row, event=None):
    return {'id': row.id, 'source_id': row.source_id, 'version': row.version,
            'name': row.snapshot['name'], 'code': row.snapshot['code'], 'rule_type': row.snapshot['rule_type'],
            'pay_mode': row.snapshot.get('pay_mode'), 'scope_type': row.snapshot['scope_type'], 'effective_from': row.effective_from.isoformat(),
            'effective_to': row.effective_to.isoformat(), 'digest': row.digest,
            'consumer_state': event.action if event else 'preview_only',
            'execution_event_id': event.id if event else 0, 'message': service.MESSAGE}


@router.get('')
async def list_versions(db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal, OVERTIME_RULE_MANAGE)
    latest={e.version_id:e for e in (await db.execute(select(OvertimeExecutionEvent).order_by(OvertimeExecutionEvent.id))).scalars()}
    return [out(r,latest.get(r.id)) for r in (await db.execute(select(AttendanceRuleVersion).order_by(AttendanceRuleVersion.id))).scalars()]


@router.get('/sources/{source_id}')
async def source_digest(source_id: int, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal, OVERTIME_RULE_MANAGE)
    row = await db.get(OvertimeRule, source_id)
    if row is None: raise NotFound()
    try:
        value = await service.reviewed_source(db, row)
    except ValueError as exc:
        raise NotFound(str(exc)) from None
    return {'digest': service.digest(value), 'message': service.MESSAGE}


class VersionIn(BaseModel):
    source_id: int = Field(gt=0)
    expected_digest: str = Field(pattern='^[a-f0-9]{64}$')
    effective_from: date
    effective_to: date


@router.post('', status_code=201)
async def create_version(payload: VersionIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal, OVERTIME_RULE_MANAGE)
    try:
        row = await service.save_version(db, source_id=payload.source_id, expected_digest=payload.expected_digest,
            start=payload.effective_from, end=payload.effective_to, user_id=principal.user_id)
    except ValueError as e: raise NotFound(str(e)) from None
    await _recheck_manager_write(request, db, principal, OVERTIME_RULE_MANAGE)
    await db.commit()
    return out(row)


class PreviewIn(BaseModel):
    employee_id: int = Field(gt=0)
    work_date: date
    rule_type: str = Field(pattern='^(workday|restday|holiday)$')


@router.post('/preview')
async def preview(payload: PreviewIn, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal, OVERTIME_RULE_MANAGE)
    employee = await db.get(Employee, payload.employee_id)
    if employee is None or employee.status != 'active': raise NotFound('员工不存在或无权处理')
    rows = (await db.execute(select(AttendanceRuleVersion))).scalars().all()
    try:
        # 不从办理人的权限裁剪候选规则；损坏引用也不静默回落。
        for row in rows:
            service.validate_version(row)
            await service.validate_references(db, row.snapshot)
        chosen = service.select_version(rows, employee_id=employee.id, department_id=employee.department_id,
            position_id=employee.position_id, work_date=payload.work_date, rule_type=payload.rule_type)
    except ValueError as e: raise NotFound(str(e)) from None
    latest=(await db.execute(select(OvertimeExecutionEvent).where(OvertimeExecutionEvent.version_id==chosen.id).order_by(OvertimeExecutionEvent.id.desc()).limit(1))).scalar_one_or_none() if chosen else None
    return {'selected': out(chosen,latest) if chosen else None, 'message': service.MESSAGE,
            'basis': '按员工当前档案的直属部门与职位匹配，不包含下级部门；人员优先于职位，职位优先于部门。未还原历史任职。',
            'reason': '已找到唯一核对版本' if chosen else '没有匹配的核对版本，不自动套默认规则'}


class ExecutionIn(BaseModel):
    expected_digest: str = Field(pattern='^[a-f0-9]{64}$')
    expected_event_id: int = Field(ge=0)


@router.post('/{version_id}/execution/{action}')
async def execution(version_id: int, action: str, payload: ExecutionIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    await require_manager(db, principal, OVERTIME_RULE_MANAGE)
    if not principal.has_permission('attendance:calculate'):raise Forbidden('attendance:calculate')
    if action not in ('enabled','stopped'):raise NotFound('请选择启用或暂停')
    from app.services.attendance_freshness import lock_sources
    from app.services.overtime_execution import supported
    await lock_sources(db)
    row=(await db.execute(select(AttendanceRuleVersion).where(AttendanceRuleVersion.id==version_id).with_for_update())).scalar_one_or_none()
    if row is None:raise NotFound()
    if row.digest!=payload.expected_digest:raise NotFound('版本资料已变化，请刷新核对')
    try:
        supported(row)
        await service.validate_references(db,row.snapshot)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc)) from None
    last=(await db.execute(select(OvertimeExecutionEvent).where(OvertimeExecutionEvent.version_id==version_id).order_by(OvertimeExecutionEvent.id.desc()).limit(1))).scalar_one_or_none()
    if last and last.action==action:
        await _recheck_manager_write(request, db, principal, OVERTIME_RULE_MANAGE)
        return dict(out(row,last),idempotent=True)
    if (last.id if last else 0)!=payload.expected_event_id:raise NotFound('启用状态已变化，请刷新后再处理')
    if not last and action=='stopped':raise NotFound('该版本尚未用于重算')
    from app.services.attendance_locks import active, protect
    from app.services.overtime_execution import matches
    ids = {eid for locked, _ in await active(db) for eid in locked.employee_ids}
    await protect(db, [eid for eid in ids if matches(row, eid, row.effective_from)],
                  row.effective_from, row.effective_to, neighbors=True)
    event=OvertimeExecutionEvent(version_id=row.id,action=action,actor_id=principal.user_id)
    db.add(event);await db.flush()
    await _recheck_manager_write(request, db, principal, OVERTIME_RULE_MANAGE)
    await db.commit()
    return dict(out(row,event),idempotent=False)
