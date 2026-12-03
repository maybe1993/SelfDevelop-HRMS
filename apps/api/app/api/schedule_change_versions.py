"""排班合规中另行保存并启用排班变更审批版本。"""
from datetime import date
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select,func
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal,DbSession,Forbidden,NotFound
from app.api.rule_versions import require_manager, _recheck_manager_write
from app.models.attendance import ScheduleCompliance
from app.models.system import Employee
from app.models.schedule_change import ScheduleChangeVersion,ScheduleChangeEvent
from app.services.attendance_freshness import lock_sources
from app.services import schedule_changes as service
from app.services.rule_versions import digest
from app.services.permissions import SCHEDULE_APPROVAL_MANAGE

router=APIRouter(prefix='/api/v1/attendance/settings/schedule-change-versions',tags=['schedule-change-versions'])


async def require_plan_manager(db, principal):
    if not principal.has_permission(SCHEDULE_APPROVAL_MANAGE):
        raise Forbidden(SCHEDULE_APPROVAL_MANAGE)
    await require_manager(db, principal)


def source_value(row):
    return dict(source_id=row.id,name=row.name,status=row.status,scope_type=row.scope_type,scope_values=row.scope_values,
                approval_enabled=row.approval_enabled)


def out(row,events):
    own=[e for e in events if e.version_id==row.id]
    issue=None
    try:service.validate_version(row)
    except ApiError as exc:issue=exc.message
    name=row.snapshot.get('name') if isinstance(row.snapshot,dict) else None
    return dict(id=row.id,source_id=row.source_id,version=row.version,name=name if isinstance(name,str) else '待核对的排班审批版本',
        data_issue=issue,
        start_date=str(row.start_date),end_date=str(row.end_date),employee_ids=row.employee_ids if not issue else [],
        employee_choice_shift_ids=sorted(service.employee_choice_ids(row)) if not issue else [],
        state=own[-1].action if own else 'preview_only',event_id=own[-1].id if own else 0,
        history=[dict(action=e.action,at=e.created_at.isoformat(),actor_id=e.actor_id,reason=e.reason) for e in own])


@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
    await require_plan_manager(db,principal)
    rows=(await db.scalars(select(ScheduleChangeVersion).order_by(ScheduleChangeVersion.id.desc()))).all()
    events=(await db.scalars(select(ScheduleChangeEvent).order_by(ScheduleChangeEvent.id))).all()
    return [out(r,events) for r in rows]


@router.get('/sources/{source_id}')
async def source(source_id:int,db:DbSession,principal:CurrentPrincipal):
    await require_plan_manager(db,principal)
    row=await db.get(ScheduleCompliance,source_id)
    if row is None:raise NotFound('合规规则不存在，请刷新')
    return dict(digest=digest(source_value(row)))


@router.get('/employee-shift-options')
async def employee_shift_options(db:DbSession,principal:CurrentPrincipal):
    await require_plan_manager(db, principal)
    return [{'id': shift.id, 'code': shift.code, 'name': shift.name}
            for shift in await service.employee_shift_options(db)]


def require_source_scope(source, people):
    import json
    if source.scope_type == 'all':
        return
    column = {'employee':'id', 'position':'position_id', 'department':'department_id'}.get(source.scope_type)
    try:
        values = json.loads(source.scope_values) if isinstance(source.scope_values, str) else source.scope_values
    except ValueError:
        values = None
    if (not column or not isinstance(values,list) or not values or any(type(v) is not int for v in values)
            or any(getattr(emp, column) not in values for emp in people)):
        raise NotFound('所选员工超出原规则的人员范围，请核对员工名单。')


class CreateIn(BaseModel):
    source_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    start_date:date
    end_date:date
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=2000)
    employee_choice_shift_ids:list[StrictInt]=Field(default_factory=list)


