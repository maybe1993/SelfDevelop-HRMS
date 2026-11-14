"""完整考勤周期的加班上限只读核对，不保存启用记录。"""
from datetime import date,timedelta
from fastapi import APIRouter
from pydantic import BaseModel,Field,StrictInt
from sqlalchemy import select
from app.api.deps import DbSession,CurrentPrincipal,NotFound
from app.api.rule_versions import require_manager
from app.models.attendance import ScheduleCompliance,AttendancePeriod
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources
from app.services.schedule_period_rules import period_snapshot,complete_window,check_period
from app.services import overtime_cap_preview as service,overtime_cap_rules as rules
from app.services.rule_versions import digest
router=APIRouter(prefix='/api/v1/attendance/settings/overtime-cap-preview',tags=['overtime-cap-preview'])


class PreviewIn(BaseModel):
    source_id:StrictInt=Field(gt=0)
    period_id:StrictInt=Field(gt=0)
    employee_ids:list[StrictInt]=Field(min_length=1,max_length=200)
    start_date:date
    end_date:date


@router.post('')
async def preview(payload:PreviewIn,db:DbSession,principal:CurrentPrincipal):
    await require_manager(db,principal);await lock_sources(db)
    source=await db.get(ScheduleCompliance,payload.source_id,populate_existing=True)
    if source is None or source.status!='active':raise NotFound('请先选择启用的合规来源，并填写周期加班上限')
    try:
        limit=rules.threshold(str(source.ot_block_hours) if source.ot_block_hours is not None else None)
        if payload.start_date<=date.min+timedelta(days=3) or payload.end_date>=date.max-timedelta(days=3):raise ValueError('日期过于接近系统日期边界，请重新选择')
        periods=(await db.scalars(select(AttendancePeriod).where(AttendancePeriod.status=='active'))).all()
        period=next((p for p in periods if p.id==payload.period_id),None)
        if period is None:raise ValueError('所选考勤周期不存在或已停用')
        basis=period_snapshot(period);complete_window(period,payload.start_date,payload.end_date)
    except (ValueError,TypeError,KeyError) as exc:raise NotFound(str(exc))
    ids=sorted(set(payload.employee_ids))
    employees={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(ids),Employee.status=='active'))).all()}
    if set(employees)!=set(ids):raise NotFound('员工不存在或已停用，请重新选择')
    result=await service.evaluate(db,employees,payload.start_date,payload.end_date,limit)
    for item in result['items']:
        try:check_period({'period':basis},periods,employees[item['employee_id']],payload.start_date,payload.end_date)
        except (ValueError,TypeError,KeyError) as exc:
            item['status']='needs_review';item['total_minutes']=None;item['issues'].append(str(exc))
    source_basis=dict(id=source.id,ot_block_hours=str(source.ot_block_hours),status=source.status)
    result.update(source_name=source.name,period_name=period.name,source_digest=digest(source_basis),period_digest=digest(basis))
    result['input_digest']=digest(result)
    return result
