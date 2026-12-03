"""排班合规中另行保存并启用修改每周预警版本。"""
from datetime import date
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy import select,func
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal,DbSession,NotFound
from app.api.rule_versions import require_manager, _recheck_manager_write
from app.models.attendance import ScheduleCompliance
from app.models.system import Employee
from app.models.schedule_week import ScheduleWeekVersion,ScheduleWeekEvent
from app.services.attendance_freshness import lock_sources
from app.services import schedule_week as service
from app.services.rule_versions import digest

router=APIRouter(prefix='/api/v1/attendance/settings/weekly-warning-versions',tags=['schedule-week-warning'])


def source_value(row):
    return dict(source_id=row.id,name=row.name,status=row.status,
                weekly_warn_hours=str(row.weekly_warn_hours) if row.weekly_warn_hours is not None else None)


def out(row,events):
    own=[e for e in events if e.version_id==row.id]
    issue=None
    try:service.verify(row)
    except (ValueError,TypeError,KeyError) as exc:issue=str(exc)
    if own and own[-1].action not in ('enabled','stopped'):
        issue='排班每周预警的启停记录无法核对，请联系管理员'
    name=row.snapshot.get('name') if isinstance(row.snapshot,dict) else None
    return dict(id=row.id,source_id=row.source_id,version=row.version,name=name if isinstance(name,str) else '待核对的每周预警版本',
        limit_action=row.snapshot.get("limit_action", "warn") if isinstance(row.snapshot,dict) else None,
        data_issue=issue,weekly_warn_hours=row.snapshot.get('weekly_warn_hours') if isinstance(row.snapshot,dict) else None,
        start_date=str(row.start_date),end_date=str(row.end_date),employee_ids=row.employee_ids if not issue else [],
        state=own[-1].action if own else 'preview_only',event_id=own[-1].id if own else 0,
        history=[dict(action=e.action,at=e.created_at.isoformat(),actor_id=e.actor_id,reason=e.reason) for e in own])


@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    rows=(await db.scalars(select(ScheduleWeekVersion).order_by(ScheduleWeekVersion.id.desc()))).all()
    events=(await db.scalars(select(ScheduleWeekEvent).order_by(ScheduleWeekEvent.id))).all()
    return [out(r,events) for r in rows]


@router.get('/sources/{source_id}')
async def source(source_id:int,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    row=await db.get(ScheduleCompliance,source_id)
    if row is None:raise NotFound('合规规则不存在，请刷新')
    return dict(digest=digest(source_value(row)))


class CreateIn(BaseModel):
    limit_action: Literal["warn", "block"] = "warn"
    source_id:StrictInt=Field(gt=0)
    expected_digest:str=Field(pattern='^[a-f0-9]{64}$')
    start_date:date
    end_date:date
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=2000)


@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    await lock_sources(db)
    source=await db.get(ScheduleCompliance,payload.source_id)
    if source is None or source.status!='active':
        raise NotFound('请先选择启用的合规规则，并核对每周排班工时预警')
    try:service.threshold(str(source.weekly_warn_hours) if source.weekly_warn_hours is not None else None)
    except ValueError as exc:raise NotFound(str(exc))
    value=source_value(source)
    if digest(value)!=payload.expected_digest:raise NotFound('合规规则已变化，请刷新后核对')
    if payload.end_date<payload.start_date or (payload.end_date-payload.start_date).days>370:
        raise NotFound('请按先后填写日期，单次最长371天')
    if payload.start_date.weekday()!=0 or payload.end_date.weekday()!=6:
        raise NotFound('请按完整周保存：开始日期为周一，结束日期为周日')
    ids=sorted(set(payload.employee_ids))
    found=set((await db.scalars(select(Employee.id).where(Employee.id.in_(ids),Employee.status=='active'))).all())
    if found!=set(ids):raise NotFound('员工不存在或已停用，请刷新后选择')
    version=1+(await db.scalar(select(func.max(ScheduleWeekVersion.version)).where(
        ScheduleWeekVersion.source_id==source.id)) or 0)
    value.update(limit_action=payload.limit_action,employee_ids=ids,start_date=str(payload.start_date),end_date=str(payload.end_date),
                 method='schedule_day',week_start='monday')
    row=ScheduleWeekVersion(source_id=source.id,version=version,start_date=payload.start_date,
        end_date=payload.end_date,employee_ids=ids,snapshot=value,digest=digest(value),created_by=principal.user_id)
    db.add(row)
    await _recheck_manager_write(request,db,principal)
    await db.commit()
    return out(row,[])


class ActionIn(BaseModel):
    expected_event_id:StrictInt=Field(ge=0)
    action:str=Field(pattern='^(enabled|stopped)$')
    reason:str=Field(min_length=1,max_length=300)


@router.post('/{version_id}/action')
async def action(version_id:int,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    if not payload.reason.strip():raise NotFound('请填写操作原因')
    await lock_sources(db)
    row=await db.get(ScheduleWeekVersion,version_id)
    if row is None:raise NotFound('每周预警版本不存在')
    try:service.verify(row)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
    events=(await db.scalars(select(ScheduleWeekEvent).where(
        ScheduleWeekEvent.version_id==row.id).order_by(ScheduleWeekEvent.id))).all()
    if events and events[-1].action==payload.action:
        await _recheck_manager_write(request,db,principal)
        return out(row,events)
    if (events[-1].id if events else 0)!=payload.expected_event_id:
        raise ApiError('WEEK_WARNING_VERSION_CHANGED','每周预警版本已变化，请刷新后核对',409)
    from app.services.attendance_locks import protect
    await protect(db,row.employee_ids,row.start_date,row.end_date)
    if payload.action=='enabled':
        for other,event in await service.candidates(db):
            if other.id==row.id or row.start_date>other.end_date or row.end_date<other.start_date:
                continue
            try:
                service.verify_scope(other)
            except ValueError as exc:raise NotFound(str(exc))
            if set(row.employee_ids).intersection(other.employee_ids):
                if event.action!='enabled':raise NotFound('每周预警启停记录无法核对，请联系管理员')
                raise ApiError('WEEK_WARNING_VERSION_CONFLICT','同一员工和日期已有启用的每周预警版本，请先核对或停止原版本',409)
    event=ScheduleWeekEvent(version_id=row.id,action=payload.action,actor_id=principal.user_id,reason=payload.reason.strip())
    db.add(event)
    await _recheck_manager_write(request,db,principal)
    await db.commit()
    return out(row,events+[event])
