"""普通白班无需打卡的出差单列分钟；不修改出勤、异常或工资算法。"""
import json
from datetime import date,timedelta
from sqlalchemy import select
from app.models.trip_execution import TripExecutionVersion,TripExecutionEvent
from app.models.public_outing_version import PublicOutingRuleVersion
from app.models.day_policy import AttendanceDayVersion
from app.models.system import Employee
from app.services import public_outing_versions as reviews,day_policies,day_policy_rules
from app.services.public_outing_minute_trial import parameters,calculate
from app.services.rule_versions import digest

POLICY='trip-daily-separate-v1'
NOTICE='单列已核对出差分钟，尚未并入出勤、异常处理、工资或调休'

def basis(row):
    return {k:(str(getattr(row,k)) if k in ('start_date','end_date') else getattr(row,k)) for k in ('name','replaces_id','rule_version_id','day_version_id','day_event_id','employee_ids','start_date','end_date','snapshot','created_by')}

def verify(row):
    if not isinstance(row.name,str) or not row.name.strip() or len(row.name)>100:raise ValueError('出差计时方案名称无法核对')
    if reviews.ids(row.employee_ids)!=row.employee_ids or len(row.employee_ids)>200 or not 0<=(row.end_date-row.start_date).days<=30 or row.start_date<=date.min+timedelta(days=2) or row.end_date>=date.max-timedelta(days=2):raise ValueError('出差计时方案员工或日期无法核对')
    if not isinstance(row.snapshot,dict) or set(row.snapshot)!= {'policy','rule_digest','day_digest'} or row.snapshot.get('policy')!=POLICY or digest(basis(row))!=row.digest:raise ValueError('出差计时方案核对信息无法核对，原资料保留')

async def load(db):
    rows=(await db.scalars(select(TripExecutionVersion).order_by(TripExecutionVersion.id).execution_options(populate_existing=True))).all()
    events=(await db.scalars(select(TripExecutionEvent).order_by(TripExecutionEvent.id).execution_options(populate_existing=True))).all()
    latest={}
    for event in events:
        if event.action not in ('enabled','stopped') or not isinstance(event.reason,str) or not event.reason.strip() or type(event.actor_id) is not int or event.actor_id<=0:raise ValueError('出差计时启停记录无法核对')
        latest[event.version_id]=event
    if set(latest)-{r.id for r in rows}:raise ValueError('出差计时启停记录缺少对应方案')
    return rows,events,latest

def current(rows,latest,*,verify_versions=True):
    published={r.id:r for r in rows if r.id in latest};replaced={}
    for row in published.values():
        if verify_versions:verify(row)
        if row.replaces_id is not None:
            old=published.get(row.replaces_id)
            if old is None or old.id>=row.id or old.employee_ids!=row.employee_ids or (old.start_date,old.end_date)!=(row.start_date,row.end_date) or old.id in replaced:raise ValueError('出差计时方案接替关系无法核对')
            replaced[old.id]=row.id
    return [(r,latest[r.id]) for r in published.values() if r.id not in replaced]

async def references(db,row):
    verify(row)
    review=await db.get(PublicOutingRuleVersion,row.rule_version_id,populate_existing=True)
    plan=await db.get(AttendanceDayVersion,row.day_version_id,populate_existing=True)
    if review is None or plan is None:raise ValueError('出差核对版本或归属版本不存在')
    state,message=await reviews.state(db,review)
    if state!='review_only':raise ValueError(message)
    settings=review.snapshot
    if settings['kind']!='trip' or settings['punch_required'] or settings['count_rest_days']:raise ValueError('首批只支持普通工作日出差、不需打卡且不含休息日的规则')
    parameters(settings)
    if review.digest!=row.snapshot['rule_digest'] or plan.digest!=row.snapshot['day_digest']:raise ValueError('绑定的采用的规则或日期方案已变化')
    if not set(row.employee_ids)<=set(review.employee_ids) or not review.effective_from<=row.start_date<=row.end_date<=review.effective_to:raise ValueError('员工或日期超出出差核对版本')
    day_policy_rules.verify(plan);day_policy_rules.supported(plan.snapshot)
    if plan.snapshot['scenario']!='business_trip' or plan.snapshot['method']!='schedule_day':raise ValueError('请选择出差的排班日归属方案')
    await day_policies.references(db,plan.snapshot)
    people=(await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids)).order_by(Employee.id).with_for_update(read=True).execution_options(populate_existing=True))).all()
    if {e.id for e in people}!=set(row.employee_ids) or any(e.status not in ('active','probation') for e in people):raise ValueError('计时方案员工不存在或已停用')
    active=await day_policies.active(db)
    for person in people:
        for offset in range((row.end_date-row.start_date).days+1):
            day=row.start_date+timedelta(days=offset);chosen=day_policy_rules.choose(active,person,day,'business_trip')
            if chosen is None or chosen[0].id!=row.day_version_id or chosen[1].id!=row.day_event_id or chosen[1].action!='enabled':raise ValueError('所选出差归属版本尚未启用、已暂停或已被其他版本接替，请重新核对')
    return review,plan

