"""按完整方案范围核对公出、请假、豁免和打卡；查询窗口不改变同日结果。"""
from datetime import timedelta
import json
from sqlalchemy import select

from app.models.attendance import (AttendanceShift, ShiftSchedule, PunchRecord, AttendanceImportBatch,
                                   AttendanceSpecial, LeaveRecord)
from app.models.approval import FlowInstance, ApprovalBusinessEffect, PublicOutingApprovalEffect
from app.services.attendance_inputs import shift_inputs
from app.services.leave_work_minutes import LeaveInterval, leave_intervals_on_axis, work_intervals
from app.services.public_outing_preview import verify_leave, rough
from app.services.public_attendance_source import validated, on_axis
from app.services.public_attendance_day import evaluate
from app.services.public_attendance_intervals import intersect
from app.services.punch_selection import from_record
from app.services.rule_versions import digest
from app.services.actual_attendance_shifts import for_schedule, late_span


PUNCH_TIME_COLUMNS = (
    'occurred_at', 'source_time_raw', 'source_time_policy_id', 'group_timezone_history_id',
    'source_utc_offset_minutes', 'local_timezone',
)


def row_values(row):
    values = {column.name: getattr(row, column.name) for column in row.__table__.columns
              if column.name not in ('created_at', 'updated_at')}
    # 旧打卡没有时区资料，保留升级前核对记录的原始字段和签名。
    if isinstance(row, PunchRecord) and all(values[key] is None for key in PUNCH_TIME_COLUMNS):
        for key in PUNCH_TIME_COLUMNS:
            del values[key]
    return json.loads(json.dumps(values, default=str))


