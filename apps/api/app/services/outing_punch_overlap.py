"""外出与普通出勤所选打卡的时段核对；不写出勤、异常或工资。"""
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.models.attendance import (
    DailyAttendance, AttendanceShift, ShiftSchedule, PunchRecord, AttendanceImportBatch,
)
from app.models.system import Employee
from app.services import outing_execution
from app.services.attendance_calc import build_punches_by_employee, days_in_range, pair_punches, summarize_day
from app.services.attendance_freshness import lock_sources, events, row_status
from app.services.attendance_inputs import signatures, digest
from app.services.attendance_rules import PunchRule
from app.services.leave_work_minutes import leave_intervals_on_axis, leave_minutes_for_shift, work_intervals
from app.services.overtime_intervals import merge, subtract
from app.services.punch_selection import from_record, regular_selection, shift_for_cards
from app.services.public_outing_versions import ids as checked_ids
from app.services.shift_definition import shift_from_row

ALGORITHM = 'outing-punch-overlap-preview-v1'
MESSAGE = '时段覆盖核对，尚未改变出勤和异常。外出独立覆盖不是可增加出勤；参数后单列分钟仍单独展示，不改变日报、月报、工资或调休。'
METRICS = ('actual_minutes', 'punch_work_minutes', 'outing_coverage_minutes',
           'overlap_minutes', 'outing_non_overlap_minutes', 'outing_minutes')


def intersect(left, right):
    return merge([(max(a, x), min(b, y)) for a, b in left for x, y in right])


def minutes(spans):
    return sum(b - a for a, b in spans)


def checked_day(day, row, shift_row, cards, leaves, expected_outing):
    """只用普通日报共用的选卡结果；区分班内覆盖和含班外的原出勤。"""
    shift = shift_for_cards(day, shift_from_row(shift_row), cards, leaves)
    work = work_intervals(shift)
    if shift.is_cross_day or not work or any(a < 0 or b > 1440 for a, b in work):
        raise ValueError('首批只核对当天工作班，跨夜或休息班请另行核对')
    leave_minutes = leave_minutes_for_shift(day, shift, leaves)
    selected, bounds, selection = regular_selection(cards, day, shift, leaves, leave_minutes)
    if not isinstance(row.punch_selection_basis, (list, type(None))) or (row.punch_selection_basis or []) != selection:
        raise ValueError('原日报选卡依据无法核对，请正常重算后再核对')
    if not shift.punch_required:
        raise ValueError("该班次按排班时刻计普通出勤，无法从日报选出真实打卡来核对重叠")
    start, end = pair_punches(selected)
    if start is None or end is None:
        raise ValueError('缺少一侧或两侧打卡，不能推定外出替代缺卡')
    if not 0 <= start < end <= 1440:
        raise ValueError('打卡无法组成有效的当天区间，请HR核对')
    result = summarize_day(
        work_date=day, rows=selected, shift=shift,
        rule=PunchRule(late_tolerance=shift_row.late_tolerance_minutes,
                       early_tolerance=shift_row.early_tolerance_minutes),
        leave_minutes=leave_minutes, expected_bounds=bounds, leave_intervals=leave_intervals_on_axis(day, leaves),
    )
    original = (row.actual_minutes, row.standard_minutes, row.late_minutes,
                row.early_leave_minutes, row.is_missing_punch, row.is_absent, row.leave_minutes)
    rebuilt = (result.actual_minutes, result.standard_minutes, result.late_minutes,
               result.early_minutes, result.missing_punch, result.absent, result.leave_minutes)
    if original != rebuilt:
        raise ValueError('原出勤或异常与所选打卡不一致，请正常重算后再核对')
    basis = expected_outing['basis']
    coverage = basis['coverage']
    outing = coverage['intervals']
    if (not isinstance(outing, list) or any(not isinstance(v, list) or len(v) != 2
            or any(type(n) is not int for n in v) or not 0 <= v[0] < v[1] <= 1440 for v in outing)):
        raise ValueError('外出覆盖区间无法核对')
    outing = merge(outing)
    if minutes(outing) != coverage['candidate_minutes']:
        raise ValueError('外出覆盖与候选分钟不一致')
    spans = [(start,end)]
    if shift.irregular:
        from app.services.irregular_attendance import pairs
        spans, pending = pairs(shift, ((p.punch_minute,p.punch_type) for p in selected))
        if pending:raise ValueError("有打卡尚未配对，请先核对后查看重叠时段")
    punch = intersect(spans, work)
    overlap = intersect(punch, outing)
    independent = subtract(outing, punch)
    return dict(
        actual_minutes=row.actual_minutes, punch_work_minutes=minutes(punch),
        outing_coverage_minutes=minutes(outing), overlap_minutes=minutes(overlap),
        outing_non_overlap_minutes=minutes(independent), outing_minutes=row.outing_minutes,
        intervals=dict(work=work, punch=punch, outing=outing, overlap=overlap,
                       outing_non_overlap=independent),
        selected_cards=[dict(id=c.record_id, source=c.source_system, side=c.punch_type,
                             minute=c.punch_minute) for c in selected],
        selection_basis=selection, calculation=basis['calculation'],
        source_references=coverage['sources'], leave_sources=coverage['leave_sources'],
        original_exceptions=dict(late_minutes=row.late_minutes, early_leave_minutes=row.early_leave_minutes,
                                 is_missing_punch=row.is_missing_punch, is_absent=row.is_absent),
    )


