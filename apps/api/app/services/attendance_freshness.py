"""请假影响范围、考勤计算依据与草稿工资引用；不改已锁金额。"""
import hashlib
import json
from datetime import timedelta
from sqlalchemy import select, text
from app.core.employment_dates import employment_day
from app.models.attendance import AttendanceChange, DailyAttendance, ShiftSchedule, AttendanceShift
from app.models.system import Employee


class AttendanceInputError(ValueError):
    pass


async def lock_sources(db):
    # 计算/算薪与排班、班次、节假日、导入共用闸门，先于员工锁。
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('hrms-attendance-inputs'))"))


async def lock_employees(db, ids, *, no_key=False):
    return (await db.execute(select(Employee).where(Employee.id.in_(set(ids))).order_by(
        Employee.id).with_for_update(key_share=no_key).execution_options(populate_existing=True))).scalars().all()


async def lock_payroll_key(db, key):
    await db.execute(text('SELECT pg_advisory_xact_lock(hashtext(:key))'), {'key': 'payroll:' + key})


async def leave_changed(db, row):
    from app.services.attendance_locks import protect_leave
    await protect_leave(db, row)
    # 工作日按排班起始日归属；前一晚的夜班也可能受到影响。
    start = row.start_date
    end = row.end_date - timedelta(days=1) if row.end_minute == 0 else row.end_date
    previous = start - timedelta(days=1)
    shift = (await db.execute(select(AttendanceShift).join(
        ShiftSchedule, ShiftSchedule.shift_id == AttendanceShift.id).where(
        ShiftSchedule.employee_id == row.employee_id, ShiftSchedule.work_date == previous))).scalar_one_or_none()
    old = (await db.execute(select(DailyAttendance).where(
        DailyAttendance.employee_id == row.employee_id, DailyAttendance.work_date == previous))).scalar_one_or_none()
    if shift is None and old and old.shift_id:
        shift = await db.get(AttendanceShift, old.shift_id)
    affects_previous = old is not None and shift is None
    if shift:
        from app.services.actual_attendance_shifts import leave_hits_previous_shift
        try:
            affects_previous = await leave_hits_previous_shift(db, row, previous, shift)
        except (ValueError, KeyError, TypeError):
            affects_previous = old is not None
    if affects_previous:
        start = previous
    db.add(AttendanceChange(employee_id=row.employee_id, start_date=start, end_date=max(start,end),
                            leave_record_id=row.id, reason='请假记录已变化，请重新计算考勤'))
    await db.flush()



async def events(db, ids, start, end):
    return (await db.execute(select(AttendanceChange).where(
        AttendanceChange.employee_id.in_(ids), AttendanceChange.start_date <= end,
        AttendanceChange.end_date >= start))).scalars().all()


def revision(changes, employee_id, day):
    return max((c.id for c in changes if c.employee_id == employee_id and c.start_date <= day <= c.end_date), default=0)


def row_status(row, changes, inputs=None, assignments=None, outings=None, trips=None, exempts=None, public=None):
    from app.services.exempt_attendance_result import invalid
    if invalid(row):return '处理后的考勤结果或依据无法核对，请重新计算'
    if row.basis_event_id is None:
        return '旧考勤尚未核对计算依据，请重新计算'
    if row.basis_event_id != revision(changes, row.employee_id, row.work_date):
        return '请假或加班已变化，请重新计算考勤'
    if row.input_signature is None:
        return '旧考勤尚未核对输入资料，请重新计算'
    if inputs is not None and row.input_signature != inputs.get((row.employee_id,row.work_date)):
        return '排班、班次、节假日、打卡、豁免或计算规则已变化，请重新计算考勤'
    if assignments is not None:
        expected=assignments.get((row.employee_id,row.work_date))
        actual=getattr(row,'day_ownership_basis',None)
        if expected:
            if expected.get('error') or expected.get('errors') or not isinstance(actual,dict) or any(actual.get(k)!=v for k,v in expected.items()):
                return '考勤归属依据无法核对，请重新计算考勤'
        elif actual is not None:
            return '考勤归属依据已变化，请重新计算考勤'
    if outings is not None:
        expected=outings.get((row.employee_id,row.work_date))
        if expected:
            if expected.get('error') or row.outing_minutes!=expected.get('minutes') or row.outing_basis!=expected.get('basis'):
                return '外出单列分钟或依据需要重新核对，请重新计算考勤'
        elif row.outing_minutes is not None or row.outing_basis is not None:
            return '外出计时方案引用无法核对，请重新计算考勤'
    if trips is not None:
        expected=trips.get((row.employee_id,row.work_date))
        if expected:
            if expected.get('error') or row.trip_minutes!=expected.get('minutes') or row.trip_basis!=expected.get('basis'):
                return '出差单列分钟或依据需要重新核对，请重新计算考勤'
        elif row.trip_minutes is not None or row.trip_basis is not None:
            return '出差计时方案引用无法核对，请重新计算考勤'
    if exempts is not None:
        expected=exempts.get((row.employee_id,row.work_date))
        if expected:
            if expected.get('error'):return '豁免考勤方案需要重新核对，请补齐资料后重新计算'
            from app.services.exempt_attendance_result import calculate
            try:value,basis=calculate(row,expected)
            except (ValueError,TypeError,KeyError,AttributeError):return '豁免考勤依据无法核对，请重新计算'
            if row.exempt_result!=value or row.exempt_basis!=basis:
                return '豁免后的考勤结果或采用方案已变化，请重新计算'
        elif getattr(row,'exempt_result',None) is not None or getattr(row,'exempt_basis',None) is not None:
            return '该日豁免结果缺少当前启用方案，请重新核对'
    if public is not None:
        expected=public.get((row.employee_id,row.work_date))
        if expected:
            if expected.get('error'):return '公出出勤方案需要重新核对，请补齐资料后重新计算'
            from app.services.public_attendance_result import calculate
            try:value,basis=calculate(row,expected)
            except (ValueError,TypeError,KeyError,AttributeError):return '公出出勤依据无法核对，请重新计算'
            if row.public_result!=value or row.public_basis!=basis:return '公出处理后的出勤或采用方案已变化，请重新计算'
        elif getattr(row,'public_result',None) is not None or getattr(row,'public_basis',None) is not None:
            return '该日公出出勤缺少当前启用方案，请重新核对'
    return None


