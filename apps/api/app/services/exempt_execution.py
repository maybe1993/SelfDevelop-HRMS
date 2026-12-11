"""明确启用豁免方案；处理后的出勤供新工资试算采用。"""
import json
from datetime import date,timedelta
from sqlalchemy import select
from app.models.exempt_execution import ExemptExecutionVersion,ExemptExecutionEvent
from app.models.exempt_version import AttendanceExemptVersion
from app.models.day_policy import AttendanceDayVersion
from app.models.system import Employee
from app.services import exempt_versions as reviews,day_policies,day_policy_rules
from app.services.rule_versions import digest

POLICY='exempt-daily-v1'
NOTICE='按已启用方案处理考勤并用于新工资试算；原卡、原始异常、申请和额度保留，不增加加班，已锁定工资不改'

def basis(row):
    return {k:(str(getattr(row,k)) if k in ('start_date','end_date') else getattr(row,k)) for k in ('name','replaces_id','rule_version_id','day_version_id','day_event_id','employee_ids','start_date','end_date','snapshot','created_by')}

def verify(row):
    if not isinstance(row.name,str) or not row.name.strip() or len(row.name)>100:raise ValueError('豁免考勤方案名称无法核对')
    if reviews.ids(row.employee_ids)!=row.employee_ids or len(row.employee_ids)>200 or not 0<=(row.end_date-row.start_date).days<=30 or row.start_date<=date.min+timedelta(days=2) or row.end_date>=date.max-timedelta(days=2):raise ValueError('豁免考勤方案员工或日期无法核对')
    if not isinstance(row.snapshot,dict) or set(row.snapshot)!= {'policy','rule_digest','day_digest'} or row.snapshot.get('policy')!=POLICY or digest(basis(row))!=row.digest:raise ValueError('豁免考勤方案核对信息无法核对，原资料保留')

async def load(db):
    rows=(await db.scalars(select(ExemptExecutionVersion).order_by(ExemptExecutionVersion.id).execution_options(populate_existing=True))).all()
    events=(await db.scalars(select(ExemptExecutionEvent).order_by(ExemptExecutionEvent.id).execution_options(populate_existing=True))).all()
    latest={}
    for event in events:
        if event.action not in ('enabled','stopped') or not isinstance(event.reason,str) or not event.reason.strip() or type(event.actor_id) is not int or event.actor_id<=0:raise ValueError('豁免考勤启停记录无法核对')
        latest[event.version_id]=event
    if set(latest)-{r.id for r in rows}:raise ValueError('豁免考勤启停记录缺少对应方案')
    return rows,events,latest

def current(rows,latest,*,verify_versions=True):
    published={r.id:r for r in rows if r.id in latest};replaced={}
    for row in published.values():
        if verify_versions:verify(row)
        if row.replaces_id is not None:
            old=published.get(row.replaces_id)
            if old is None or old.id>=row.id or old.employee_ids!=row.employee_ids or (old.start_date,old.end_date)!=(row.start_date,row.end_date) or old.id in replaced:raise ValueError('豁免考勤方案接替关系无法核对')
            replaced[old.id]=row.id
    return [(r,latest[r.id]) for r in published.values() if r.id not in replaced]

async def references(db,row,*,locking=False):
    verify(row)
    review=await db.get(AttendanceExemptVersion,row.rule_version_id,populate_existing=True)
    plan=await db.get(AttendanceDayVersion,row.day_version_id,populate_existing=True)
    if review is None or plan is None:raise ValueError('豁免核对版本或归属版本不存在')
    state,message=await reviews.state(db,review)
    if state!='review_only':raise ValueError(message)
    if review.attendance_policy is None:raise ValueError('旧核对版本未配置全勤参数，请另存新版本')
    if locking:
        await reviews.catalog(db,lock=True)
        from app.models.attendance import AttendanceExempt
        await db.scalar(select(AttendanceExempt).where(AttendanceExempt.id==review.source_id).with_for_update().execution_options(populate_existing=True))
        await reviews.references(db,review.snapshot,review.employee_ids,lock=True)
        if (await reviews.state(db,review))[0]!='review_only':raise ValueError('豁免来源或假别已变化，请重新核对')
    if review.digest!=row.snapshot['rule_digest'] or plan.digest!=row.snapshot['day_digest']:raise ValueError('绑定的采用的规则或日期方案已变化')
    if not set(row.employee_ids)<=set(review.employee_ids) or not review.effective_from<=row.start_date<=row.end_date<=review.effective_to:raise ValueError('员工或日期超出豁免核对版本')
    day_policy_rules.verify(plan);day_policy_rules.supported(plan.snapshot)
    if plan.snapshot['scenario']!='exempt' or plan.snapshot['method']!='schedule_day':raise ValueError('请选择考勤豁免的排班日归属方案')
    await day_policies.references(db,plan.snapshot)
    people=(await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids)).execution_options(populate_existing=True))).all()
    if {e.id for e in people}!=set(row.employee_ids) or any(e.status not in ('active','probation') for e in people):raise ValueError('计时方案员工不存在或已停用')
    active=await day_policies.active(db)
    for person in people:
        for offset in range((row.end_date-row.start_date).days+1):
            day=row.start_date+timedelta(days=offset);chosen=day_policy_rules.choose(active,person,day,'exempt')
            if chosen is None or chosen[0].id!=row.day_version_id or chosen[1].id!=row.day_event_id or chosen[1].action!='enabled':raise ValueError('所选豁免归属版本尚未启用、已暂停或已被其他版本接替，请重新核对')
    return review,plan

