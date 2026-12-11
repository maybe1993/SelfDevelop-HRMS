"""核对当前日报实际使用的输入；名称、备注和导入回执不参与计算摘要。"""
import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from sqlalchemy import or_, select
from app.models.attendance import AttendanceShift, ShiftSchedule, HolidayCalendar, PunchRecord, LeaveRecord, AttendanceImportBatch

SHIFT_FIELDS = ('id','status','shift_kind','start_minute','end_minute','start_day_offset',
                'end_day_offset','break_start_minute','break_end_minute','segments_json',
                'late_tolerance_minutes','early_tolerance_minutes','flexible_minutes')


def shift_inputs(row):
    values = {field:getattr(row,field) for field in SHIFT_FIELDS}
    if row.punch_required is False:
        values['punch_required'] = False
    return values


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()


async def _attendance_contexts(db,ids,start,end):
    from app.services.outing_execution import context as outing_context, POLICY
    try:public_context=await outing_context(db,ids,start,end)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        public_context={(eid,start+timedelta(days=i)):{'error':'外出计时方案无法核对','token':digest([POLICY,str(exc)])} for eid in ids for i in range((end-start).days+1)}
    from app.services.trip_execution import context as trip_context, POLICY as TRIP_POLICY
    try:trips=await trip_context(db,ids,start,end)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        trips={(eid,start+timedelta(days=i)):{'error':'出差计时方案无法核对','token':digest([TRIP_POLICY,str(exc)])} for eid in ids for i in range((end-start).days+1)}
    from app.services.exempt_execution import context as exempt_context,POLICY as EXEMPT_POLICY
    try:exempts=await exempt_context(db,ids,start,end)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        exempts={(eid,start+timedelta(days=i)):{'error':'豁免考勤方案无法核对','token':digest([EXEMPT_POLICY,str(exc)])} for eid in ids for i in range((end-start).days+1)}
    from app.services.public_attendance_execution import context as combined_context,POLICY as PUBLIC_POLICY
    try:combined=await combined_context(db,ids,start,end)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        combined={(eid,start+timedelta(days=i)):{'error':'公出出勤方案无法核对','token':digest([PUBLIC_POLICY,str(exc)])} for eid in ids for i in range((end-start).days+1)}
    return public_context,trips,exempts,combined


async def active_keys(db, ids, start, end):
    """已知旧日报待核对时，仍查齐无日报但存在考勤来源的日期。"""
    ids=sorted(set(ids))
    schedules=select(ShiftSchedule.employee_id,ShiftSchedule.work_date).where(
        ShiftSchedule.employee_id.in_(ids),ShiftSchedule.work_date.between(start,end))
    punches=select(PunchRecord.employee_id,PunchRecord.work_date).where(
        PunchRecord.employee_id.in_(ids),PunchRecord.work_date.between(start,end),PunchRecord.effective())
    current={(employee_id,day) for employee_id,day in (await db.execute(schedules.union(punches))).all()}
    from app.models.exempt_execution import ExemptExecutionEvent
    from app.models.outing_execution import OutingExecutionEvent
    from app.models.public_attendance import PublicAttendanceEvent
    from app.models.trip_execution import TripExecutionEvent

    # 没有启停记录时，草稿不会产生有效来源。有任何历史则沿用完整核对。
    event_models = (OutingExecutionEvent, TripExecutionEvent, ExemptExecutionEvent, PublicAttendanceEvent)
    has_history = await db.scalar(select(or_(*(select(model.id).exists() for model in event_models))))
    if has_history:
        for context in await _attendance_contexts(db, ids, start, end):
            current.update(context)
    return current


