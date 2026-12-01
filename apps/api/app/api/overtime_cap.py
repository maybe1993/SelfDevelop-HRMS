"""周期加班申请上限的核对、保存版本与明确启停。"""
from datetime import date
from fastapi import APIRouter, Request
from pydantic import BaseModel,Field,StrictInt
from sqlalchemy import select,func
from app.api.auth import ApiError
from app.api.deps import DbSession,CurrentPrincipal,NotFound
from app.api.rule_versions import require_manager, _recheck_manager_write
from app.api.overtime_cap_preview import PreviewIn,preview as source_preview
from app.models.overtime_cap import OvertimeCapVersion,OvertimeCapEvent
from app.models.attendance import ScheduleCompliance,AttendancePeriod
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from app.services.schedule_period_rules import period_snapshot,check_period
from app.services.rule_versions import digest
from app.services import overtime_cap as service
router=APIRouter(prefix='/api/v1/attendance/settings/overtime-cap-versions',tags=['overtime-cap'])


def out(row,events):
 own=[e for e in events if e.version_id==row.id];issue=None
 try:service.verify(row)
 except (ValueError,TypeError,KeyError) as exc:issue=str(exc)
 if own and own[-1].action not in ('enabled','stopped'):issue='启停记录待核对，请联系HR'
 v=row.snapshot if isinstance(row.snapshot,dict) else {}
 return dict(id=row.id,version=row.version,name=v.get('name','待核对的上限版本'),source_id=row.source_id,
   period_name=v.get('period_name'),ot_block_hours=v.get('ot_block_hours'),data_issue=issue,
   start_date=str(row.start_date),end_date=str(row.end_date),employee_ids=row.employee_ids if not issue else [],
   state=own[-1].action if own else 'preview_only',event_id=own[-1].id if own else 0,
   saved_review=v.get('review',[]),history=[dict(action=e.action,at=e.created_at.isoformat(),actor_id=e.actor_id,reason=e.reason) for e in own])


async def staff(db,row):
 service.verify(row)
 employees={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids)))).all()}
 if set(employees)!=set(row.employee_ids):raise ValueError('上限版本中的员工资料无法核对')
 return employees


@router.get('')
async def listing(db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal)
 rows=(await db.scalars(select(OvertimeCapVersion).order_by(OvertimeCapVersion.id.desc()))).all()
 events=(await db.scalars(select(OvertimeCapEvent).order_by(OvertimeCapEvent.id))).all()
 periods=(await db.scalars(select(AttendancePeriod).where(AttendancePeriod.status=='active'))).all()
 result=[]
 for row in rows:
  item=out(row,events)
  try:
   for emp in (await staff(db,row)).values():check_period(row.snapshot,periods,emp,row.start_date,row.end_date)
  except (ValueError,TypeError,KeyError) as exc:item['basis_issue']=str(exc)
  result.append(item)
 return result


@router.post('/preview')
async def preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
 result=await source_preview(payload,db,principal)
 result['review_digest']=service.review_digest(result)
 return result

class CreateIn(PreviewIn):
 expected_review_digest:str=Field(pattern='^[a-f0-9]{64}$')


@router.post('',status_code=201)
async def create(payload:CreateIn,request:Request,db:DbSession,principal:CurrentPrincipal):
 result=await preview(PreviewIn(**payload.model_dump(exclude={'expected_review_digest'})),db,principal)
 if result['review_digest']!=payload.expected_review_digest:raise NotFound('核对后资料已变化，请重新生成预览；版本未保存')
 source=await db.get(ScheduleCompliance,payload.source_id,populate_existing=True)
 period=await db.get(AttendancePeriod,payload.period_id,populate_existing=True)
 ids=sorted(set(payload.employee_ids))
 value=dict(policy=service.POLICY,source_id=source.id,name=source.name,ot_block_hours=str(source.ot_block_hours),
   period=period_snapshot(period),period_name=period.name,employee_ids=ids,start_date=str(payload.start_date),end_date=str(payload.end_date),
   reviewed_at=result['as_of'],review_digest=result['review_digest'],
   review=[{k:i[k] for k in ('employee_id','status','known_minutes','total_minutes','threshold_minutes','issues')} for i in result['items']])
 version=1+(await db.scalar(select(func.max(OvertimeCapVersion.version)).where(OvertimeCapVersion.source_id==source.id)) or 0)
 row=OvertimeCapVersion(source_id=source.id,version=version,start_date=payload.start_date,end_date=payload.end_date,
   employee_ids=ids,snapshot=value,digest=digest(value),created_by=principal.user_id)
 db.add(row)
 await _recheck_manager_write(request,db,principal)
 await db.commit();return out(row,[])


@router.post('/{version_id}/preview')
async def version_preview(version_id:int,db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal);await lock_sources(db)
 row=await db.get(OvertimeCapVersion,version_id,populate_existing=True)
 if row is None:raise NotFound('加班上限版本不存在')
 try:return await service.review(db,row,await staff(db,row))
 except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))

class ActionIn(BaseModel):
 expected_event_id:StrictInt=Field(ge=0)
 expected_review_digest:str|None=Field(default=None,pattern='^[a-f0-9]{64}$')
 action:str=Field(pattern='^(enabled|stopped)$')
 reason:str=Field(min_length=1,max_length=300)


@router.post('/{version_id}/action')
async def action(version_id:int,payload:ActionIn,request:Request,db:DbSession,principal:CurrentPrincipal):
 await require_manager(db,principal);await lock_sources(db)
 if not payload.reason.strip():raise NotFound('请填写启停原因')
 row=await db.get(OvertimeCapVersion,version_id,populate_existing=True)
 if row is None:raise NotFound('加班上限版本不存在')
 events=(await db.scalars(select(OvertimeCapEvent).where(OvertimeCapEvent.version_id==row.id).order_by(OvertimeCapEvent.id))).all()
 if events and events[-1].action==payload.action:
  await _recheck_manager_write(request,db,principal)
  return out(row,events)
 if (events[-1].id if events else 0)!=payload.expected_event_id:raise ApiError('OVERTIME_CAP_VERSION_CHANGED','上限版本启停已变化，请刷新；本次未保存',409)
 if payload.action=='enabled':
  try:
   result=await service.review(db,row,await staff(db,row))
   if result['review_digest']!=payload.expected_review_digest:raise ValueError('核对后资料已变化，请重新核对后启用')
   if any(i['total_minutes'] is None for i in result['items']):raise ValueError('仍有员工资料待核对，请处理后重新核对，暂不能启用')
   for other,event in await service.candidates(db):
    if other.id==row.id or row.start_date>other.end_date or row.end_date<other.start_date:continue
    service.verify_scope(other)
    if set(row.employee_ids)&set(other.employee_ids):raise ValueError('同一员工和日期已有加班上限版本，请先停止原版本；本次未启用')
  except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
 event=OvertimeCapEvent(version_id=row.id,action=payload.action,actor_id=principal.user_id,reason=payload.reason.strip())
 db.add(event)
 await _recheck_manager_write(request,db,principal)
 await db.commit();return out(row,events+[event])
