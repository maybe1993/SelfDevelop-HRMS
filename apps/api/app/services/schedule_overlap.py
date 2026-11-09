"""相邻排班使用实际时间核对，不改变考勤日期归属或工时。"""
from datetime import date
from sqlalchemy import select
from app.models.attendance import AttendanceShift, ShiftSchedule
from app.models.system import Employee
from app.models.schedule_overlap import ScheduleOverlapVersion, ScheduleOverlapEvent
from app.services.rule_versions import digest
from app.services.shift_definition import shift_from_row
from app.api.auth import ApiError


def span(shift):
    if not shift.segments:
        return None
    return min(s.start_minute for s in shift.segments), max(s.end_minute for s in shift.segments)


def overlaps(left, right):
    a,b=span(left),span(right)
    return bool(a and b and min(a[1],1440+b[1])>max(a[0],1440+b[0]))


def verify_scope(row):
    ids=row.employee_ids
    if not isinstance(ids,list) or not ids or any(type(i) is not int or i<1 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('排班检查版本的员工名单无法核对，请联系管理员核对版本资料')


def verify(row):
    verify_scope(row)
    value=row.snapshot
    if (not isinstance(value,dict) or not isinstance(value.get('name'),str) or not value['name'].strip() or
        value.get('no_overlap_consecutive_days') is not True or digest(value)!=row.digest or value.get('employee_ids')!=row.employee_ids or
        value.get('start_date')!=str(row.start_date) or value.get('end_date')!=str(row.end_date) or
        value.get('method')!='whole_shift' or value.get('touching_allowed') is not True or
        value.get('source_id')!=row.source_id or row.end_date<row.start_date or
        not row.employee_ids or any(type(i) is not int or i<1 for i in row.employee_ids)):
        raise ValueError('排班重叠检查版本无法核对，请联系 HR 核对版本资料')


async def enabled(db):
    rows=(await db.scalars(select(ScheduleOverlapVersion))).all()
    events=(await db.scalars(select(ScheduleOverlapEvent).order_by(ScheduleOverlapEvent.id))).all()
    latest={e.version_id:e for e in events}
    return [r for r in rows if r.id in latest and latest[r.id].action=='enabled']


async def reject(db, message):
    await db.rollback()
    raise ApiError('SCHEDULE_OVERLAP',message+'；本次整笔未保存',409)


async def check(db, changes, *, versions=None):
    """changes 为整批操作的最终排班；相邻未修改排班仍从库中读取。"""
    if not changes:
        return
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    rules=await enabled(db) if versions is None else versions
    pairs={(eid,date.fromordinal(n)) for eid,day in changes
           for n in (day.toordinal()-1,day.toordinal()) if date.min.toordinal()<=n<date.max.toordinal()}
    checks=[]
    try:
        for eid,day in sorted(pairs):
            following=date.fromordinal(day.toordinal()+1)
            matched=[]
            for row in rules:
                if row.start_date>following or row.end_date<day:
                    continue
                verify_scope(row)
                if eid in row.employee_ids:
                    matched.append(row)
            if not matched:
                continue
            for row in matched:verify(row)
            checks.append((eid,day,following,matched[0]))
        if not checks:
            return
        ids={x[0] for x in checks};first=min(x[1] for x in checks);last=max(x[2] for x in checks)
        people={e.id:f'{e.name}（{e.employee_no}）' for e in (await db.scalars(
            select(Employee).where(Employee.id.in_(ids)))).all()}
        rows=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(ids),
            ShiftSchedule.work_date>=first,ShiftSchedule.work_date<=last))).all()
        final={(r.employee_id,r.work_date):r.shift_id for r in rows};final.update(changes)
        shift_ids=set(final.values())
        shifts={s.id:s for s in (await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_(shift_ids)))).all()}
        for eid,day,following,rule in checks:
            left,right=final.get((eid,day)),final.get((eid,following))
            if left is None or right is None:
                continue
            if left not in shifts or right not in shifts:
                raise ValueError('相邻排班引用的班次不存在，请先核对班次资料')
            if overlaps(shift_from_row(shifts[left]),shift_from_row(shifts[right])):
                raise ValueError(f'{people.get(eid,"选定员工")} 在 {day} 与 {following} 的班次时间重叠，请调整排班（{rule.snapshot["name"]}·第{rule.version}版）')
    except (ValueError,TypeError,KeyError) as exc:
        await reject(db,str(exc))


async def check_existing(db,row):
    ids=row.employee_ids
    rows=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(ids),
        ShiftSchedule.work_date>=row.start_date,ShiftSchedule.work_date<=row.end_date))).all()
    await check(db,{(s.employee_id,s.work_date):s.shift_id for s in rows},versions=[row])


async def check_shift(db,shift_id):
    rows=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.shift_id==shift_id))).all()
    await check(db,{(s.employee_id,s.work_date):s.shift_id for s in rows})
