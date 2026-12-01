"""公出覆盖应工作时段的只读预览；不调用审批完成、计时或任何写入服务。"""
import json
from datetime import date,datetime,timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.core.employment_dates import employment_day
from app.models.attendance import AttendanceSpecial,AttendanceShift,ShiftSchedule,HolidayCalendar,LeaveRecord,OutingRule
from app.models.approval import FlowInstance,PublicOutingApprovalEffect,ApprovalBusinessEffect
from app.models.day_policy import AttendanceDayVersion
from app.models.system import User
from app.services import day_policy_rules,day_policies,public_outing_completion
from app.services.request_contract import RESERVED,normalize_detail,payload_hash,minute
from app.services.rule_versions import digest
from app.services.actual_attendance_shifts import for_schedule
from app.services.leave_work_minutes import work_intervals
from app.services.attendance_inputs import SHIFT_FIELDS
from app.services.overtime_intervals import merge,subtract

TRIP_MESSAGE='只读预览申报出差覆盖的工作段候选分钟，仅汇总本次选择的排班日期；未经取整或上下限处理，不是实际出勤或工资分钟，打卡要求、跨夜班及休息日计时未接入。'

MESSAGE='只读预览外出覆盖的应工作时段，未经取整或上下限处理，不是实际出勤或工资分钟；本外出入口不处理出差；打卡要求、跨夜及休息日计时尚未接入。'

