"""班次保存、启停后的可见排班预警；复用既有周和周期口径。"""
from sqlalchemy import select
from app.models.attendance import ShiftSchedule
from app.services.employee_access import employee_access
from app.services import schedule_week, schedule_period


def pack(items):
    return dict(scope='visible_employees', total=len(items),
                exceeded=sum(row['status']=='exceeded' for row in items),
                needs_review=sum(row['status']!='ok' and row['status']!='exceeded' for row in items),
                items=items[:100], truncated=len(items)>100)


async def check(db, principal, shift_id):
    if not principal.has_permission('attendance:read'):
        return dict(pack([]),scope='not_checked',reason='当前账号没有考勤查看权限，工时预警未核对')
    await db.flush()
    versions=[row for row,_ in await schedule_week.candidates(db)]
    versions += [row for row,_ in await schedule_period.candidates(db)]
    if not versions:
        return pack([])
    access=await employee_access(db,principal)
    targets=(await db.execute(select(ShiftSchedule.employee_id,ShiftSchedule.work_date).where(
        ShiftSchedule.shift_id==shift_id,
        ShiftSchedule.employee_id.in_(access.employee_ids()),
        ShiftSchedule.work_date>=min(row.start_date for row in versions),
        ShiftSchedule.work_date<=max(row.end_date for row in versions),
    ))).all()
    items=[]
    for kind,service in [('weekly',schedule_week),('period',schedule_period)]:
        items.extend(dict(row,kind=kind) for row in await service.evaluate(db,targets))
    return pack(items)


async def enforce_shift_limits(db, shift_id):
    """共享班次可能影响其他部门。核对全部受影响排班，只返回通用提示。"""
    from app.services.schedule_hours_limit import enforce
    await db.flush()
    for service in (schedule_week, schedule_period):
        versions = [row for row, _ in await service.candidates(db)
                    if not isinstance(row.snapshot, dict) or row.snapshot.get('limit_action', 'warn') != 'warn']
        if not versions:
            continue
        targets = (await db.execute(select(ShiftSchedule.employee_id, ShiftSchedule.work_date).where(
            ShiftSchedule.shift_id == shift_id,
            ShiftSchedule.work_date.between(min(v.start_date for v in versions), max(v.end_date for v in versions)),
        ))).all()
        enforce(await service.evaluate(db, targets), shared_shift=True)