async def signatures(db, ids, start, end, *, with_assignments=False, with_outing=False,
                     with_trip=False, with_exempt=False, with_public=False, punch_tolerances=None):
    from app.services.shift_definition import VERSION
    ids=sorted(set(ids))
    if punch_tolerances is None:
        from app.services.attendance_punch_tolerance import load_active_tolerances
        punch_tolerances = await load_active_tolerances(db, ids, start, end)
    schedules=(await db.execute(select(ShiftSchedule).where(
        ShiftSchedule.employee_id.in_(ids),ShiftSchedule.work_date>=start,ShiftSchedule.work_date<=end
    ).execution_options(populate_existing=True))).scalars().all()
    shifts=(await db.execute(select(AttendanceShift).where(AttendanceShift.id.in_(
        {s.shift_id for s in schedules})).execution_options(populate_existing=True))).scalars().all() if schedules else []
    shift_map={s.id:shift_inputs(s) for s in shifts}
    schedule_map={(s.employee_id,s.work_date):s.shift_id for s in schedules}
    holidays=dict((await db.execute(select(HolidayCalendar.holiday_date,HolidayCalendar.kind).where(
        HolidayCalendar.holiday_date>=start,HolidayCalendar.holiday_date<=end))).all())
    punches=(await db.execute(select(PunchRecord, AttendanceImportBatch.authenticated_device)
        .outerjoin(AttendanceImportBatch, PunchRecord.import_batch_id == AttendanceImportBatch.id).where(PunchRecord.employee_id.in_(ids),
        PunchRecord.work_date>=start,PunchRecord.work_date<=end,
        PunchRecord.effective()).execution_options(populate_existing=True))).all()
    punch_map={}
    from app.services.daily_time_intervals import punch_time_token, history_tokens
    time_punches = {}
    device_keys, makeup_keys = set(), set()
    provenance = {}
    for p, device in punches:
        side = (p.employee_id, p.work_date, p.punch_type)
        provenance.setdefault(side[:2], []).append([p.id, bool(device)])
        if device:
            device_keys.add(side)
        if p.source_system == "makeup_approval":
            makeup_keys.add(side)
        punch_map.setdefault((p.employee_id,p.work_date),[]).append(
            [p.source_system,p.external_id,p.punch_type,p.punch_minute])
        time_token = punch_time_token(p)
        if time_token is not None:
            time_punches.setdefault((p.employee_id, p.work_date), []).append(time_token)
    time_histories = await history_tokens(db, ids, start, end)
    time_leaves = None
    if time_histories:
        from app.services.daily_timezone_leaves import load as load_time_leaves, source_token as time_leave_token
        time_leaves = await load_time_leaves(db, sorted({eid for eid, _ in time_histories}), start, end)
    conflicts = {(eid, day) for eid, day, _ in device_keys & makeup_keys}
    from app.services.overtime_execution import tokens
    overtime_tokens=await tokens(db,ids,start,end)
    from app.services.day_assignment_context import tokens as assignment_tokens
    assignments=await assignment_tokens(db,ids,start,end)
    public_context,trips,exempts,combined=await _attendance_contexts(db,ids,start,end)
    from app.services.outing_execution import POLICY
    from app.services.trip_execution import POLICY as TRIP_POLICY
    from app.services.exempt_execution import POLICY as EXEMPT_POLICY
    from app.services.public_attendance_execution import POLICY as PUBLIC_POLICY
    public_tokens={key:[POLICY,value['token']] for key,value in public_context.items()}
    trip_tokens={key:[TRIP_POLICY,value['token']] for key,value in trips.items()}
    exempt_tokens={key:[EXEMPT_POLICY,value['token']] for key,value in exempts.items()}
    combined_tokens={key:[PUBLIC_POLICY,value['token']] for key,value in combined.items()}
    active=set(schedule_map)|set(punch_map)|set(public_tokens)|set(trip_tokens)|set(exempt_tokens)|set(combined_tokens)
    out={}
    day=start
    while day<=end:
        for eid in ids:
            key=(eid,day);sid=schedule_map.get(key)
            parts=[VERSION,sid,shift_map.get(sid),holidays.get(day),sorted(punch_map.get(key,[]))]
            tolerance = punch_tolerances.get(key)
            if tolerance is not None:
                parts.append(['person-punch-tolerance-v1', tolerance.id,
                              tolerance.late_tolerance, tolerance.early_tolerance])
            if key in time_punches:
                parts.append(['actual-punch-times-v1', sorted(time_punches[key], key=lambda token: token[1])])
            if key in time_histories:
                parts.append(time_histories[key])
                leave_token = time_leave_token(time_leaves, eid, day)
                if leave_token is not None:
                    parts.append(leave_token)
            if key in conflicts:
                parts.append(['punch-selection-v1', sorted(provenance[key])])
            if key in overtime_tokens:parts.append(overtime_tokens[key])
            if key in assignments:parts.append(assignments[key])
            if key in public_tokens:parts.append(public_tokens[key])
            if key in trip_tokens:parts.append(trip_tokens[key])
            if key in exempt_tokens:parts.append(exempt_tokens[key])
            if key in combined_tokens:parts.append(combined_tokens[key])
            out[key]=digest(parts)
        day+=timedelta(days=1)
    if with_public:
        if not all((with_assignments,with_outing,with_trip,with_exempt)):raise ValueError('Public context requires all attendance contexts')
        return out,active,assignments,public_context,trips,exempts,combined
    if with_exempt:
        if not with_assignments or not with_outing or not with_trip:raise ValueError('Exemption context requires all attendance contexts')
        return out,active,assignments,public_context,trips,exempts
    if with_trip:
        if not with_assignments or not with_outing:raise ValueError("Trip context requires both attendance contexts")
        return out,active,assignments,public_context,trips
    if with_assignments and with_outing:return out,active,assignments,public_context
    return (out,active,assignments) if with_assignments else (out,active)


