"""按明确豁免参数核对全勤候选；不保存日报、额度或工资。"""
from datetime import date,timedelta,datetime,timezone
from sqlalchemy import select
from app.models.attendance import AttendanceShift,ShiftSchedule,LeaveRecord,PunchRecord,AttendanceImportBatch
from app.models.approval import FlowInstance,ApprovalBusinessEffect
from app.models.day_policy import AttendanceDayVersion
from app.models.exempt_version import AttendanceExemptVersion
from app.models.system import Employee
from app.services import exempt_versions,day_policy_rules,day_policies
from app.services.attendance_freshness import lock_sources
from app.services.rule_versions import digest
from app.services.actual_attendance_shifts import for_schedule, late_span
from app.services.leave_work_minutes import LeaveInterval,work_intervals,leave_intervals_on_axis
from app.services.overtime_intervals import merge,subtract
from app.services.punch_selection import from_record,regular_selection
from app.services.attendance_calc import pair_punches
from app.services.public_outing_preview import verify_leave,rough

ALGORITHM='exempt-full-preview-v2'
MESSAGE='全勤候选只供核对，尚未启用豁免；不改日报、原卡、请假申请、额度、月报或工资，不生成加班。'

def intersect(left,right):
    return merge([(max(a,x),min(b,y)) for a,b in left for x,y in right])

def minutes(parts):
    return sum(b-a for a,b in parts)

def candidate(day,shift,cards,leaves,policy):
    work=work_intervals(shift)
    all_spans=[];exempt=[];deduct=[];intervals=[]
    for row in leaves:
        interval=LeaveInterval(row.start_date,row.end_date,row.start_minute,row.end_minute)
        intervals.append(interval);span=list(leave_intervals_on_axis(day,[interval]));all_spans+=span
        if row.leave_type in policy['leave_type_keys']:exempt+=span
        else:deduct+=span
    excused_late = merge(all_spans)
    all_spans=intersect(work,all_spans);exempt=intersect(work,exempt);deduct=intersect(work,deduct)
    if intersect(exempt,deduct):raise ValueError('豁免与未豁免假别的请假重叠，请先核对，不推定处理顺序')
    selected=[];selection=[];punch=[];missing=False;a=b=None
    punch_exempt = policy['punch_exempt'] or not shift.punch_required
    required=subtract(work,all_spans)
    if punch_exempt:
        accepted=subtract(work,deduct)
    else:
        selected,_,selection=regular_selection(cards,day,shift,intervals,minutes(all_spans))
        a,b=pair_punches(selected)
        missing=bool(required) and (a is None or b is None)
        if shift.irregular:
            from app.services.irregular_attendance import pairs, net_intervals
            spans,unpaired=pairs(shift,((r.punch_minute,r.punch_type) for r in selected))
            punch=net_intervals(shift,spans)
            missing=bool(required) and unpaired
        elif a is not None and b is not None:
            if shift.is_cross_day and b<a:b+=1440
            if not 0<=a<b<=min(2880,a+1440):raise ValueError('打卡区间无法核对，请先核对原卡')
            punch=intersect(work,[(a,b)])
        accepted=merge(subtract(punch,all_spans)+exempt)
    net=minutes(work);count=minutes(accepted)
    extra = {}
    if shift.irregular or not shift.punch_required:extra['skip_punctuality'] = True
    if shift.latest_arrival is not None and a is not None and not punch_exempt and required:
        extra['flex_late_minutes'] = minutes(subtract(late_span(shift),excused_late))
    return dict(**extra, scheduled_minutes=net,approved_leave_minutes=minutes(all_spans),exempt_leave_minutes=minutes(exempt),deducted_leave_minutes=minutes(deduct),punch_work_minutes=minutes(punch) if not punch_exempt else None,candidate_minutes=count,full_attendance_candidate=net>0 and count==net,rest_day=net==0,missing_punch=missing,intervals=dict(work=work,exempt_leave=exempt,deducted_leave=deduct,accepted=accepted),punch_bounds=[a,b],selected_card_ids=[r.record_id for r in selected],selection_basis=selection)