async def save(db,*,name,rule_version_id,expected_rule_digest,day_version_id,expected_day_digest,day_event_id,employee_ids,start_date,end_date,replaces_id,actor):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    row=TripExecutionVersion(name=name.strip(),rule_version_id=rule_version_id,day_version_id=day_version_id,day_event_id=day_event_id,employee_ids=reviews.ids(employee_ids),start_date=start_date,end_date=end_date,replaces_id=replaces_id,snapshot=dict(policy=POLICY,rule_digest=expected_rule_digest,day_digest=expected_day_digest),created_by=actor)
    row.digest=digest(basis(row));await references(db,row)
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
    if row is None or row.digest!=checksum:raise ValueError('出差计时方案不存在或已变化，请刷新')
    verify(row);heads=current(rows,latest);last=latest.get(row.id)
    if last and row.id not in {r.id for r,e in heads}:raise ValueError('该出差计时方案已被接替，不能再启停')
    await protect(db,row.employee_ids,row.start_date,row.end_date)
    # 仅重放同一事件或紧接相同操作可幂等；过期的更早状态不能覆盖。
    previous=next((e for e in reversed(events) if e.version_id==row.id and (not last or e.id<last.id)),None)
    if last and last.action==action and expected_event_id in (last.id,previous.id if previous else 0):return row,last,True
    if expected_event_id!=(last.id if last else 0):raise ValueError('出差计时启停状态已变化，请刷新后重试')
    if not last and action=='stopped':raise ValueError('方案尚未启用，不能暂停')
    if action=='enabled':
        from app.services.public_execution_guard import reject_other
        await reject_other(db,'trip',row)
        review,plan=await references(db,row)
        from app.services.public_outing_preview import evaluate
        people={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids)))).all()}
        from app.services.public_attendance_execution import statistical_overlap
        coexist=await statistical_overlap(db,row.employee_ids,row.start_date,row.end_date)
        coverage=await evaluate(db,people,row.start_date,row.end_date,plan.id,plan.digest,review.source_id,review=review,business_type='business_trip',coexist_keys=coexist)
        if any(item['status']!='ready' for item in coverage['items']):
            first=next(day for item in coverage['items'] for day in item['days'] if day['status']!='ready')
            raise ValueError(first['date']+'出差计时依据待核对：'+'；'.join(first['issues']))
        if row.replaces_id is not None and not last:
            if row.replaces_id not in {r.id for r,e in heads}:raise ValueError('待接替方案已被其他版本接替，请重新核对')
        for other,event in heads:
            if other.id==row.id or not last and other.id==row.replaces_id:continue
            if set(row.employee_ids)&set(other.employee_ids) and row.start_date<=other.end_date and row.end_date>=other.start_date:raise ValueError('同一员工和日期已有出差计时方案（含暂停范围），请明确接替，不能自动选择')
    event=TripExecutionEvent(version_id=row.id,action=action,reason=reason.strip(),actor_id=actor);db.add(event);await db.flush();return row,event,False