async def month_snapshot(db, employee_id, start, end):
    from app.services.attendance_freshness import snapshot
    attendance=await snapshot(db,employee_id,start,end,next_step='刷新考勤月报')
    leaves=(await db.execute(select(LeaveRecord).where(LeaveRecord.employee_id==employee_id,
        LeaveRecord.status=='approved',LeaveRecord.start_date<=end,LeaveRecord.end_date>=start
    ).order_by(LeaveRecord.id).execution_options(populate_existing=True))).scalars().all()
    result={'version':1,'attendance':attendance,'leaves':digest([
        [r.id,r.leave_type,r.start_date,r.end_date,r.start_minute,r.end_minute,str(Decimal(str(r.leave_days)).normalize())] for r in leaves])}
    from app.models.attendance import DailyAttendance
    from app.services.exempt_attendance_result import month_summary
    rows=(await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id==employee_id,DailyAttendance.work_date.between(start,end)))).all()
    from app.services.employment_cutoffs import filter_work_rows
    from app.services.attendance_freshness import AttendanceInputError
    try:
        rows = await filter_work_rows(db, rows)
    except ValueError as exc:
        raise AttendanceInputError(str(exc)) from None
    value=month_summary(rows)
    if value is not None:result['exempt_summary_digest']=digest(value)
    from app.services.public_attendance_result import month_summary as public_summary
    value=public_summary(rows)
    if value is not None:result['public_summary_digest']=digest(value)
    from app.services.attendance_punctuality import measured_totals, presentation
    punctuality = measured_totals([presentation(row) for row in rows])
    if punctuality:
        result['punctuality'] = punctuality
    return result



async def month_status(db,row,start,end):
    from app.services.attendance_freshness import AttendanceInputError
    if row.input_snapshot is None:
        return '旧月报未保存计算依据，请先重算考勤，再刷新月报'
    try:current=await month_snapshot(db,row.employee_id,start,end)
    except AttendanceInputError as exc:return str(exc)
    from app.services.exempt_attendance_result import month_payload
    if ('exempt_summary_digest' in current or getattr(row,'exempt_summary',None) is not None) and month_payload(row) is None:return '豁免后的月报结果无法核对，请刷新月报'
    if current!=row.input_snapshot:
        return '考勤或请假资料已变化，请刷新月报'
    return None