async def preview(db,version_id,expected_digest,day_version_id,expected_day_digest,employee_ids,start_date,end_date,*,locking=True):
    if start_date<=date.min+timedelta(days=2) or end_date>=date.max-timedelta(days=2) or not 0<=(end_date-start_date).days<=30:raise ValueError('请选择最多31天的有效排班日期')
    chosen=exempt_versions.ids(employee_ids)
    if locking:await lock_sources(db)
    await exempt_versions.catalog(db,lock=locking)
    version=await db.get(AttendanceExemptVersion,version_id,populate_existing=True)
    if version is None:raise ValueError('所选豁免核对版本不存在')
    exempt_versions.verify(version)
    if version.digest!=expected_digest or version.attendance_policy is None:raise ValueError('请选择带明确全勤参数的核对版本；旧版本不能自动升级')
    if not set(chosen)<=set(version.employee_ids) or not version.effective_from<=start_date<=end_date<=version.effective_to:raise ValueError('员工或日期超出所选核对版本，不会自动裁切')
    from app.models.attendance import AttendanceExempt
    source_query=select(AttendanceExempt).where(AttendanceExempt.id==version.source_id).execution_options(populate_existing=True)
    await db.scalar(source_query.with_for_update(read=True) if locking else source_query)
    await exempt_versions.references(db,version.snapshot,version.employee_ids,lock=locking)
    state,_=await exempt_versions.state(db,version)
    if state!='review_only':raise ValueError('原设置、假别或人员资料已变化，请重新核对并另存版本')
    plan=await db.get(AttendanceDayVersion,day_version_id,populate_existing=True)
    if plan is None:raise ValueError('请选择考勤豁免的排班日归属草稿')
    day_policy_rules.verify(plan)
    if plan.digest!=expected_day_digest or plan.snapshot['scenario']!='exempt' or plan.snapshot['method']!='schedule_day' or any(plan.snapshot.get(k)!=v for k,v in day_policy_rules.DEFAULTS.items()):raise ValueError('请选择考勤豁免、上海时区及标准参数的排班日归属草稿')
    await day_policies.references(db,plan.snapshot)
    people=(await db.scalars(select(Employee).where(Employee.id.in_(chosen)).order_by(Employee.id).execution_options(populate_existing=True))).all()
    if not plan.effective_from<=start_date<=end_date<=plan.effective_to or any(not day_policy_rules.match(plan.snapshot,e) for e in people):raise ValueError('员工或日期超出所选归属草稿')
    schedules=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(chosen),ShiftSchedule.work_date.between(start_date-timedelta(days=1),end_date+timedelta(days=1))).order_by(ShiftSchedule.employee_id,ShiftSchedule.work_date))).all()
    shifts=(await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_({r.shift_id for r in schedules})).execution_options(populate_existing=True))).all()
    shift_map={r.id:r for r in shifts};schedule_map={(r.employee_id,r.work_date):r.shift_id for r in schedules}
    actual_shift = await for_schedule(db, {key:shift_map.get(sid) for key,sid in schedule_map.items()})
    leaves=(await db.scalars(select(LeaveRecord).where(LeaveRecord.employee_id.in_(chosen),LeaveRecord.start_date<=end_date+timedelta(days=1),LeaveRecord.end_date>=start_date).order_by(LeaveRecord.id).execution_options(populate_existing=True))).all()
    instances=(await db.scalars(select(FlowInstance).where(FlowInstance.business_type=='leave',FlowInstance.status=='approved').order_by(FlowInstance.id).execution_options(populate_existing=True))).all()
    effects=(await db.scalars(select(ApprovalBusinessEffect).where(ApprovalBusinessEffect.leave_record_id.in_([r.id for r in leaves])))).all()
    by_inst={r.id:r for r in instances};by_record={r.leave_record_id:r for r in effects}
    cards=(await db.execute(select(PunchRecord,AttendanceImportBatch.authenticated_device).outerjoin(AttendanceImportBatch,PunchRecord.import_batch_id==AttendanceImportBatch.id).where(PunchRecord.employee_id.in_(chosen),PunchRecord.work_date.between(start_date,end_date),PunchRecord.effective()).order_by(PunchRecord.id).execution_options(populate_existing=True))).all()
    grouped={}
    for r,device in cards:grouped.setdefault((r.employee_id,r.work_date),[]).append(from_record(r,device))
    rows=[];known={x['key'] for x in version.attendance_policy['catalog']};handled={r.approval_instance_id for r in leaves if r.approval_instance_id is not None}
    for employee in people:
        for offset in range((end_date-start_date).days+1):
            day=start_date+timedelta(days=offset);issues=[];valid=[];source_ids=[];value={}
            raw=shift_map.get(schedule_map.get((employee.id,day)))
            try:
                if raw is None or raw.status!='active':raise ValueError('缺少有效排班，请先安排工作班或休息班')
                shift=actual_shift(employee.id,day);work=work_intervals(shift)
                for delta in (-1,1):
                    adjacent=shift_map.get(schedule_map.get((employee.id,day+timedelta(days=delta))))
                    if adjacent is None or adjacent.status!='active':
                        if shift.is_cross_day:raise ValueError('跨夜班缺少相邻有效排班，请先核对')
                        continue
                    other=work_intervals(actual_shift(employee.id,day+timedelta(days=delta)))
                    if work and other and max(work[0][0],other[0][0]+delta*1440)<min(work[-1][1],other[-1][1]+delta*1440):raise ValueError('相邻排班重叠，请先核对')
                relevant_work = work + late_span(shift)
                for r in leaves:
                    if r.employee_id!=employee.id or r.status!='approved':continue
                    span=list(leave_intervals_on_axis(day,[LeaveInterval(r.start_date,r.end_date,r.start_minute,r.end_minute)]))
                    if not intersect(relevant_work,span):continue
                    source_ids.append(r.id)
                    if r.leave_type not in known:raise ValueError('请假假别不在保存时的启用目录中，请重新核对')
                    verify_leave(r,by_record.get(r.id),by_inst.get(r.approval_instance_id));valid.append(r)
                for inst in instances:
                    if inst.id in handled:continue
                    form=inst.form_snapshot if isinstance(inst.form_snapshot,dict) else {};meta=form.get('_request') if isinstance(form.get('_request'),dict) else {}
                    owner=meta.get('owner_employee_id',form.get('applicant_employee_id'));span=rough(form)
                    if (owner==employee.id or type(owner) is not int) and (span is None or span[0]<=day+timedelta(days=1) and span[1]>=day):raise ValueError('已批准请假缺少可核对业务记录，请先核对来源')
                value=candidate(day,shift,grouped.get((employee.id,day),[]),valid,version.attendance_policy)
            except (ValueError,TypeError,KeyError,AttributeError) as exc:issues.append(str(exc))
            rows.append(dict(employee_id=employee.id,date=str(day),issues=issues,leave_record_ids=source_ids,**(value if not issues else {'candidate_minutes':None,'full_attendance_candidate':None})))
    from app.services.attendance_inputs import SHIFT_FIELDS
    basis=dict(algorithm=ALGORITHM,version=version.digest,day=plan.digest,schedules=[[r.employee_id,str(r.work_date),r.shift_id] for r in schedules],shifts=[[getattr(r,f) for f in SHIFT_FIELDS] for r in sorted(shifts,key=lambda r:r.id)],leaves=[[r.id,r.employee_id,r.leave_type,r.status,str(r.start_date),str(r.end_date),r.start_minute,r.end_minute,str(r.leave_days),r.reason,r.approval_instance_id] for r in leaves],instances=[[r.id,r.form_snapshot,r.status,r.business_id,r.idempotency_key] for r in instances],effects=[[r.instance_id,r.leave_record_id,r.payload_hash,r.source_id] for r in sorted(effects,key=lambda r:r.instance_id)],cards=[[r.id,r.employee_id,str(r.work_date),r.punch_type,r.punch_minute,r.source_system,r.external_id,bool(device)] for r,device in cards],rows=rows)
    complete=all(not r['issues'] for r in rows)
    return dict(algorithm=ALGORITHM,message=MESSAGE,version_id=version.id,version_digest=version.digest,day_version_id=plan.id,basis_digest=digest(basis),generated_at=datetime.now(timezone.utc).isoformat(),complete=complete,rows=rows,total_candidate_minutes=sum(r['candidate_minutes'] for r in rows) if complete else None)
