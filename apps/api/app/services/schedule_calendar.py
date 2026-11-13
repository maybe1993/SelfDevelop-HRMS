"""明确员工与日期的日历排班限制；仅检查，不自动排班。"""
from sqlalchemy import select
from app.models.attendance import WorkCalendar, HolidayCalendar, AttendanceShift, ShiftSchedule
from app.models.system import Employee
from app.models.schedule_calendar import ScheduleCalendarVersion, ScheduleCalendarEvent
from app.services.rule_versions import digest
from app.services.shift_definition import shift_from_row
from app.services import schedule_calendar_rules as rules, day_policies, day_policy_rules
from app.api.auth import ApiError


def verify_scope(row):
    ids=row.employee_ids
    if not isinstance(ids,list) or not ids or any(type(i) is not int or i<1 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('日历限制版本的员工名单无法核对，请联系管理员')


def verify(row):
    verify_scope(row)
    value=row.snapshot
    if (not isinstance(value,dict) or digest(value)!=row.digest or
        value.get('employee_ids')!=row.employee_ids or value.get('source_id')!=row.source_id or
        value.get('calendar_id')!=row.calendar_id or value.get('start_date')!=str(row.start_date) or
        value.get('end_date')!=str(row.end_date) or not isinstance(value.get('name'),str) or not value['name'].strip()):
        raise ValueError('日历限制版本资料无法核对，请联系管理员')
    rules.verify_frozen(value,row.start_date,row.end_date,row.calendar_id)


async def basis(db,calendar_id,start,end):
    calendar=await db.get(WorkCalendar,calendar_id,populate_existing=True)
    if calendar is None:raise ValueError('指定的工作日历不存在，请重新核对')
    holidays=(await db.scalars(select(HolidayCalendar).where(HolidayCalendar.holiday_date>=start,
        HolidayCalendar.holiday_date<=end).execution_options(populate_existing=True))).all()
    return rules.capture(calendar,holidays,start,end)


async def verify_current(db,row):
    verify(row)
    if await basis(db,row.calendar_id,row.start_date,row.end_date)!=row.snapshot['calendar_basis']:
        raise ValueError('日历依据已变化，请HR重新生成逐日预览、另存版本并启用；原排班保留')


async def candidates(db):
    rows=(await db.scalars(select(ScheduleCalendarVersion))).all()
    events=(await db.scalars(select(ScheduleCalendarEvent).order_by(ScheduleCalendarEvent.id))).all()
    latest={e.version_id:e for e in events}
    return [(r,latest[r.id]) for r in rows if r.id in latest and latest[r.id].action!='stopped']


async def reject(db,message):
    await db.rollback()
    raise ApiError('SCHEDULE_CALENDAR_RESTRICTION',message+'；本次整笔未保存',409)


async def check(db,changes,*,versions=None):
    if not changes:return
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await db.flush()
    choices=await candidates(db) if versions is None else [(r,None) for r in versions]
    verified=set();ownership=None
    try:
        for (eid,day),shift_id in sorted(changes.items()):
            matched=[]
            for row,event in choices:
                if not row.start_date<=day<=row.end_date:continue
                verify_scope(row)
                if eid not in row.employee_ids:continue
                if event is not None and event.action!='enabled':raise ValueError('日历限制启停记录无法核对，请联系管理员')
                if row.id not in verified:
                    await verify_current(db,row);verified.add(row.id)
                matched.append(row)
            if not matched:continue
            if len(matched)>1:raise ValueError('同一员工和日期命中多个日历限制版本，请HR核对')
            row=matched[0]
            if shift_id is None:continue
            shift=await db.get(AttendanceShift,shift_id,populate_existing=True)
            if shift is None:raise ValueError('排班引用的班次不存在，请核对')
            normalized=shift_from_row(shift)
            if normalized.is_cross_day:
                if ownership is None:
                    plans,events=await day_policies.load(db)
                    plans=[v for v in plans if not isinstance(v.snapshot,dict) or v.snapshot.get('scenario')=='schedule']
                    ownership=day_policy_rules.windows(plans,[e for e in events if e.version_id in {v.id for v in plans}])
                emp=await db.get(Employee,eid)
                chosen=day_policy_rules.choose(ownership,emp,day,'schedule') if emp else None
                if not chosen or chosen[1].action!='enabled':raise ValueError(f'{day} 跨夜班需先明确启用排班日归属方案')
                plan,_=chosen;day_policy_rules.supported(plan.snapshot)
                if plan.snapshot.get('method')!='schedule_day':raise ValueError('跨夜班需按排班日归属核对')
                await day_policies.references(db,plan.snapshot)
            item=row.snapshot['calendar_basis']['days'][(day-row.start_date).days]
            if normalized.segments and row.snapshot.get('ot_day_rest_only',False) and item['kind'] in ('rest','holiday'):
                from app.services.schedule_overtime_rest import check_work
                await check_work(db,row,eid,day)
            if normalized.segments and rules.restricted(item['kind'],row.snapshot):
                label='节假日' if item['kind']=='holiday' else '日历休息日'
                raise ValueError(f'{day} 有排班违反{label}禁止排工作班的限制，请调整排班')
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        await reject(db,str(exc))


async def check_existing(db,row):
    await verify_current(db,row)
    from app.services.schedule_overtime_rest import check_existing as check_overtime
    await check_overtime(db,row)
    schedules=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(row.employee_ids),
        ShiftSchedule.work_date>=row.start_date,ShiftSchedule.work_date<=row.end_date))).all()
    await check(db,{(s.employee_id,s.work_date):s.shift_id for s in schedules},versions=[row])


async def check_shift(db,shift_id):
    await db.flush()
    schedules=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.shift_id==shift_id))).all()
    await check(db,{(s.employee_id,s.work_date):s.shift_id for s in schedules})