async def save(db,*,name,rule_version_id,expected_rule_digest,day_version_id,expected_day_digest,day_event_id,employee_ids,start_date,end_date,replaces_id,actor):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row=ExemptExecutionVersion(name=name.strip(),rule_version_id=rule_version_id,day_version_id=day_version_id,day_event_id=day_event_id,employee_ids=reviews.ids(employee_ids),start_date=start_date,end_date=end_date,replaces_id=replaces_id,snapshot=dict(policy=POLICY,rule_digest=expected_rule_digest,day_digest=expected_day_digest),created_by=actor)
    row.digest=digest(basis(row));await references(db,row,locking=True)
    rows,events,latest=await load(db);active=current(rows,latest)
    if replaces_id is not None:
        old=next((r for r,e in active if r.id==replaces_id),None)
        if old is None or old.employee_ids!=row.employee_ids or (old.start_date,old.end_date)!=(start_date,end_date):raise ValueError('接替须明确选择尚未被接替的方案，员工和日期必须完全相同')
    for old in rows:
        if basis(old)==basis(row):return old,True
    db.add(row);await db.flush();return row,False

async def action(db,*,version_id,checksum,expected_event_id,action,reason,actor):
    from app.services.attendance_freshness import lock_sources
    from app.services.attendance_locks import protect
    await lock_sources(db)
    if action not in ('enabled','stopped') or not reason.strip():raise ValueError('请选择启用或暂停并填写原因')
    rows,events,latest=await load(db);row=next((r for r in rows if r.id==version_id),None)
    if row is None or row.digest!=checksum:raise ValueError('豁免考勤方案不存在或已变化，请刷新')
    verify(row);heads=current(rows,latest);last=latest.get(row.id)
    if last and row.id not in {r.id for r,e in heads}:raise ValueError('该豁免考勤方案已被接替，不能再启停')
    await protect(db,row.employee_ids,row.start_date,row.end_date,neighbors=True)
    # 仅重放同一事件或紧接相同操作可幂等；过期的更早状态不能覆盖。
    previous=next((e for e in reversed(events) if e.version_id==row.id and (not last or e.id<last.id)),None)
    if last and last.action==action and expected_event_id in (last.id,previous.id if previous else 0):return row,last,True
    if expected_event_id!=(last.id if last else 0):raise ValueError('豁免考勤启停状态已变化，请刷新后重试')
    if not last and action=='stopped':raise ValueError('方案尚未启用，不能暂停')
    if action=='enabled':
        review,plan=await references(db,row,locking=True)
        from app.services.exempt_full_preview import preview
        coverage=await preview(db,review.id,review.digest,plan.id,plan.digest,row.employee_ids,row.start_date,row.end_date)
        if not coverage['complete']:
            first=next(d for d in coverage['rows'] if d['issues']);raise ValueError(first['date']+'豁免考勤待核对：'+'；'.join(first['issues']))
        if row.replaces_id is not None and not last:
            if row.replaces_id not in {r.id for r,e in heads}:raise ValueError('待接替方案已被其他版本接替，请重新核对')
        for other,event in heads:
            if other.id==row.id or not last and other.id==row.replaces_id:continue
            if set(row.employee_ids)&set(other.employee_ids) and row.start_date<=other.end_date and row.end_date>=other.start_date:raise ValueError('同一员工和日期已有豁免考勤方案（含暂停范围），请明确接替，不能自动选择')
    event=ExemptExecutionEvent(version_id=row.id,action=action,reason=reason.strip(),actor_id=actor);db.add(event);await db.flush();return row,event,False