async def context(db,employee_ids,start,end):
    """按绑定的完整固定范围求摘要，保证单日、整月和不同查询员工范围得到相同引用。"""
    from app.services.public_outing_preview import evaluate
    rows,events,latest=await load(db);result={};targets=set(employee_ids)
    for row,event in current(rows,latest):
        if row.end_date<start or row.start_date>end or not targets.intersection(row.employee_ids):continue
        days=[row.start_date+timedelta(days=i) for i in range((row.end_date-row.start_date).days+1)]
        keys=[(eid,d) for eid in targets.intersection(row.employee_ids) for d in days if start<=d<=end]
        duplicate=set(keys)&set(result)
        try:
            if duplicate:raise ValueError('同一天命中多个出差计时方案，不能自动选版')
            if event.action!='enabled':raise ValueError('该日出差计时方案已暂停，不能回落旧规则')
            from app.services.public_execution_guard import reject_other
            await reject_other(db,'trip',row)
            review,plan=await references(db,row)
            people={e.id:e for e in (await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids)))).all()}
            from app.services.public_attendance_execution import statistical_overlap
            coexist=await statistical_overlap(db,row.employee_ids,row.start_date,row.end_date)
            coverage=await evaluate(db,people,row.start_date,row.end_date,plan.id,plan.digest,review.source_id,review=review,business_type='business_trip',coexist_keys=coexist)
            token=digest([POLICY,row.id,row.digest,event.id,event.action,row.day_event_id,coverage['input_digest']])
            by_key={(item['employee_id'],date.fromisoformat(day['date'])):day for item in coverage['items'] for day in item['days']}
            for key in keys:
                d=by_key[key]
                if d['status']!='ready':result[key]={'error':'；'.join(d['issues']),'token':digest([token,d['issues']])};continue
                calc=calculate(d['candidate_minutes'],review.snapshot)
                b=dict(policy=POLICY,execution_version_id=row.id,execution_name=row.name,execution_digest=row.digest,event_id=event.id,rule_version_id=review.id,rule_digest=review.digest,day_version_id=plan.id,day_digest=plan.digest,day_event_id=row.day_event_id,input_digest=token,parameters=parameters(review.snapshot),calculation=calc,coverage=d,basis=NOTICE)
                # 与数据库JSON回读使用同一结构，区间元组规范化为数组，避免刚重算就误报过期。
                b=json.loads(json.dumps(b,ensure_ascii=False))
                result[key]={'minutes':calc['trial_minutes'],'basis':b,'token':token}
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            for key in keys:result[key]={'error':str(exc),'token':digest([POLICY,row.id,row.digest,event.id,str(exc)])}
    return result

async def tokens(db,ids,start,end):
    try:return {key:[POLICY,value['token']] for key,value in (await context(db,ids,start,end)).items()}
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        # 无法定位损坏的已发布范围时保守提示需核对，不能默认有效。
        return {(eid,start+timedelta(days=i)):[POLICY,'出差计时方案无法核对',str(exc)] for eid in ids for i in range((end-start).days+1)}

async def view(db,row,latest,events):
    last=latest.get(row.id);state='draft';message='仅保存，未计时'
    try:
        verify(row)
        rows,_,_=await load(db);heads={r.id for r,e in current(rows,latest)}
        if last and row.id not in heads:state='replaced';message='已被新方案接替，不能回退'
        elif last and last.action=='stopped':state='stopped';message='已暂停，覆盖范围不能回落旧规则'
        else:
            await references(db,row)
            if last:state='enabled';message='已用于日报单列出差分钟，需正常重算'
    except (ValueError,TypeError,KeyError,AttributeError) as exc:state='needs_review';message=str(exc)
    return dict(id=row.id,name=row.name,replaces_id=row.replaces_id,rule_version_id=row.rule_version_id,day_version_id=row.day_version_id,day_event_id=row.day_event_id,employee_ids=row.employee_ids,start_date=str(row.start_date),end_date=str(row.end_date),digest=row.digest,state=state,message=message,last_event_id=last.id if last else 0,events=[dict(id=e.id,action=e.action,reason=e.reason,actor_id=e.actor_id,created_at=e.created_at.isoformat()) for e in events if e.version_id==row.id])