@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_plan_manager(db,principal)
    await lock_sources(db)
    source=await db.get(ScheduleCompliance,payload.source_id)
    if source is None or source.status!='active' or not source.approval_enabled:
        raise NotFound('请先在启用的合规规则中勾选排班审批，再保存排班审批版本')
    value=source_value(source)
    if digest(value)!=payload.expected_digest:raise NotFound('合规规则已变化，请刷新后核对')
    if payload.end_date<payload.start_date or (payload.end_date-payload.start_date).days>370:
        raise NotFound('请按先后填写日期，单次最长371天')
    ids=sorted(set(payload.employee_ids))
    people = list(await db.scalars(select(Employee).where(Employee.id.in_(ids),Employee.status.in_(('active','probation')))))
    if len(people) != len(ids):
        raise NotFound('员工不存在或已停用，请刷新后选择')
    require_source_scope(source, people)
    choices = sorted(set(payload.employee_choice_shift_ids))
    options = await service.employee_shift_options(db, choices)
    if {shift.id for shift in options} != set(choices):
        raise service.conflict('备选班次已停用或无法使用，请重新选择。')
    version=1+(await db.scalar(select(func.max(ScheduleChangeVersion.version)).where(
        ScheduleChangeVersion.source_id==source.id)) or 0)
    value.update(employee_ids=ids,start_date=str(payload.start_date),end_date=str(payload.end_date),
                 method='approved_replacement')
    if choices:
        value['employee_choice_shift_ids'] = choices
    row=ScheduleChangeVersion(source_id=source.id,version=version,start_date=payload.start_date,
        end_date=payload.end_date,employee_ids=ids,snapshot=value,digest=digest(value),created_by=principal.user_id)
    db.add(row)
    await _recheck_manager_write(request,db,principal,SCHEDULE_APPROVAL_MANAGE)
    await require_manager(db,principal)
    await db.commit()
    return out(row,[])


class ActionIn(BaseModel):
    expected_event_id:StrictInt=Field(ge=0)
    action:str=Field(pattern='^(enabled|stopped)$')
    reason:str=Field(min_length=1,max_length=300)


@router.post('/{version_id}/action')
async def action(version_id:int,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_plan_manager(db,principal)
    if not payload.reason.strip():raise NotFound('请填写操作原因')
    await lock_sources(db)
    row=await db.get(ScheduleChangeVersion,version_id)
    if row is None:raise NotFound('排班审批版本不存在')
    service.validate_version(row)
    events=(await db.scalars(select(ScheduleChangeEvent).where(
        ScheduleChangeEvent.version_id==row.id).order_by(ScheduleChangeEvent.id))).all()
    if events and events[-1].action==payload.action:
        await _recheck_manager_write(request,db,principal,SCHEDULE_APPROVAL_MANAGE)
        await require_manager(db,principal)
        return out(row,events)
    if (events[-1].id if events else 0)!=payload.expected_event_id:
        raise ApiError('SCHEDULE_CHANGE_VERSION_CHANGED','排班审批版本已变化，请刷新后核对',409)
    from app.services.attendance_locks import protect
    await protect(db,row.employee_ids,row.start_date,row.end_date,neighbors=True)
    if payload.action=='enabled':
        source = await db.get(ScheduleCompliance, row.source_id)
        if not source or any(row.snapshot.get(key) != val for key,val in source_value(source).items()):
            raise service.conflict('原合规规则已有变化，请重新保存并核对排班审批版本。')
        people = list(await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids),
                                                              Employee.status.in_(('active','probation')))))
        if len(people) != len(row.employee_ids):
            raise service.conflict('员工已停用，请重新核对适用范围。')
        require_source_scope(source, people)
        choices = service.employee_choice_ids(row)
        if {shift.id for shift in await service.employee_shift_options(db, choices)} != choices:
            raise service.conflict('备选班次已停用或无法使用，请重新保存排班审批版本。')
        for other, _, members in await service.active_versions(db, row.start_date, row.end_date):
            if other.id != row.id and members.intersection(row.employee_ids):
                raise service.conflict('同一员工和日期已有启用的排班审批版本，请先核对原版本。')
    event=ScheduleChangeEvent(version_id=row.id,action=payload.action,actor_id=principal.user_id,reason=payload.reason.strip())
    db.add(event)
    await _recheck_manager_write(request,db,principal,SCHEDULE_APPROVAL_MANAGE)
    await require_manager(db,principal)
    await db.commit()
    return out(row,events+[event])
