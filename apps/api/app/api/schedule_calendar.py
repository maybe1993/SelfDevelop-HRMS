"""先核对逐日依据，再另存并明确启用日历限制。"""
from datetime import date
from fastapi import APIRouter, Request
from pydantic import BaseModel,Field,StrictInt
from sqlalchemy import select,func
from app.api.auth import ApiError
from app.api.deps import CurrentPrincipal,DbSession,NotFound
from app.api.rule_versions import require_manager, _recheck_manager_write
from app.models.attendance import ScheduleCompliance,WorkCalendar
from app.models.system import Employee
from app.models.schedule_calendar import ScheduleCalendarVersion,ScheduleCalendarEvent
from app.services.attendance_freshness import lock_sources
from app.services import schedule_calendar as service, schedule_calendar_rules as rules
from app.services.rule_versions import digest

router=APIRouter(prefix='/api/v1/attendance/settings/calendar-restriction-versions',tags=['schedule-calendar'])


class PreviewIn(BaseModel):
    source_id:StrictInt=Field(gt=0)
    calendar_id:StrictInt=Field(gt=0)
    start_date:date
    end_date:date
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=2000)


class CreateIn(PreviewIn):
    expected_source_digest:str=Field(pattern='^[a-f0-9]{64}$')
    expected_basis_digest:str=Field(pattern='^[a-f0-9]{64}$')


async def prepare(db,payload):
    source=await db.get(ScheduleCompliance,payload.source_id,populate_existing=True)
    if source is None or source.status!='active' or not(source.rest_day_no_rest_shift or source.holiday_no_rest_shift or source.ot_day_rest_only):
        raise ValueError('请先在启用的合规规则中选择日历工作班限制，或休息日、节假日有已批准加班时只排休息班')
    rules.dates(payload.start_date,payload.end_date)
    ids=sorted(set(payload.employee_ids))
    found=set((await db.scalars(select(Employee.id).where(Employee.id.in_(ids),Employee.status=='active'))).all())
    if found!=set(ids):raise ValueError('员工不存在或已停用，请刷新选择')
    value=dict(source_id=source.id,name=source.name,status=source.status,
        rest_day_no_rest_shift=source.rest_day_no_rest_shift,holiday_no_rest_shift=source.holiday_no_rest_shift,
        ot_day_rest_only=source.ot_day_rest_only)
    checksum=digest(value)
    basis=await service.basis(db,payload.calendar_id,payload.start_date,payload.end_date)
    calendar=await db.get(WorkCalendar,payload.calendar_id)
    value.update(calendar_id=payload.calendar_id,calendar_name=calendar.name,employee_ids=ids,
        start_date=str(payload.start_date),end_date=str(payload.end_date),method='schedule_day',
        blocked_shift_kind='work',calendar_basis=basis,overtime_day_kinds=['rest','holiday'])
    return value,checksum,digest(basis)


def preview_out(value,checksum,basis_checksum):
    return dict(source_digest=checksum,basis_digest=basis_checksum,days=[dict(**d,
        restricted=bool(rules.restricted(d['kind'],value)),
        overtime_rest_only=bool(value.get('ot_day_rest_only',False) and d['kind'] in ('rest','holiday')))
        for d in value['calendar_basis']['days']])


async def out(db,row,events):
    own=[e for e in events if e.version_id==row.id];issue=None;basis_issue=None
    try:service.verify(row)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:issue=str(exc)
    if not issue:
        try:await service.verify_current(db,row)
        except (ValueError,TypeError,KeyError,AttributeError) as exc:basis_issue=str(exc)
    value=row.snapshot if isinstance(row.snapshot,dict) else {}
    return dict(id=row.id,source_id=row.source_id,calendar_id=row.calendar_id,version=row.version,
        name=value.get('name','待核对的日历限制'),calendar_name=value.get('calendar_name','待核对的日历'),
        employee_ids=row.employee_ids if not issue else [],start_date=str(row.start_date),end_date=str(row.end_date),
        data_issue=issue,basis_issue=basis_issue,state=own[-1].action if own else 'preview_only',event_id=own[-1].id if own else 0,
        history=[dict(action=e.action,at=e.created_at.isoformat(),actor_id=e.actor_id,reason=e.reason) for e in own])


