"""统一期间锁定的缺卡核对准备；只读，不另建结账记录，也不改变现有结果。"""
from datetime import date, timedelta
from types import SimpleNamespace
import json
from sqlalchemy import select
from app.core.employment_dates import employment_day
from app.models.system import Employee
from app.services.attendance_closing_result import projected
from app.services.exempt_attendance_result import original, display
from app.services.rule_versions import digest

POLICY = 'attendance-lock-closing-review-v3'


def expected_original(day, raw_shift, cards, leaves, day_type=None, *, effective_shift=None,
                      time_context=None, time_leave=None, person_rule=None):
    """复算现有普通日报字段，用于识别人工调整，不把调整当成可覆盖的旧结果。"""
    from app.services.attendance_calc import summarize_day
    from dataclasses import replace
    from app.services.attendance_rules import punch_rule_for_shift
    from app.services.shift_definition import shift_from_row
    from app.services.leave_work_minutes import LeaveInterval, leave_minutes_for_shift, leave_intervals_on_axis
    from app.services.punch_selection import regular_selection
    shift = effective_shift or shift_from_row(raw_shift)
    if day_type is not None:
        if raw_shift.shift_kind == 'rest' and day_type != 'holiday':
            day_type = 'rest'
        shift = replace(shift, day_type=day_type)
    intervals = [LeaveInterval(r.start_date, r.end_date, r.start_minute, r.end_minute) for r in leaves]
    leave_minutes = leave_minutes_for_shift(day, shift, intervals)
    selected, bounds, _ = regular_selection(cards, day, shift, intervals, leave_minutes)
    value = summarize_day(work_date=day, rows=selected, shift=shift,
        rule=punch_rule_for_shift(raw_shift, person_rule),
        is_holiday=day_type == 'holiday', leave_minutes=leave_minutes, expected_bounds=bounds,
        leave_intervals=leave_intervals_on_axis(day, intervals), time_context=time_context, time_leave=time_leave)
    if cards and not selected:
        value.missing_punch = False
    return original(value)


def _dates(start, end):
    return [start + timedelta(days=n) for n in range((end-start).days+1)]


def _raw(row):
    from app.services.attendance_closing_execution import DISPLAY_ONLY_FIELDS
    values = {c.name:getattr(row,c.name) for c in row.__table__.columns if c.name not in DISPLAY_ONLY_FIELDS}
    if values.get('normal_time_basis') is None:
        values.pop('normal_time_basis', None)
    return json.loads(json.dumps(values, default=str))


