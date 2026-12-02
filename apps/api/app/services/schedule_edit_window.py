"""排班保存时使用明确启用的期限版本；历史设置不自动接入。"""
import json
from datetime import datetime,timezone
from sqlalchemy import select
from app.models.attendance import ShiftSchedule
from app.models.system import Employee
from app.models.schedule_edit import ScheduleEditVersion,ScheduleEditEvent
from app.services.rule_versions import digest
from app.services.schedule_edit_window_rules import SUPPORTED,TIMEZONE,operation_day,earliest_date,validate_parameter
from app.api.auth import ApiError


def now_utc():
    return datetime.now(timezone.utc)


def verify_scope(row):
    ids=row.employee_ids
    if not isinstance(ids,list) or not ids or any(type(i) is not int or i<1 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('排班期限版本的员工名单无法核对，请联系管理员')


def verify(row):
    verify_scope(row);v=row.snapshot
    if (not isinstance(v,dict) or not isinstance(v.get('name'),str) or not v['name'].strip() or
        v.get('edit_window') not in SUPPORTED or v.get('timezone')!=TIMEZONE or v.get('method')!='schedule_day' or
        v.get('source_id')!=row.source_id or v.get('employee_ids')!=row.employee_ids or
        v.get('start_date')!=str(row.start_date) or v.get('end_date')!=str(row.end_date) or
        row.end_date<row.start_date or digest(v)!=row.digest):
        raise ValueError('排班期限版本无法核对，请联系管理员核对版本资料')
    validate_parameter(v['edit_window'],v.get('edit_window_days'))


async def candidates(db):
    rows=(await db.scalars(select(ScheduleEditVersion))).all()
    events=(await db.scalars(select(ScheduleEditEvent).order_by(ScheduleEditEvent.id))).all()
    latest={e.version_id:e for e in events}
    return [(r,latest[r.id]) for r in rows if r.id in latest and latest[r.id].action!='stopped']


async def reject(db,message):
    await db.rollback()
    raise ApiError('SCHEDULE_EDIT_WINDOW',message+'；本次整笔未保存',409)


async def check(db,targets):
    targets=sorted(set(targets))
    if not targets:return
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    rules=await candidates(db)
    if not rules:return
    moment=now_utc()
    try:
        for row,event in rules:
            relevant=[(eid,day) for eid,day in targets if row.start_date<=day<=row.end_date]
            if not relevant:continue
            verify_scope(row)
            own=[(eid,day) for eid,day in relevant if eid in row.employee_ids]
            if not own:continue
            verify(row)
            if event.action!='enabled':raise ValueError('排班期限的启停记录无法核对，请联系管理员')
            today=operation_day(moment,row.snapshot['timezone'])
            earliest=earliest_date(today,row.snapshot['edit_window'],row.snapshot.get('edit_window_days'))
            for eid,day in own:
                if day<earliest:
                    emp=await db.get(Employee,eid)
                    name=f'{emp.name}（{emp.employee_no}）' if emp else '选定员工'
                    raise ValueError(f'{name} 的 {day} 排班已超过修改期限，当前最早可改日期为 {earliest}（按上海日期 {today} 核对，{row.snapshot["name"]}·第{row.version}版）。如需处理，请由 HR 填写原因停止该期限检查后再安排')
    except (ValueError,TypeError,KeyError) as exc:
        await reject(db,str(exc))


async def check_shift(db,shift_id):
    rows=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.shift_id==shift_id))).all()
    await check(db,[(r.employee_id,r.work_date) for r in rows])


def affects_attendance(row,payload):
    fields=('start_minute','end_minute','start_day_offset','end_day_offset','break_start_minute',
            'break_end_minute','late_tolerance_minutes','early_tolerance_minutes','shift_kind','flexible_minutes')
    if getattr(row,'punch_required',True) != getattr(payload,'punch_required',True):return True
    if row.status!='active' or any(getattr(row,k)!=getattr(payload,k) for k in fields):return True
    try:segments=json.loads(row.segments_json) if row.segments_json else None
    except (ValueError,TypeError):return True
    return (segments or None)!=(payload.segments or None)