async def evaluate_version(db,version,bindings,*,keys=None,closing_review=False):
    start,end=version.start_date,version.end_date
    ids=version.employee_ids
    if keys is not None and any(eid not in ids or not start<=day<=end for eid,day in keys):
        raise ValueError('核对日期或员工超出所选范围')
    day_types={}
    if closing_review:
        from app.api.attendance_schedule import load_day_type_map
        day_types=await load_day_type_map(db,start,end)
    before,after=start-timedelta(days=1),end+timedelta(days=1)
    schedules=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(ids),
        ShiftSchedule.work_date.between(before,after)).order_by(ShiftSchedule.employee_id,ShiftSchedule.work_date)
        .execution_options(populate_existing=True))).all()
    shifts=(await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_({s.shift_id for s in schedules}))
        .order_by(AttendanceShift.id).execution_options(populate_existing=True))).all()
    shifts_by_id={s.id:s for s in shifts}
    schedule={(s.employee_id,s.work_date):shifts_by_id.get(s.shift_id) for s in schedules}
    actual_shift = await for_schedule(db, schedule)
    cards=(await db.execute(select(PunchRecord,AttendanceImportBatch.authenticated_device)
        .outerjoin(AttendanceImportBatch,PunchRecord.import_batch_id==AttendanceImportBatch.id)
        .where(PunchRecord.employee_id.in_(ids),PunchRecord.work_date.between(start,end),PunchRecord.effective())
        .order_by(PunchRecord.id).execution_options(populate_existing=True))).all()
    cards_by_day = {}
    raw_cards = {}
    for row, device in cards:
        key = (row.employee_id, row.work_date)
        cards_by_day.setdefault(key, []).append(from_record(row, device))
        if closing_review:
            raw_cards.setdefault(key, []).append(row)
    histories = {}
    if closing_review:
        from app.services.daily_time_intervals import history_records
        histories = await history_records(db, ids, start, end)
        if histories:
            from app.services.daily_timezone_leaves import load as load_time_leaves
            time_leaves = await load_time_leaves(db, ids, start, after)

    leaves=(await db.scalars(select(LeaveRecord).where(LeaveRecord.employee_id.in_(ids),
        LeaveRecord.start_date<=after,LeaveRecord.end_date>=before).order_by(LeaveRecord.id)
        .execution_options(populate_existing=True))).all()
    specials=(await db.scalars(select(AttendanceSpecial).where(AttendanceSpecial.employee_id.in_(ids),
        AttendanceSpecial.special_type.in_(['outing','business_trip']),AttendanceSpecial.start_date<=after,
        AttendanceSpecial.end_date>=before).order_by(AttendanceSpecial.id).execution_options(populate_existing=True))).all()
    instances=(await db.scalars(select(FlowInstance).where(FlowInstance.status=='approved',
        FlowInstance.business_type.in_(['leave','outing','business_trip'])).order_by(FlowInstance.id)
        .execution_options(populate_existing=True))).all()
    relevant=[]
    for inst in instances:
        form=inst.form_snapshot if isinstance(inst.form_snapshot,dict) else {}
        meta=form.get('_request') if isinstance(form.get('_request'),dict) else {}
        owner=meta.get('owner_employee_id',form.get('applicant_employee_id'));span=rough(form)
        if (owner in ids or type(owner) is not int) and (span is None or span[0]<=after and span[1]>=before):
            relevant.append(inst)
    # 同时读取业务记录明确引用的原单；即使原单被非法改到范围外也不能漏检。
    referenced={r.approval_instance_id for r in leaves+specials if r.approval_instance_id is not None}
    by_instance={i.id:i for i in instances if i.id in referenced or i in relevant}
    leave_effects=(await db.scalars(select(ApprovalBusinessEffect).where(
        ApprovalBusinessEffect.leave_record_id.in_([r.id for r in leaves])).order_by(ApprovalBusinessEffect.instance_id)
        .execution_options(populate_existing=True))).all()
    public_effects=(await db.scalars(select(PublicOutingApprovalEffect).where(
        PublicOutingApprovalEffect.special_record_id.in_([r.id for r in specials])).order_by(PublicOutingApprovalEffect.instance_id)
        .execution_options(populate_existing=True))).all()
    leave_by_id={r.leave_record_id:r for r in leave_effects}
    public_by_id={r.special_record_id:r for r in public_effects}
    handled={r.approval_instance_id for r in leaves+specials if r.approval_instance_id is not None}
    for inst in relevant:
        if inst.id not in handled:
            raise ValueError('已批准的请假或公出缺少可核对业务记录，请先核对原申请')
    public=[]
    for r in specials:
        if r.status not in ('approved','cancelled'):continue
        # 无凭据的旧取消行不计出勤；存在批准凭据的取消必须完整核对。
        if r.status=='cancelled' and r.id not in public_by_id:continue
        source=validated(r,public_by_id.get(r.id),by_instance.get(r.approval_instance_id))
        if source is not None:public.append(source)
    from app.services.exempt_execution import context as exempt_context
    exemptions=await exempt_context(db,ids,start,end)
    from app.services.attendance_punch_tolerance import load_active_tolerances
    punch_tolerances = await load_active_tolerances(db, ids, start, end)
    values={}
    for eid in ids:
        for offset in range((end-start).days+1):
            day=start+timedelta(days=offset);key=(eid,day);raw=schedule.get(key)
            if keys is not None and key not in keys:continue
            try:
                if raw is None or raw.status!='active':raise ValueError('缺少有效排班，请先安排工作班或休息班')
                shift=actual_shift(eid,day);work=work_intervals(shift)
                for delta in (-1,1):
                    neighbor=schedule.get((eid,day+timedelta(days=delta)))
                    if neighbor is None or neighbor.status!='active':
                        if shift.is_cross_day:raise ValueError('跨夜班缺少相邻有效排班，请先核对')
                        continue
                    other=work_intervals(actual_shift(eid,day+timedelta(days=delta)))
                    if work and other and max(work[0][0],other[0][0]+delta*1440)<min(work[-1][1],other[-1][1]+delta*1440):
                        raise ValueError('相邻排班重叠，请先核对')
                relevant_work = work + late_span(shift)
                deduct=[];valid_leaves=[]
                for leave in leaves:
                    if leave.employee_id!=eid or leave.status!='approved':continue
                    span=list(leave_intervals_on_axis(day,[LeaveInterval(leave.start_date,leave.end_date,leave.start_minute,leave.end_minute)]))
                    if not intersect(relevant_work,span):continue
                    verify_leave(leave,leave_by_id.get(leave.id),by_instance.get(leave.approval_instance_id));deduct+=span;valid_leaves.append(leave)
                approved_leave = list(deduct)
                exemption=exemptions.get(key)
                if exemption and exemption.get('error'):raise ValueError(exemption['error'])
                exempt=[];punch_exempt=False
                if exemption:
                    exempt=exemption['coverage']['intervals']['exempt_leave']
                    deduct=exemption['coverage']['intervals']['deducted_leave']
                    punch_exempt=exemption['policy']['punch_exempt']
                sources=[p for p in public if p.employee_id==eid and intersect(relevant_work,on_axis(p,day))]
                required={scene:review.snapshot['punch_required'] for scene,(review,plan) in bindings.items()}
                if closing_review and any(p.kind not in required for p in sources):
                    raise ValueError('有已批准公出尚未接入出勤方案，请先核对并启用对应方案，不能忽略公出结账')
                calculated=evaluate(employee_id=eid,day=day,shift=shift,cards=cards_by_day.get(key,[]),sources=sources,
                    punch_required=required,exempt_leave=exempt,deducted_leave=deduct,punch_exempt=punch_exempt,approved_leave=approved_leave)
                values[key]=dict(day=calculated,tolerances=[raw.late_tolerance_minutes,raw.early_tolerance_minutes])
                person_rule = punch_tolerances.get(key)
                if person_rule:
                    values[key]['alert_tolerances'] = [person_rule.late_tolerance, person_rule.early_tolerance]
                if closing_review:
                    from app.services.attendance_closing_review import expected_original
                    time_context = time_leave = None
                    if key in histories:
                        from app.services.daily_time_intervals import context_for_day
                        from app.services.daily_timezone_leaves import for_day
                        if sources or exemption:
                            raise ValueError('请先核对这一天的公出或豁免出勤依据，再锁定考勤')
                        time_context = context_for_day(histories[key], raw_cards.get(key, []), day)
                        time_leave = for_day(time_leaves, eid, day, shift, time_context.local_timezone)
                    checked = expected_original(day, raw, cards_by_day.get(key, []), valid_leaves,
                        day_types.get(day), effective_shift=shift, time_context=time_context,
                        time_leave=time_leave, person_rule=person_rule)
                    values[key]['closing_original'] = checked
                    if time_context is not None:
                        calculated['elapsed_attendance'] = checked

                    values[key]['cross_day']=shift.is_cross_day
                    values[key]['needs_punch_ownership']=shift.punch_required or bool(cards_by_day.get(key))
            except (ValueError,TypeError,KeyError,AttributeError) as exc:
                label='考勤结账' if closing_review else '公出出勤'
                raise ValueError(f'{day}{label}待核对：{exc}') from None
    sources_digest=digest(dict(
        schedules=[[s.employee_id,str(s.work_date),s.shift_id] for s in schedules],
        shifts=[list(shift_inputs(s).values()) for s in shifts],
        cards=[[row_values(r),bool(device)] for r,device in cards],
        leaves=[row_values(r) for r in leaves],specials=[row_values(r) for r in specials],
        instances=[row_values(r) for r in sorted(by_instance.values(),key=lambda r:r.id)],
        leave_effects=[row_values(r) for r in leave_effects],public_effects=[row_values(r) for r in public_effects],
        exemptions=sorted([[eid,str(day),v['token']] for (eid,day),v in exemptions.items()]),
        # 员工宽限已单独进入对应日期的考勤签名。这里是整套公出方案共用的来源，
        # 不应因为某个人一日的宽限变化让其他人的已锁日报失效。
        values=sorted([[eid,str(day),{k: value for k,value in v.items() if k != 'alert_tolerances'}]
                       for (eid,day),v in values.items()])))
    return values,sources_digest