async def prepare(db, employee_ids, start, end):
    """确认将来必须重做本核对并比较依据；当前只返回预览和内部准备资料。"""
    if (type(start) is not date or type(end) is not date or start <= date.min+timedelta(days=2)
            or end >= date.max-timedelta(days=2) or not 0 <= (end-start).days <= 370):
        raise ValueError('请按先后选择有效日期，单次最多371天')
    if (not isinstance(employee_ids,list) or not employee_ids or len(employee_ids)>2000
            or any(type(eid) is not int or eid <= 0 for eid in employee_ids)):
        raise ValueError('请选择需要核对的员工')
    ids = sorted(set(employee_ids))
    from app.services.attendance_freshness import lock_sources, events, row_status
    await lock_sources(db)
    people = (await db.scalars(select(Employee).where(Employee.id.in_(ids)).order_by(Employee.id)
                              .with_for_update()
                              .execution_options(populate_existing=True))).all()
    if [p.id for p in people] != ids:
        raise ValueError('选定员工不存在，请刷新名单')
    keys = set(); employee_ranges=[]
    for person in people:
        first = max(start,employment_day(person.hire_date)) if person.hire_date else start
        last = min(end,employment_day(person.leave_date)) if person.leave_date else end
        if first <= last:
            keys.update((person.id,day) for day in _dates(first,last))
            employee_ranges.append(dict(employee_id=person.id,start_date=str(first),end_date=str(last)))
        else:
            raise ValueError(f'员工{person.employee_no}在所选期间没有在职日期，请核对')
    if not keys:
        raise ValueError('选定员工在本期间没有在职日期，请核对员工和日期')
    from app.models.attendance import DailyAttendance
    rows = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id.in_(ids),
        DailyAttendance.work_date.between(start,end)).order_by(DailyAttendance.employee_id,DailyAttendance.work_date)
        .execution_options(populate_existing=True))).all()
    by_day = {(r.employee_id,r.work_date):r for r in rows}
    changes = await events(db,ids,start,end)
    from app.services.attendance_inputs import signatures
    inputs,_,assignments,outings,trips,exempts,public = await signatures(db,ids,start,end,
        with_assignments=True,with_outing=True,with_trip=True,with_exempt=True,with_public=True)
    from app.services.attendance_locks import active
    locks = await active(db)
    plain = keys-set(public)
    ordinary = {}; ordinary_error = None; ordinary_digest = None
    if plain:
        from app.services.public_attendance_context import evaluate_version
        try:
            ordinary,ordinary_digest = await evaluate_version(db,SimpleNamespace(
                employee_ids=ids,start_date=start,end_date=end),{},keys=plain,closing_review=True)
        except ValueError as exc:
            ordinary_error = str(exc).replace('请假缺少可信批准来源','请假没有可核对的批准记录，请先核对原申请')
        except (TypeError,KeyError,AttributeError):
            ordinary_error = '批准来源资料不完整，请先核对原申请和生效记录'
    details = []; basis_days = []
    for person in people:
        for eid,day in sorted(k for k in keys if k[0] == person.id):
            row = by_day.get((eid,day));issues=[];value=None;coverage=None;source=None
            current = display(row) if row is not None else None
            if row is None:
                issues.append('缺少该日考勤结果，请先补齐排班并重算')
            else:
                message = row_status(row,changes,inputs,assignments,outings,trips,exempts,public)
                if message:issues.append(message)
                if getattr(row,'closing_result',None) is not None or getattr(row,'closing_basis',None) is not None:
                    issues.append('该日仍有原锁定的核定结果，请先核对并有原因解锁，不能重复覆盖')
            if any(eid in locked.employee_ids and locked.start_date <= day <= locked.end_date for locked,_ in locks):
                issues.append('该日已锁定，原结果保留；如需重新核定，请先填写原因解锁')
            entry = public.get((eid,day))
            if entry is None:
                entry = ordinary.get((eid,day))
                if ordinary_error:issues.append(ordinary_error)
                if entry and row is not None:
                    expected = entry['closing_original']
                    if any(original(row)[k] != expected[k] for k in expected if k != 'exceptions'):
                        issues.append('原考勤与现行计算方式不一致，可能尚未重算或已人工调整；现有结果保留，请先核对')
                    if entry['cross_day'] and not exempts.get((eid,day)):
                        selected = assignments.get((eid,day),{}).get('versions',[])
                        methods = {v['scenario']:v.get('method') for v in selected if v.get('action') == 'enabled'}
                        if methods.get('schedule') != 'schedule_day' or (entry.get('needs_punch_ownership',True) and methods.get('punch') != 'provided_work_date'):
                            issues.append('跨夜结账须先在考勤设置启用排班日归属和按报送考勤日归属的打卡方案')
            if entry:
                if entry.get('error'):issues.append(entry['error'])
                elif not issues:
                    try:
                        source = entry['day']
                        value = projected(source)
                    except (ValueError,TypeError,KeyError,AttributeError) as exc:issues.append(str(exc))
            elif not issues:
                issues.append('该日出勤依据不完整，请先核对')
            details.append(dict(employee_id=eid,employee_no=person.employee_no,employee_name=person.name,
                date=str(day),issues=list(dict.fromkeys(issues)),scheduled_minutes=value['scheduled_minutes'] if value else None,
                actual_minutes=value['actual_minutes'] if value else None,
                deducted_leave_minutes=value['deducted_leave_minutes'] if value else None,
                pending_makeup_minutes=value['absent_minutes'] if value else None,
                projected_absent_minutes=value['absent_minutes'] if value else None,
                current_result=current))
            basis_days.append(dict(employee_id=eid,date=str(day),original=_raw(row) if row is not None else None,
                input_signature=inputs.get((eid,day)),source=source,
                tolerances=entry.get('tolerances') if entry else None,projected_result=value))
            if entry and 'alert_tolerances' in entry:
                basis_days[-1]['alert_tolerances'] = entry['alert_tolerances']
    complete = all(not r['issues'] for r in details)
    from app.services.attendance_closing_execution import employee_context
    basis = dict(policy=POLICY,employee_ids=ids,start_date=str(start),end_date=str(end),
        employees={str(p.id):employee_context(p) for p in people},
        ordinary_digest=ordinary_digest,days=basis_days,rows=details)
    token = digest(basis) if complete else None
    preview = dict(policy=POLICY,complete=complete,preview_token=token,total=len(details),
        employee_ids=ids,employee_ranges=employee_ranges,start_date=str(start),end_date=str(end),
        issue_days=sum(bool(r['issues']) for r in details),
        first_issue=next((dict(employee_no=r['employee_no'],date=r['date'],message=r['issues'][0]) for r in details if r['issues']),None),
        total_projected_absent_minutes=sum(r['projected_absent_minutes'] for r in details) if complete else None,
        message='仅核对预览，尚未锁定、认定旷工或扣工资',rows=details)
    return preview,basis