async def preview(db, *, version_id, expected_digest, expected_event_id, employee_ids, start_date, end_date):
    # 与来源写入共用事务闸门，整个只读生成期间不能拼接新旧资料。
    await lock_sources(db)
    employee_ids = checked_ids(employee_ids)
    if end_date < start_date or (end_date - start_date).days > 30:
        raise ValueError('请选择最多31天的有效排班日期')
    rows, _, latest = await outing_execution.load(db)
    chosen = next((r for r, e in outing_execution.current(rows, latest) if r.id == version_id), None)
    event = latest.get(version_id)
    if chosen is None or chosen.digest != expected_digest or event is None or event.id != expected_event_id or event.action != 'enabled':
        raise ValueError('所选计时方案未启用、已暂停、被接替或启停记录已变化，请重新选择')
    if not set(employee_ids) <= set(chosen.employee_ids) or not chosen.start_date <= start_date <= end_date <= chosen.end_date:
        raise ValueError('员工或日期超出所选计时方案，不能扩大核对范围')
    # 人员资料修改未必经考勤入口；共享行锁保持本方案整个固定范围的人事依据一致。
    await db.execute(select(Employee).where(Employee.id.in_(chosen.employee_ids))
                     .order_by(Employee.id).with_for_update(read=True))
    await outing_execution.references(db, chosen)
    people = (await db.scalars(select(Employee).where(Employee.id.in_(employee_ids))
                              .order_by(Employee.id).execution_options(populate_existing=True))).all()
    if {e.id for e in people} != set(employee_ids):
        raise ValueError('员工资料无法核对')
    inputs, _, assignments, outings, trips = await signatures(
        db, employee_ids, start_date, end_date, with_assignments=True, with_outing=True, with_trip=True)
    changes = await events(db, employee_ids, start_date, end_date)
    daily = (await db.scalars(select(DailyAttendance).where(
        DailyAttendance.employee_id.in_(employee_ids), DailyAttendance.work_date.between(start_date, end_date)
    ).execution_options(populate_existing=True))).all()
    daily_map = {(r.employee_id, r.work_date): r for r in daily}
    schedules = (await db.scalars(select(ShiftSchedule).where(
        ShiftSchedule.employee_id.in_(employee_ids), ShiftSchedule.work_date.between(start_date, end_date)
    ).execution_options(populate_existing=True))).all()
    shifts = (await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_({s.shift_id for s in schedules}))
                              .execution_options(populate_existing=True))).all()
    shift_map = {r.id: r for r in shifts}
    schedule_map = {(r.employee_id, r.work_date): shift_map.get(r.shift_id) for r in schedules}
    raw_cards = (await db.execute(select(PunchRecord, AttendanceImportBatch.authenticated_device)
        .outerjoin(AttendanceImportBatch, PunchRecord.import_batch_id == AttendanceImportBatch.id)
        .where(PunchRecord.employee_id.in_(employee_ids), PunchRecord.work_date.between(start_date, end_date),
               PunchRecord.effective()).execution_options(populate_existing=True))).all()
    groups = build_punches_by_employee([from_record(c, device) for c, device in raw_cards])
    from app.api.attendance_schedule import load_approved_leave_intervals
    leaves = await load_approved_leave_intervals(db, start_date, end_date, employee_ids)
    items = []
    for person in people:
        days = []
        for day in days_in_range(start_date, end_date):
            key = (person.id, day); row = daily_map.get(key)
            value = dict(date=str(day), status='needs_review', issues=[],
                         **{k: None for k in METRICS})
            try:
                if row is None:
                    raise ValueError('尚无正常重算的日报，请先核对并重算')
                warning = row_status(row, changes, inputs, assignments, outings, trips)
                if warning:
                    raise ValueError(warning)
                expected = outings.get(key)
                if not expected or expected.get('error') or expected['basis']['execution_version_id'] != version_id:
                    raise ValueError('该日缺少与所选方案一致的外出依据')
                shift = schedule_map.get(key)
                if shift is None or shift.status != 'active':
                    raise ValueError('缺少有效排班，请先排班并重算')
                value.update(checked_day(day, row, shift, groups.get(key, []), leaves.get(person.id, []), expected),
                             status='ready')
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                value.update({k: None for k in METRICS}); value['issues'] = [str(exc)]
            days.append(value)
        ready = all(d['status'] == 'ready' for d in days)
        items.append(dict(employee_id=person.id, employee_name=person.name, employee_no=person.employee_no,
                          status='ready' if ready else 'needs_review', days=days,
                          totals={k: sum(d[k] for d in days) for k in METRICS} if ready else None))
    complete = all(r['status'] == 'ready' for r in items)
    scheme = dict(id=chosen.id, name=chosen.name, digest=chosen.digest, event_id=event.id,
                  rule_version_id=chosen.rule_version_id, day_version_id=chosen.day_version_id,
                  day_event_id=chosen.day_event_id)
    result = dict(preview_only=True, algorithm=ALGORITHM, scheme=scheme, employee_ids=employee_ids,
                  start_date=str(start_date), end_date=str(end_date), message=MESSAGE, items=items,
                  totals={k: sum(r['totals'][k] for r in items) for k in METRICS} if complete else None)
    result['input_digest'] = digest(dict(result=result, daily=[
        [r.id, r.employee_id, str(r.work_date), r.input_signature, r.calculated_at,
         r.actual_minutes, r.outing_minutes, r.outing_basis, r.punch_selection_basis] for r in sorted(daily, key=lambda r:r.id)]))
    result['as_of'] = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
    return result