async def status(db, ids, start, end):
    rows = (await db.execute(select(DailyAttendance).where(
        DailyAttendance.employee_id.in_(ids), DailyAttendance.work_date >= start,
        DailyAttendance.work_date <= end).execution_options(populate_existing=True))).scalars().all()
    changes = await events(db, ids, start, end)
    from app.services.attendance_inputs import active_keys, signatures
    if any(r.basis_event_id is not None and r.input_signature is not None for r in rows):
        inputs,active,assignments,outings,trips,exempts,public=await signatures(
            db,ids,start,end,with_assignments=True,with_outing=True,with_trip=True,with_exempt=True,with_public=True)
    else:
        # 这些日报已缺原有依据，无须重新生成摘要才能判为待重算。保留无日报日期的核对。
        active = await active_keys(db,ids,start,end)
        inputs=assignments=outings=trips=exempts=public=None
    pending = {}
    for r in rows:
        reason=row_status(r,changes,inputs,assignments,outings,trips,exempts,public)
        if reason:pending[(r.employee_id,r.work_date)]=reason
    from app.services.attendance_closing_execution import binding_status
    pending.update(await binding_status(db, rows))
    present = {(r.employee_id,r.work_date) for r in rows}
    for key in active-present:
        pending[key]='已有排班或打卡，该日期尚无考勤结果，请重新计算'
    for c in changes:
        day = max(start,c.start_date)
        while day <= min(end,c.end_date):
            if (c.employee_id,day) not in present:
                pending[(c.employee_id,day)] = '请假或加班已变化，该日期尚无考勤结果，请重新计算'
            day += timedelta(days=1)
    return rows, pending


FIELDS = ('id','work_date','basis_event_id','input_signature','shift_id','standard_minutes','actual_minutes',
          'workday_ot_minutes','restday_ot_minutes','holiday_ot_minutes','late_minutes',
          'early_leave_minutes','is_absent','is_missing_punch','exceptions','leave_minutes','rule_version')