async def context(db,employee_ids,start,end):
    from app.services.exempt_full_preview import preview
    rows,events,latest=await load(db);result={};targets=set(employee_ids)
    from app.services.attendance_punch_tolerance import load_active_tolerances
    punch_tolerances = (await load_active_tolerances(db, targets, start, end)
                        if any(row.start_date <= end and row.end_date >= start
                               and targets.intersection(row.employee_ids) for row in rows) else {})
    for row,event in current(rows,latest):
        if row.end_date<start or row.start_date>end or not targets.intersection(row.employee_ids):continue
        keys=[(eid,row.start_date+timedelta(days=i)) for eid in targets.intersection(row.employee_ids) for i in range((row.end_date-row.start_date).days+1) if start<=row.start_date+timedelta(days=i)<=end]
        duplicate=set(keys)&set(result)
        try:
            if duplicate:raise ValueError('同一天命中多个豁免方案，不能自动选版')
            if event.action!='enabled':raise ValueError('该日豁免考勤已暂停，不能回落旧规则')
            review,plan=await references(db,row)
            coverage=await preview(db,review.id,review.digest,plan.id,plan.digest,row.employee_ids,row.start_date,row.end_date,locking=False)
            token=digest([POLICY,row.id,row.digest,event.id,event.action,row.day_event_id,coverage['basis_digest']])
            values={(d['employee_id'],date.fromisoformat(d['date'])):d for d in coverage['rows']}
            from app.models.attendance import ShiftSchedule,AttendanceShift
            shifts=(await db.execute(select(ShiftSchedule.employee_id,ShiftSchedule.work_date,AttendanceShift).join(AttendanceShift,AttendanceShift.id==ShiftSchedule.shift_id).where(ShiftSchedule.employee_id.in_(row.employee_ids),ShiftSchedule.work_date.between(row.start_date,row.end_date)))).all()
            tolerances={(eid,day):(s.late_tolerance_minutes,s.early_tolerance_minutes) for eid,day,s in shifts}
            for key in keys:
                d=values[key]
                if d['issues']:result[key]={'error':'；'.join(d['issues']),'token':digest([token,d['issues']])};continue
                result[key]=dict(token=token,coverage=d,policy=review.attendance_policy,tolerances=tolerances[key],basis=dict(policy=POLICY,execution_version_id=row.id,execution_name=row.name,execution_digest=row.digest,event_id=event.id,rule_version_id=review.id,rule_digest=review.digest,day_version_id=plan.id,day_digest=plan.digest,day_event_id=row.day_event_id,input_digest=token,parameters=review.attendance_policy,coverage=d,message=NOTICE))
                person_rule = punch_tolerances.get(key)
                if person_rule:
                    result[key]['alert_tolerances'] = [person_rule.late_tolerance, person_rule.early_tolerance]
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            for key in keys:result[key]={'error':str(exc),'token':digest([POLICY,row.id,row.digest,event.id,str(exc)])}
    return result

async def view(db,row,latest,events):
    last=latest.get(row.id);state='draft';message='仅保存，未用于考勤'
    try:
        verify(row);rows,_,_=await load(db);heads={r.id for r,e in current(rows,latest)}
        if last and row.id not in heads:state='replaced';message='已被新方案接替，不能回退'
        elif last and last.action=='stopped':state='stopped';message='已暂停，覆盖范围不能回落旧规则'
        else:
            await references(db,row)
            if last:state='enabled';message='已用于豁免考勤，请正常重算查看处理后的结果'
    except (ValueError,TypeError,KeyError,AttributeError) as exc:state='needs_review';message=str(exc)
    return dict(id=row.id,name=row.name,replaces_id=row.replaces_id,rule_version_id=row.rule_version_id,day_version_id=row.day_version_id,day_event_id=row.day_event_id,employee_ids=row.employee_ids,start_date=str(row.start_date),end_date=str(row.end_date),digest=row.digest,state=state,message=message,last_event_id=last.id if last else 0,events=[dict(id=e.id,action=e.action,reason=e.reason,actor_id=e.actor_id,created_at=e.created_at.isoformat()) for e in events if e.version_id==row.id])

async def protect_source(db,source_id=None,*,deleting=False):
    """已引用原设置不能删除；影响固定目录或原设置时保护已发布的期间。"""
    from app.services.attendance_freshness import lock_sources
    from app.services.attendance_locks import protect
    await lock_sources(db)
    rows,_,latest=await load(db)
    if not rows:return
    reviews=(await db.scalars(select(AttendanceExemptVersion).where(AttendanceExemptVersion.id.in_({r.rule_version_id for r in rows})))).all()
    ids={r.id for r in reviews if source_id is None or r.source_id==source_id}
    if deleting and any(r.rule_version_id in ids for r in rows):raise ValueError('已有豁免方案引用，不能移除原设置；请保留历史并暂停相关方案')
    for row,event in current(rows,latest):
        if row.rule_version_id in ids:await protect(db,row.employee_ids,row.start_date,row.end_date,neighbors=True)

async def protect_catalog(db):
    from app.api.auth import ApiError
    try:await protect_source(db)
    except ApiError as exc:
        if exc.code=='ATTENDANCE_PERIOD_LOCKED':raise ApiError('EXEMPT_CATALOG_LOCKED','有关联考勤期间已锁定，请联系负责全公司考勤的管理员核对；本次未保存',409) from None
        raise
