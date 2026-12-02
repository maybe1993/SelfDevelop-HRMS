"""从有效打卡确定弹性班当天及相邻日期的工作段，供考勤核对共用。"""
from sqlalchemy import select

from app.models.attendance import AttendanceImportBatch, PunchRecord
from app.models.system import Employee
from app.services.attendance_calc import build_punches_by_employee
from app.services.punch_selection import from_record, shift_for_cards
from app.services.shift_definition import shift_from_row


def late_span(shift):
    limit, arrival = shift.latest_arrival, shift.selected_arrival
    return [(limit, arrival)] if limit is not None and arrival is not None and arrival > limit else []


async def leave_hits_previous_shift(db, leave, day, raw):
    from app.services.leave_work_minutes import LeaveInterval, leave_minutes_for_shift
    lookup = await for_schedule(db, {(leave.employee_id, day):raw})
    interval = LeaveInterval(leave.start_date, leave.end_date, leave.start_minute, leave.end_minute)
    return leave_minutes_for_shift(day, lookup(leave.employee_id, day), [interval]) > 0


async def for_schedule(db, schedule, *, proposed=None):
    """只为弹性班读取卡和已批准请假。补卡审核传入批准后的有效卡。"""
    flexible = {key: raw for key, raw in schedule.items() if raw and raw.shift_kind == 'flexible' and raw.punch_required}
    resolved = {}
    if flexible:
        from app.api.attendance_schedule import load_approved_leave_intervals
        from app.services import day_policies, day_policy_rules
        ids = {eid for eid, day in flexible}
        days = [day for eid, day in flexible]
        start, end = min(days), max(days)
        rows = (await db.execute(select(PunchRecord, AttendanceImportBatch.authenticated_device)
            .outerjoin(AttendanceImportBatch, AttendanceImportBatch.id == PunchRecord.import_batch_id)
            .where(PunchRecord.employee_id.in_(ids), PunchRecord.work_date.between(start, end),
                   PunchRecord.effective()).order_by(PunchRecord.id).execution_options(populate_existing=True))).all()
        cards = build_punches_by_employee([from_record(row, device) for row, device in rows])
        if proposed:
            key, replaced_id, additions = proposed
            cards[key] = [c for c in cards.get(key, []) if c.record_id != replaced_id] + additions
        leaves = await load_approved_leave_intervals(db, start, end, ids)
        policies = None
        for key, raw in flexible.items():
            eid, day = key
            try:
                model = shift_for_cards(day, shift_from_row(raw), cards.get(key, []), leaves.get(eid, []))
                if model.is_cross_day:
                    if policies is None:
                        policies = await day_policies.active(db)
                    employee = await db.get(Employee, eid)
                    for scene in ('schedule', 'punch'):
                        choice = day_policy_rules.choose(policies, employee, day, scene)
                        if not choice or choice[1].action != 'enabled':
                            raise ValueError('弹性班顺延后跨天，请先在考勤设置中核对排班和打卡的归属。')
                        await day_policies.references(db, choice[0].snapshot)
                resolved[key] = model
            except (ValueError, TypeError, KeyError) as error:
                resolved[key] = str(error)

    def lookup(eid, day):
        key = (eid, day)
        if key not in resolved:
            return shift_from_row(schedule[key])
        value = resolved[key]
        if isinstance(value, str):
            raise ValueError(value)
        return value
    return lookup