async def snapshot(db, employee_id, start, end, *, next_step="重新试算工资", previous_work_ranges=()):
    rows,pending = await status(db,[employee_id],start,end)
    employee = await db.get(Employee, employee_id)
    from app.services.employment_cutoffs import cutoff, work_range, workday_allowed
    try:
        new_cutoff = cutoff(employee) if employee is not None else None
        first_new, last_new = work_range(employee,start,end) if new_cutoff else (start,end)
        if new_cutoff:
            def included(day):
                return workday_allowed(employee, day) or any(a <= day <= b for a, b in previous_work_ranges)
            rows = [row for row in rows if included(row.work_date)]
            pending = {key:value for key,value in pending.items() if included(key[1])}
    except ValueError as exc:
        raise AttendanceInputError(str(exc)) from None
    if pending:
        first = min(day for _,day in pending)
        if any(r.work_date==first and (r.closing_result is not None or r.closing_basis is not None) for r in rows):
            raise AttendanceInputError(f'{first}：{pending[(employee_id,first)]}；之后{next_step}')
        raise AttendanceInputError(f'{first}的考勤需要重新计算。请先在考勤工作台重算，再{next_step}')
    if not rows and not (new_cutoff and first_new > last_new):
        raise AttendanceInputError(f'本期间尚无考勤结果，请先完成考勤计算，再{next_step}')
    first, last = start, end
    if employee.hire_date:
        first = max(first, employment_day(employee.hire_date))
    if employee.leave_date:
        last = min(last, employment_day(employee.leave_date))
    present = {r.work_date for r in rows}
    for day, through in (*previous_work_ranges, (first, last)):
        while day <= through:
            if day not in present:
                raise AttendanceInputError(f'{day}缺少考勤结果，请先补齐在职期间每天的工作班或休息班并重算，再{next_step}')
            day += timedelta(days=1)
    values = [[str(getattr(r,k)) for k in FIELDS] for r in sorted(rows,key=lambda r:r.work_date)]
    # 未使用新方案的旧结果保持原摘要；新依据亦参与工资与月报引用核对。
    for value,row in zip(values,sorted(rows,key=lambda r:r.work_date)):
        if row.day_ownership_basis is not None:
            value.append(json.dumps(row.day_ownership_basis,sort_keys=True,ensure_ascii=False))
        if row.outing_basis is not None or row.outing_minutes is not None:
            value.append(json.dumps([row.outing_minutes,row.outing_basis],sort_keys=True,ensure_ascii=False))
        if row.trip_basis is not None or row.trip_minutes is not None:
            value.append(json.dumps([row.trip_minutes,row.trip_basis],sort_keys=True,ensure_ascii=False))
        if row.exempt_result is not None or row.exempt_basis is not None:
            value.append(json.dumps([row.exempt_result,row.exempt_basis],sort_keys=True,ensure_ascii=False))
        if row.public_result is not None or row.public_basis is not None:
            value.append(json.dumps([row.public_result,row.public_basis],sort_keys=True,ensure_ascii=False))
        if row.closing_result is not None or row.closing_basis is not None:
            value.append(json.dumps([row.closing_result,row.closing_basis],sort_keys=True,ensure_ascii=False))
    result={'version':2,'digest':hashlib.sha256(json.dumps(values).encode()).hexdigest(),'days':len(rows)}
    if new_cutoff is not None:
        result['employment_cutoff'] = new_cutoff
    exempt_rows=[row for row in rows if row.exempt_result is not None]
    if exempt_rows:
        result['exempt_attendance']={
            'version':1,'days':len(exempt_rows),
            'actual_minutes':sum(row.exempt_result['actual_minutes'] for row in exempt_rows),
            'exempt_leave_minutes':sum(row.exempt_basis['coverage']['exempt_leave_minutes'] for row in exempt_rows),
            'deducted_leave_minutes':sum(row.exempt_result['leave_minutes'] for row in exempt_rows),
        }
    public_rows=[row for row in rows if row.public_result is not None]
    if public_rows:
        result['public_attendance']=dict(version=1,processing_kind='public',days=len(public_rows),
            actual_minutes=sum(row.public_result['actual_minutes'] for row in public_rows),
            public_minutes=sum(row.public_basis['day']['coverage']['public_minutes'] for row in public_rows),
            exempt_leave_minutes=sum(row.public_basis['day']['coverage']['exempt_leave_minutes'] for row in public_rows),
            deducted_leave_minutes=sum(row.public_result['leave_minutes'] for row in public_rows),
            unproved_minutes=sum(row.public_result['unproved_minutes'] for row in public_rows))
    closed=[r for r in rows if r.closing_result is not None]
    if closed:
        coverages=[r.closing_basis['evidence']['source']['coverage'] for r in closed]
        result['closing_attendance']=dict(version=1,processing_kind='closing',days=len(closed),
            actual_minutes=sum(r.closing_result['actual_minutes'] for r in closed),
            absent_minutes=sum(r.closing_result['absent_minutes'] for r in closed),
            public_minutes=sum(c['public_minutes'] for c in coverages),
            exempt_leave_minutes=sum(c['exempt_leave_minutes'] for c in coverages),
            deducted_leave_minutes=sum(r.closing_result['leave_minutes'] for r in closed))
    return result


async def detail_status(db, detail, start, end):
    if not detail.attendance_snapshot:
        return '旧工资草稿没有保存考勤依据，请重新试算后再锁定'
    try:
        current = await snapshot(db,detail.employee_id,start,end)
    except AttendanceInputError as exc:
        return str(exc)
    rows,_ = await status(db,[detail.employee_id],start,end)
    from app.services.employment_cutoffs import filter_work_rows
    try:
        rows = await filter_work_rows(db, rows)
    except ValueError as exc:
        return str(exc)
    from app.services.exempt_attendance_result import display
    unresolved=[r for r in rows if display(r)['is_missing_punch'] and getattr(r,'closing_result',None) is None]
    if unresolved:
        first=min(r.work_date for r in unresolved)
        return f'{first}仍缺卡，请先补卡；最终仍无法补齐时，请在考勤锁定中核对缺卡时间并确认，再重新试算工资'
    if current != detail.attendance_snapshot:
        return '试算后考勤已变化，请重新试算工资，确认后再锁定'
    return None


async def checked_snapshot(db, *args):
    try:
        return await snapshot(db,*args)
    except AttendanceInputError as exc:
        await db.rollback()
        from app.api.auth import ApiError
        raise ApiError('ATTENDANCE_NOT_CURRENT',str(exc),status=409)