@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    rows=(await db.scalars(select(ScheduleCalendarVersion).order_by(ScheduleCalendarVersion.id.desc()))).all()
    events=(await db.scalars(select(ScheduleCalendarEvent).order_by(ScheduleCalendarEvent.id))).all()
    return [await out(db,r,events) for r in rows]


@router.post('/preview')
async def preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal);await lock_sources(db)
    try:value,checksum,basis_checksum=await prepare(db,payload)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
    return preview_out(value,checksum,basis_checksum)


@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal);await lock_sources(db)
    try:value,checksum,basis_checksum=await prepare(db,payload)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
    if checksum!=payload.expected_source_digest or basis_checksum!=payload.expected_basis_digest:
        raise ApiError('CALENDAR_PREVIEW_CHANGED','规则或日历依据已变化，请重新生成逐日预览后核对',409)
    version=1+(await db.scalar(select(func.max(ScheduleCalendarVersion.version)).where(
        ScheduleCalendarVersion.source_id==payload.source_id)) or 0)
    row=ScheduleCalendarVersion(source_id=payload.source_id,calendar_id=payload.calendar_id,version=version,
        start_date=payload.start_date,end_date=payload.end_date,employee_ids=value['employee_ids'],
        snapshot=value,digest=digest(value),created_by=principal.user_id)
    db.add(row)
    await _recheck_manager_write(request,db,principal)
    await db.commit()
    return await out(db,row,[])


@router.get('/{version_id}/preview')
async def saved_preview(version_id:int,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal)
    row=await db.get(ScheduleCalendarVersion,version_id)
    if row is None:raise NotFound('日历限制版本不存在')
    try:service.verify(row)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
    return preview_out(row.snapshot,'',digest(row.snapshot['calendar_basis']))


class ActionIn(BaseModel):
    expected_event_id:StrictInt=Field(ge=0)
    action:str=Field(pattern='^(enabled|stopped)$')
    reason:str=Field(min_length=1,max_length=300)


@router.post('/{version_id}/action')
async def action(version_id:int,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal);await lock_sources(db)
    if not payload.reason.strip():raise NotFound('请填写操作原因')
    row=await db.get(ScheduleCalendarVersion,version_id)
    if row is None:raise NotFound('日历限制版本不存在')
    try:service.verify(row)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
    events=(await db.scalars(select(ScheduleCalendarEvent).where(ScheduleCalendarEvent.version_id==row.id).order_by(ScheduleCalendarEvent.id))).all()
    last=events[-1] if events else None
    if (last.id if last else 0)!=payload.expected_event_id:
        raise ApiError('CALENDAR_VERSION_CHANGED','日历限制状态已变化，请刷新核对',409)
    from app.services.attendance_locks import protect
    await protect(db,row.employee_ids,row.start_date,row.end_date,neighbors=True)
    if payload.action=='enabled':
        for other,_ in await service.candidates(db):
            if other.id==row.id or row.start_date>other.end_date or row.end_date<other.start_date:continue
            try:service.verify_scope(other)
            except ValueError as exc:await service.reject(db,str(exc))
            if set(row.employee_ids)&set(other.employee_ids):
                raise ApiError('CALENDAR_VERSION_CONFLICT','同一员工和日期已有启用的日历限制，请先停止原版本',409)
        try:await service.check_existing(db,row)
        except (ValueError,TypeError,KeyError) as exc:await service.reject(db,str(exc))
    if last and last.action==payload.action:
        await _recheck_manager_write(request,db,principal)
        return await out(db,row,events)
    event=ScheduleCalendarEvent(version_id=row.id,action=payload.action,actor_id=principal.user_id,reason=payload.reason.strip())
    db.add(event)
    await _recheck_manager_write(request,db,principal)
    await db.commit()
    return await out(db,row,events+[event])