def matches(kind,ids,employee):
    if kind in ('company','all'):return not ids
    if kind not in ('employee','position','department') or not isinstance(ids,list) or not ids or any(type(i) is not int or i<=0 for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('适用范围无法核对，空名单不代表全公司')
    return getattr(employee,{'employee':'id','position':'position_id','department':'department_id'}[kind]) in ids

def candidate(work,outing,leave):
    accepted=merge([(max(a,x),min(b,y)) for a,b in merge(outing) for x,y in work])
    result=subtract(accepted,leave)
    before=sum(b-a for a,b in accepted);after=sum(b-a for a,b in result)
    return result,before,after,before-after

def verify_leave(row,effect,inst):
    if effect is None or inst is None or effect.instance_id!=inst.id or inst.status!='approved' or inst.business_type!='leave':raise ValueError('请假缺少可信批准来源')
    form=inst.form_snapshot or {};meta=form.get('_request') or {};owner=meta.get('owner_employee_id')
    detail=normalize_detail('leave',{k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
    sid=str(UUID(meta['source_id']));checksum=payload_hash('leave',form.get('title'),detail,owner)
    if (type(owner) is not int or owner!=row.employee_id or owner!=form.get('applicant_employee_id') or meta.get('version')!=1 or
        not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:')) or inst.business_id!='myreq-'+sid or
        effect.source_id!=sid or effect.payload_hash!=checksum or meta.get('last_payload_hash',meta.get('payload_hash'))!=checksum or effect.leave_record_id!=row.id):raise ValueError('请假生效记录与原申请无法核对')
    actual=(row.approval_instance_id,row.leave_type,str(row.start_date),str(row.end_date),row.start_minute,row.end_minute,row.leave_days,row.reason)
    expected=(inst.id,detail['leave_type'],detail['start_date'],detail['end_date'],minute(detail['start_time']),minute(detail['end_time'],True),Decimal(detail['days']),detail.get('note'))
    if actual!=expected:raise ValueError('请假记录与原申请不一致')

def rough(form):
    try:
        a=date.fromisoformat(form.get('date',form.get('start_date','')));b=date.fromisoformat(form.get('end_date',str(a)))
        if b<a:raise ValueError()
        return a,b
    except (ValueError,TypeError,AttributeError):return None

async def evaluate(db,employees,start,end,version_id,expected_digest,source_id,*,review=None,business_type='outing',coexist_keys=None):
    coexist_keys=coexist_keys or {}
    if business_type not in ('outing','business_trip') or (business_type=='business_trip' and review is None):raise ValueError('请选择明确的出差核对版本，不能使用原规则代替')
    label='出差' if business_type=='business_trip' else '外出'
    message=TRIP_MESSAGE if business_type=='business_trip' else MESSAGE
    plan=await db.get(AttendanceDayVersion,version_id,populate_existing=True)
    if plan is None:raise ValueError('归属版本不存在，请重新选择')
    day_policy_rules.verify(plan)
    if plan.digest!=expected_digest:raise ValueError('归属版本核对信息已变化，请重新选择')
    if plan.snapshot['scenario']!=business_type or plan.snapshot['method']!='schedule_day':raise ValueError('请选择'+label+'的排班日归属版本，仅用于预览')
    if any(plan.snapshot.get(k)!=v for k,v in day_policy_rules.DEFAULTS.items()):raise ValueError('首批预览只支持上海时区及标准归属参数，请另存对应方案')
    await day_policies.references(db,plan.snapshot)
    if review is None:
        source=await db.get(OutingRule,source_id,populate_existing=True)
    else:
        from types import SimpleNamespace
        source=SimpleNamespace(**review.snapshot)
    if source is None or source.status!='active' or source.kind!=('trip' if business_type=='business_trip' else 'outing'):raise ValueError('请选择有效的'+label+'规则供核对，参数尚不参与计时')
    ids=json.loads(source.scope_values) if isinstance(source.scope_values,str) else source.scope_values
    source_basis={c.name:getattr(source,c.name) for c in OutingRule.__table__.columns if c.name not in ('created_at','updated_at')}
    days=[start+timedelta(days=i) for i in range((end-start).days+1)];eids=set(employees)
    rows={(eid,d):dict(date=str(d),issues=[],sources=[],leave_sources=[],overtime_sources=[],intervals=[],candidate_minutes=None,covered_minutes=None,deducted_leave_minutes=None) for eid in eids for d in days}
    schedules=(await db.scalars(select(ShiftSchedule).where(ShiftSchedule.employee_id.in_(eids),ShiftSchedule.work_date>=start-timedelta(days=1),ShiftSchedule.work_date<=end+timedelta(days=1)).order_by(ShiftSchedule.employee_id,ShiftSchedule.work_date))).all()
    shifts={s.id:s for s in (await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_({r.shift_id for r in schedules})))).all()}
    schedule={(r.employee_id,r.work_date):shifts.get(r.shift_id) for r in schedules}
    actual_shift = await for_schedule(db, schedule)
    holidays=dict((await db.execute(select(HolidayCalendar.holiday_date,HolidayCalendar.kind).where(HolidayCalendar.holiday_date>=start,HolidayCalendar.holiday_date<=end))).all())
    from app.services import schedule_calendar
    calendars=await schedule_calendar.candidates(db)
    specials=(await db.scalars(select(AttendanceSpecial).where(AttendanceSpecial.employee_id.in_(eids),AttendanceSpecial.start_date<=end,AttendanceSpecial.end_date>=start,AttendanceSpecial.special_type.in_(['outing','business_trip','overtime'])).order_by(AttendanceSpecial.id))).all()
    leaves=(await db.scalars(select(LeaveRecord).where(LeaveRecord.employee_id.in_(eids),LeaveRecord.start_date<=end,LeaveRecord.end_date>=start).order_by(LeaveRecord.id))).all()
    instances=(await db.scalars(select(FlowInstance).where(FlowInstance.status=='approved',FlowInstance.business_type.in_(['outing','business_trip','leave'])).order_by(FlowInstance.id))).all()
    by_instance={r.id:r for r in instances}
    users={u.id:u for u in (await db.scalars(select(User).where(User.id.in_({r.applicant_id for r in instances})))).all()}
    public_effects={r.special_record_id:r for r in (await db.scalars(select(PublicOutingApprovalEffect).where(PublicOutingApprovalEffect.special_record_id.in_({r.id for r in specials})))).all()}
    leave_effects={r.leave_record_id:r for r in (await db.scalars(select(ApprovalBusinessEffect).where(ApprovalBusinessEffect.leave_record_id.in_({r.id for r in leaves})))).all()}
    other_outing={key:[] for key in rows}
    outing={key:[] for key in rows};leave_masks={key:[] for key in rows};handled=set();basis=[]
    def relevant(eid,a,b):return [rows[(eid,d)] for d in days if a<=d<=b]
    for r in specials:
        if r.special_type=='overtime':
            if r.status=='approved':
                for v in relevant(r.employee_id,r.start_date,r.end_date):v['overtime_sources'].append(r.id)
            continue
        effect=public_effects.get(r.id);inst=by_instance.get(r.approval_instance_id);issue=None
        try:
            if effect is None or inst is None or effect.instance_id!=inst.id:raise ValueError('缺少可信公出批准生效记录')
            public_outing_completion.verify(effect,r,inst)
            if effect.cancelled_at and (type(effect.cancelled_by) is not int or effect.cancelled_by<=0 or not isinstance(effect.cancel_reason,str) or not effect.cancel_reason.strip()):raise ValueError('公出取消生效记录不完整')
            if len([x for x in specials if x.approval_instance_id==inst.id and x.special_type in ('outing','business_trip')])!=1:raise ValueError('同一公出申请关联多条记录')
        except (ValueError,KeyError,TypeError,AttributeError) as exc:issue='公出来源待核对：'+str(exc)
        handled.add(r.approval_instance_id)
        basis.append(['public',r.id,r.status,str(r.start_date),str(r.end_date),r.start_minute,r.end_minute,getattr(effect,'payload_hash',None),getattr(effect,'cancel_reason',None),getattr(inst,'form_snapshot',None)])
        for v in relevant(r.employee_id,r.start_date,r.end_date):
            v['sources'].append(dict(record_id=r.id,instance_id=r.approval_instance_id,kind=r.special_type,status=r.status,verified=not bool(issue),detail=effect.detail if effect and not issue else None))
            if issue:v['issues'].append(issue)
            elif r.status=='cancelled':continue
            elif business_type=='business_trip':
                key=(r.employee_id,date.fromisoformat(v['date']));d=key[1]
                if r.special_type=='business_trip':
                    if effect.detail.get('time_mode')!='specified':v['issues'].append('出差原申请只有日期，不能把占位时间当申报时刻')
                    else:outing[key].append([(r.start_date-d).days*1440+r.start_minute,(r.end_date-d).days*1440+r.end_minute])
                elif r.start_date!=r.end_date:v['issues'].append('相交日期的外出来源跨夜，暂不能确认是否重叠')
                else:other_outing[key].append([r.start_minute,r.end_minute])
            elif r.special_type=='business_trip':
                if effect.detail.get('time_mode')!='specified':v['issues'].append('出差原申请只有日期，尚未确定实际时刻')
                elif (r.employee_id,date.fromisoformat(v['date'])) not in coexist_keys:
                    v['issues'].append('请使用独立出差预览入口，本外出入口不计算出差覆盖分钟')
            elif r.start_date!=r.end_date:v['issues'].append('跨夜外出暂不支持本次预览')
            else:outing[(r.employee_id,date.fromisoformat(v['date']))].append([r.start_minute,r.end_minute])
    for r in leaves:
        if r.status!='approved' and r.approval_instance_id not in by_instance:continue
        issue=None;inst=by_instance.get(r.approval_instance_id);effect=leave_effects.get(r.id)
        try:verify_leave(r,effect,inst)
        except (ValueError,KeyError,TypeError,AttributeError) as exc:issue='请假来源待核对：'+str(exc)
        handled.add(r.approval_instance_id)
        if r.status not in ('approved','cancelled','rejected'):issue='请假状态无法核对'
        basis.append(['leave',r.id,r.status,str(r.start_date),str(r.end_date),r.start_minute,r.end_minute,str(r.leave_days),r.reason,getattr(effect,'payload_hash',None),getattr(inst,'form_snapshot',None)])
        for v in relevant(r.employee_id,r.start_date,r.end_date):
            d=date.fromisoformat(v['date']);v['leave_sources'].append(r.id)
            if issue:v['issues'].append(issue)
            elif r.status!='approved':continue
            else:leave_masks[(r.employee_id,d)].append([(r.start_date-d).days*1440+r.start_minute,(r.end_date-d).days*1440+r.end_minute])
    # 已通过但业务记录缺失的申请也必须显式待核对，不能误报无公出/无请假。
    for inst in instances:
        if inst.id in handled:continue
        form=inst.form_snapshot if isinstance(inst.form_snapshot,dict) else {};meta=form.get('_request') if isinstance(form.get('_request'),dict) else {}
        owners={i for i in (form.get('applicant_employee_id'),meta.get('owner_employee_id'),getattr(users.get(inst.applicant_id),'employee_id',None)) if type(i) is int}
        targets=(owners&eids) if owners else eids;span=rough(form)
        for eid in targets:
            for v in relevant(eid,*(span or (start,end))):v['issues'].append('已通过申请缺少可核对业务来源，请HR核对')
        if targets and (span is None or span[0]<=end and span[1]>=start):basis.append(['missing',inst.id,form])
    for eid,emp in employees.items():
        for d in days:
            v=rows[(eid,d)];key=(eid,d);shift=schedule.get(key)
            try:
                if not plan.effective_from<=d<=plan.effective_to or not matches(plan.snapshot['scope_type'],plan.snapshot['scope_values'],emp):raise ValueError('所选归属版本不适用于该员工或日期')
                if not matches(source.scope_type,ids,emp):raise ValueError('所选'+label+'规则不适用于该员工')
                for calendar,event in calendars:
                    if not calendar.start_date<=d<=calendar.end_date:continue
                    schedule_calendar.verify_scope(calendar)
                    if eid in calendar.employee_ids:raise ValueError('该日已有明确启用的日历限制方案，首批公出预览需另行核对日历口径')
                if emp.hire_date and d<employment_day(emp.hire_date):raise ValueError('日期早于员工入职日期')
                if shift is None or shift.status!='active':raise ValueError('没有有效排班，请先排班')
                converted=actual_shift(eid,d);work=work_intervals(converted)
                if not work:raise ValueError('休息班的公出计时尚未接入')
                if any(a<0 or b>1440 for a,b in work):raise ValueError('跨夜班暂不支持本次预览')
                if holidays.get(d) not in (None,'workday') or d.weekday()>=5 and holidays.get(d)!='workday':raise ValueError('休息日、节假日或特殊日历口径暂不支持本次预览')
                # 邻日须有可核对排班；夜班的休息段也不能与当前班重叠。
                for offset in (-1,1):
                    neighbor=schedule.get((eid,d+timedelta(days=offset)))
                    if neighbor is None or neighbor.status!='active':raise ValueError('相邻排班不完整，不能确认是否重叠')
                    ns=actual_shift(eid,d+timedelta(days=offset));segments=ns.segments
                    if segments:
                        a=min(x.start_minute for x in segments)+offset*1440;b=max(x.end_minute for x in segments)+offset*1440
                        if min(b,max(x.end_minute for x in converted.segments))>max(a,min(x.start_minute for x in converted.segments)):raise ValueError('相邻排班重叠，请先核对')
                v['work_intervals']=work
                intervals,covered,total,deducted=candidate(work,outing[key],leave_masks[key])
                if business_type=='business_trip':
                    accepted=candidate(work,outing[key],[])[0]
                    if key not in coexist_keys and any(max(a,x)<min(b,y) for a,b in accepted for x,y in other_outing[key]):v['issues'].append('出差覆盖工作段与有效外出重叠，请HR核对，本次不合并计入考勤')
                    v['outing_intervals']=merge(other_outing[key])
                if not v['issues']:v.update(intervals=intervals,covered_minutes=covered,candidate_minutes=total,deducted_leave_minutes=deducted)
            except (ValueError,TypeError,KeyError,AttributeError) as exc:v['issues'].append(str(exc))
            v['status']='needs_review' if v['issues'] else 'ready';v['issues']=list(dict.fromkeys(v['issues']))
    items=[]
    for eid,e in employees.items():
        detail=[rows[(eid,d)] for d in days];ready=all(v['status']=='ready' for v in detail)
        items.append(dict(employee_id=eid,employee_name=e.name,employee_no=e.employee_no,status='ready' if ready else 'needs_review',total_minutes=sum(v['candidate_minutes'] for v in detail) if ready else None,days=detail))
    schedule_basis=[[r.employee_id,str(r.work_date),r.shift_id,{f:getattr(shifts[r.shift_id],f) for f in SHIFT_FIELDS} if r.shift_id in shifts else None] for r in schedules]
    token=digest(dict(plan=[plan.id,plan.version,plan.digest,str(plan.effective_from),str(plan.effective_to)],source=source_basis,employees=[[e.id,e.department_id,e.position_id,str(e.hire_date),e.status] for e in employees.values()],schedules=schedule_basis,holidays=sorted([[str(k),v] for k,v in holidays.items()]),calendars=[[r.id,r.digest,e.id,e.action,r.employee_ids,str(r.start_date),str(r.end_date)] for r,e in calendars],basis=basis,items=items))
    result=dict(preview_only=True,as_of=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),input_digest=token,plan_name=plan.snapshot['name'],plan_version=plan.version,source_name=source.name,source_settings=source_basis,message=message,items=items)
    if coexist_keys:
        result['input_digest']=digest(dict(coverage=result['input_digest'],public_attendance=[[eid,str(day),value] for (eid,day),value in sorted(coexist_keys.items())]))
    if review is not None:
        selected=dict(id=review.id,version=review.version,digest=review.digest,source_id=review.source_id,employee_ids=review.employee_ids,effective_from=str(review.effective_from),effective_to=str(review.effective_to))
        result.update(rule_version=selected,input_digest=digest(dict(coverage=result['input_digest'],rule_version=selected)),message=message+' 本次明确使用所选核对版本；固定参数仍仅展示，未启用版本。')
    if business_type=='business_trip':result['business_type']='business_trip'
    return result
