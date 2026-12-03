"""仅明确启用范围的每周预警。资料未知不等同于未超标，按启用版本的方式处理。"""
from datetime import timedelta
from app.services.schedule_hours_limit import limit_action, enforce
from sqlalchemy import select
from app.models.schedule_week import ScheduleWeekVersion,ScheduleWeekEvent
from app.models.attendance import ShiftSchedule,AttendanceShift
from app.models.system import Employee
from app.services.rule_versions import digest
from app.services.schedule_week_rules import monday,threshold,summarize
from app.services.shift_definition import shift_from_row
from app.services.leave_work_minutes import work_intervals
from app.services import day_policies,day_policy_rules

def verify_scope(row):
    ids=row.employee_ids
    if not isinstance(ids,list) or not ids or any(type(i) is not int or i<1 for i in ids) or len(ids)!=len(set(ids)):
        raise ValueError('每周预警员工名单无法核对，请联系管理员')

def verify(row):
    verify_scope(row);v=row.snapshot
    if (not isinstance(v,dict) or not isinstance(v.get('name'),str) or not v['name'].strip() or
        row.start_date.weekday()!=0 or row.end_date.weekday()!=6 or row.end_date<row.start_date or
        v.get('employee_ids')!=row.employee_ids or v.get('start_date')!=str(row.start_date) or
        v.get('end_date')!=str(row.end_date) or v.get('source_id')!=row.source_id or
        v.get('method')!='schedule_day' or v.get('week_start')!='monday' or digest(v)!=row.digest):
        raise ValueError('每周预警版本无法核对，请联系管理员')
    limit_action(v)
    threshold(v.get('weekly_warn_hours'))

async def candidates(db):
    rows=(await db.scalars(select(ScheduleWeekVersion))).all()
    events=(await db.scalars(select(ScheduleWeekEvent).order_by(ScheduleWeekEvent.id))).all()
    latest={e.version_id:e for e in events}
    return [(r,latest[r.id]) for r in rows if r.id in latest and latest[r.id].action!='stopped']

async def evaluate(db,targets,*,proposed=None):
    keys=sorted({(eid,monday(day)) for eid,day in targets})
    if not keys:return []
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db);await db.flush()
    rules=await candidates(db)
    selected={}
    for eid,start in keys:
        end=start+timedelta(days=6);matches=[];error=None;blocking=False
        for row,event in rules:
            if row.start_date>end or row.end_date<start:continue
            try:verify_scope(row)
            except ValueError as exc:
                error=str(exc)
                blocking |= not isinstance(row.snapshot,dict) or row.snapshot.get("limit_action","warn") != "warn"
                continue
            if eid not in row.employee_ids:continue
            blocking |= not isinstance(row.snapshot,dict) or row.snapshot.get("limit_action","warn") != "warn"
            try:
                verify(row)
                if event.action!='enabled':raise ValueError('每周预警启停记录无法核对')
                matches.append((row,event))
            except (ValueError,TypeError,KeyError) as exc:error=str(exc)
        if len(matches)>1:error='同一周命中多个预警版本，请联系管理员核对'
        if matches or error:selected[(eid,start)]=(matches[0] if len(matches)==1 else None,error,blocking)
    if not selected:return []
    ids={eid for eid,_ in selected};a=min(d for _,d in selected);b=max(d for _,d in selected)+timedelta(days=6)
    employees={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(ids)))).all()}
    schedules=(await db.scalars(select(ShiftSchedule).execution_options(populate_existing=True).where(ShiftSchedule.employee_id.in_(ids),ShiftSchedule.work_date>=a,ShiftSchedule.work_date<=b))).all()
    mapping={(r.employee_id,r.work_date):r.shift_id for r in schedules}
    if proposed:
        mapping.update(proposed)
    shifts={r.id:r for r in (await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_(set(mapping.values()))).execution_options(populate_existing=True))).all()}
    ownership=None;ownership_error=None;result=[]
    for (eid,start),(pair,error,blocking) in selected.items():
        emp=employees.get(eid);issues=[];refs=[];values=[];unverified=False
        if error:issues.append(error)
        row,event=pair if pair else (None,None)
        for offset in range(7):
            day=start+timedelta(days=offset);shift_id=mapping.get((eid,day));value=None
            try:
                if error:raise ValueError('预警版本资料待核对')
                if shift_id is None:raise ValueError(f'{day} 尚未排班')
                shift=shifts.get(shift_id)
                if shift is None or shift.status!='active':raise ValueError(f'{day} 班次不存在或已停用')
                normalized=shift_from_row(shift);segments=work_intervals(normalized)
                if any(x<0 or y>1440 for x,y in segments):
                    if ownership is None and ownership_error is None:
                        try:
                            versions,events=await day_policies.load(db)
                            versions=[v for v in versions if not isinstance(v.snapshot,dict) or v.snapshot.get('scenario')=='schedule']
                            events=[e for e in events if e.version_id in {v.id for v in versions}]
                            ownership=day_policy_rules.windows(versions,events)
                        except (ValueError,TypeError,KeyError) as exc:ownership_error=str(exc)
                    if ownership_error:raise ValueError('跨夜排班归属资料无法核对，请到考勤设置处理')
                    chosen=day_policy_rules.choose(ownership,emp,day,'schedule') if emp else None
                    if not chosen or chosen[1].action!='enabled':raise ValueError(f'{day} 跨夜班需先明确启用排班日归属方案')
                    plan,plan_event=chosen;day_policy_rules.supported(plan.snapshot)
                    await day_policies.references(db,plan.snapshot)
                    refs.append(dict(date=str(day),version_id=plan.id,event_id=plan_event.id,digest=plan.digest))
                value=sum(y-x for x,y in segments)
            except (ValueError,TypeError,KeyError) as exc:
                issues.append(str(exc))
                unverified |= shift_id is not None
            values.append(value)
        if row is None:
            item=dict(status='needs_review',known_minutes=None,threshold_minutes=None,missing_days=7,known_hours=None,threshold_hours=None)
        else:item=summarize(values,threshold(row.snapshot['weekly_warn_hours']),issues)
        item.update(limit_action="block" if blocking else "warn", unverified=bool(error) or unverified,
                    employee_id=eid,employee_name=emp.name if emp else '选定员工',employee_no=emp.employee_no if emp else '',
                    start_date=str(start),end_date=str(start+timedelta(days=6)),issues=list(dict.fromkeys(issues)),ownership_refs=refs,
                    rule_name=row.snapshot['name'] if row else '待核对的每周预警版本',rule_version=row.version if row else None,version_id=row.id if row else None,event_id=event.id if event else None)
        item['message']=('已核对的排班净工时已超过每周预警值，请核对安排' if item['status']=='exceeded' else
                         '本周排班已齐，净工时未超过每周预警值' if item['status']=='ok' else '本周排班资料尚未齐全或无法核对，暂不能确认是否超时')
        result.append(item)
    return result

async def saved_warnings(db,targets,*,proposed=None):
    rows = await evaluate(db, targets, proposed=proposed)
    enforce(rows)
    return [row for row in rows if row['status'] != 'ok']
