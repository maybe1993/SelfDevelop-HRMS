"""明确启用公出实际出勤方案；旧单列分钟方案不自动升级。"""
from datetime import date, timedelta
from sqlalchemy import select

from app.models.public_attendance import PublicAttendanceVersion, PublicAttendanceEvent
from app.models.public_outing_version import PublicOutingRuleVersion
from app.models.day_policy import AttendanceDayVersion
from app.models.system import Employee
from app.services import public_outing_versions as reviews, day_policies, day_policy_rules
from app.services.rule_versions import digest

POLICY = 'public-attendance-execution-v1'
KINDS = {'outing':'outing', 'trip':'business_trip'}
FIELDS = ('name','replaces_id','outing_rule_id','outing_day_id','outing_event_id',
          'trip_rule_id','trip_day_id','trip_event_id','employee_ids','start_date','end_date','snapshot','created_by')
NOTICE = '按实际有效分钟计出勤，与打卡和已启用豁免合并且不重复；原单列统计、申请额度及原卡保留，不自动产生加班，已锁定工资不改'


def basis(row):
    return {k:str(getattr(row,k)) if k in ('start_date','end_date') else getattr(row,k) for k in FIELDS}


def verify(row):
    if not isinstance(row.name,str) or not row.name.strip() or len(row.name)>100:
        raise ValueError('请填写可辨认的公出出勤方案名称')
    if (reviews.ids(row.employee_ids)!=row.employee_ids or len(row.employee_ids)>200
            or row.start_date<=date.min+timedelta(days=2) or row.end_date>=date.max-timedelta(days=2)
            or not 0<=(row.end_date-row.start_date).days<=30):
        raise ValueError('公出出勤方案员工或日期无法核对，请选择最多200人、31天')
    if type(row.created_by) is not int or row.created_by<=0:
        raise ValueError('公出出勤方案缺少保存人')
    keys={'policy'}
    bound=[]
    for kind in KINDS:
        values=[getattr(row,kind+'_'+key) for key in ('rule_id','day_id','event_id')]
        if values==[None]*3:continue
        if any(type(v) is not int or v<=0 for v in values):
            raise ValueError('每种公出须完整绑定核对版本和已启用归属，不能只填一部分')
        keys.update((kind+'_rule_digest',kind+'_day_digest'));bound.append(kind)
    if (not bound or not isinstance(row.snapshot,dict) or set(row.snapshot)!=keys
            or row.snapshot.get('policy')!=POLICY or digest(basis(row))!=row.digest):
        raise ValueError('公出出勤方案内容或绑定依据无法核对，请重新核对并另存版本')


async def load(db):
    rows=(await db.scalars(select(PublicAttendanceVersion).order_by(PublicAttendanceVersion.id).execution_options(populate_existing=True))).all()
    events=(await db.scalars(select(PublicAttendanceEvent).order_by(PublicAttendanceEvent.id).execution_options(populate_existing=True))).all()
    latest={}
    for e in events:
        if e.action not in ('enabled','stopped') or not isinstance(e.reason,str) or not e.reason.strip() or type(e.actor_id) is not int or e.actor_id<=0:
            raise ValueError('公出出勤启停历史无法核对')
        latest[e.version_id]=e
    if set(latest)-{r.id for r in rows}:raise ValueError('公出出勤启停历史缺少对应方案')
    return rows,events,latest


def current(rows,latest):
    published={r.id:r for r in rows if r.id in latest};replaced={}
    for row in published.values():
        verify(row)
        if row.replaces_id is not None:
            old=published.get(row.replaces_id)
            if (old is None or old.id>=row.id or old.employee_ids!=row.employee_ids
                    or (old.start_date,old.end_date)!=(row.start_date,row.end_date) or old.id in replaced):
                raise ValueError('公出出勤方案接替关系无法核对')
            replaced[old.id]=row.id
    return [(r,latest[r.id]) for r in published.values() if r.id not in replaced]


async def references(db,row,*,locking=False):
    verify(row)
    people=(await db.scalars(select(Employee).where(Employee.id.in_(row.employee_ids)).execution_options(populate_existing=True))).all()
    if {p.id for p in people}!=set(row.employee_ids) or any(p.status not in ('active','probation') for p in people):
        raise ValueError('方案中的员工不存在或已停用，请重新核对')
    active=await day_policies.active(db);bindings={}
    for kind,scene in KINDS.items():
        rule_id=getattr(row,kind+'_rule_id')
        if rule_id is None:continue
        review=await db.get(PublicOutingRuleVersion,rule_id,populate_existing=True)
        plan=await db.get(AttendanceDayVersion,getattr(row,kind+'_day_id'),populate_existing=True)
        if review is None or plan is None:raise ValueError('公出核对版本或归属版本不存在')
        if locking:
            from app.models.attendance import OutingRule
            await db.scalar(select(OutingRule).where(OutingRule.id==review.source_id).with_for_update().execution_options(populate_existing=True))
        state,message=await reviews.state(db,review)
        if state!='review_only':raise ValueError(message)
        if review.snapshot['kind']!=kind:raise ValueError('外出、出差核对版本与方案用途不一致')
        if (review.digest!=row.snapshot[kind+'_rule_digest'] or plan.digest!=row.snapshot[kind+'_day_digest']
                or not set(row.employee_ids)<=set(review.employee_ids)
                or not review.effective_from<=row.start_date<=row.end_date<=review.effective_to):
            raise ValueError('公出参数、员工或日期与绑定的核对版本不一致')
        day_policy_rules.verify(plan);day_policy_rules.supported(plan.snapshot)
        if plan.snapshot['scenario']!=scene or plan.snapshot['method']!='schedule_day':
            raise ValueError('请分别选择外出、出差已启用的排班日归属方案')
        await day_policies.references(db,plan.snapshot)
        for person in people:
            for offset in range((row.end_date-row.start_date).days+1):
                chosen=day_policy_rules.choose(active,person,row.start_date+timedelta(days=offset),scene)
                if (chosen is None or chosen[0].id!=plan.id or chosen[1].id!=getattr(row,kind+'_event_id')
                        or chosen[1].action!='enabled'):
                    raise ValueError('公出归属尚未启用、已暂停或已被接替，请重新绑定核对')
        bindings[scene]=(review,plan)
    return bindings


async def save(db,*,name,employee_ids,start_date,end_date,replaces_id,outing,trip,actor):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    values={};snapshot={'policy':POLICY}
    for kind,setting in [('outing',outing),('trip',trip)]:
        for suffix in ('rule_id','day_id','event_id'):
            values[kind+'_'+suffix]=setting[suffix] if setting else None
        if setting:
            snapshot[kind+'_rule_digest']=setting['expected_rule_digest']
            snapshot[kind+'_day_digest']=setting['expected_day_digest']
    row=PublicAttendanceVersion(name=name.strip(),employee_ids=reviews.ids(employee_ids),
        start_date=start_date,end_date=end_date,replaces_id=replaces_id,snapshot=snapshot,created_by=actor,**values)
    row.digest=digest(basis(row));await references(db,row,locking=True)
    rows,_,latest=await load(db);heads=current(rows,latest)
    if replaces_id is not None:
        old=next((r for r,e in heads if r.id==replaces_id),None)
        if old is None or (old.employee_ids,old.start_date,old.end_date)!=(row.employee_ids,start_date,end_date):
            raise ValueError('接替须选择当前方案，员工和日期完全一致；不能自动缩小或扩大')
    for old in rows:
        if basis(old)==basis(row):return old,True
    db.add(row);await db.flush();return row,False


async def action(db,*,version_id,checksum,expected_event_id,action,reason,actor):
    from app.services.attendance_freshness import lock_sources
    from app.services.attendance_locks import protect
    await lock_sources(db)
    if action not in ('enabled','stopped') or not reason.strip():raise ValueError('请选择启用或暂停并填写原因')
    rows,events,latest=await load(db);row=next((r for r in rows if r.id==version_id),None)
    if row is None or row.digest!=checksum:raise ValueError('公出出勤方案不存在或已变化，请刷新')
    verify(row);heads=current(rows,latest);last=latest.get(row.id)
    if last and row.id not in {r.id for r,e in heads}:raise ValueError('该公出出勤方案已被接替，不能再启停')
    await protect(db,row.employee_ids,row.start_date,row.end_date,neighbors=True)
    previous=next((e for e in reversed(events) if e.version_id==row.id and (not last or e.id<last.id)),None)
    if last and last.action==action and expected_event_id in (last.id,previous.id if previous else 0):return row,last,True
    if expected_event_id!=(last.id if last else 0):raise ValueError('启停状态已变化，请刷新后再操作')
    if not last and action=='stopped':raise ValueError('方案尚未启用，不能暂停')
    if action=='enabled':
        bindings=await references(db,row,locking=True)
        if row.replaces_id is not None and not last and row.replaces_id not in {r.id for r,e in heads}:
            raise ValueError('待接替方案已被其他版本接替，请重新核对')
        for other,e in heads:
            if other.id==row.id or not last and other.id==row.replaces_id:continue
            if set(other.employee_ids)&set(row.employee_ids) and row.start_date<=other.end_date and row.end_date>=other.start_date:
                raise ValueError('同一员工日期已有公出出勤方案（含暂停范围），请明确接替')
        from app.services.public_attendance_context import evaluate_version
        await evaluate_version(db,row,bindings)
    event=PublicAttendanceEvent(version_id=row.id,action=action,reason=reason.strip(),actor_id=actor)
    db.add(event);await db.flush();return row,event,False


async def context(db,employee_ids,start,end):
    rows,_,latest=await load(db);result={};targets=set(employee_ids)
    for row,event in current(rows,latest):
        if row.end_date<start or row.start_date>end or not targets.intersection(row.employee_ids):continue
        keys=[(eid,row.start_date+timedelta(days=i)) for eid in targets.intersection(row.employee_ids)
              for i in range((row.end_date-row.start_date).days+1) if start<=row.start_date+timedelta(days=i)<=end]
        try:
            if set(keys)&set(result):raise ValueError('同一员工日期命中多个公出出勤方案')
            if event.action!='enabled':raise ValueError('公出出勤方案已暂停，不能回落旧规则')
            bindings=await references(db,row)
            from app.services.public_attendance_context import evaluate_version
            values,source_digest=await evaluate_version(db,row,bindings)
            token=digest([POLICY,row.id,row.digest,event.id,event.action,source_digest])
            for key in keys:
                result[key]=dict(values[key],token=token,basis=dict(policy=POLICY,execution_version_id=row.id,
                    execution_name=row.name,execution_digest=row.digest,event_id=event.id,
                    bindings=row.snapshot,input_digest=token,message=NOTICE))
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            for key in keys:result[key]={'error':str(exc),'token':digest([POLICY,row.id,row.digest,event.id,str(exc)])}
    return result


async def view(db,row,latest,events):
    last=latest.get(row.id);state='draft';message='仅保存，尚未用于出勤'
    try:
        verify(row);rows,_,_=await load(db);heads={r.id for r,e in current(rows,latest)}
        if last and row.id not in heads:state='replaced';message='已被新方案接替，不能回退'
        elif last and last.action=='stopped':state='stopped';message='已暂停，覆盖范围不能回落旧规则'
        else:
            await references(db,row)
            if last:state='enabled';message='已用于实际出勤，请重算考勤后查看结果'
    except (ValueError,TypeError,KeyError,AttributeError) as exc:state='needs_review';message=str(exc)
    return dict(id=row.id,**basis(row),digest=row.digest,state=state,message=message,last_event_id=last.id if last else 0,
                events=[dict(id=e.id,action=e.action,reason=e.reason,actor_id=e.actor_id,created_at=e.created_at.isoformat()) for e in events if e.version_id==row.id])


async def protect_rule(db,source_id):
    from app.services.attendance_freshness import lock_sources
    from app.services.attendance_locks import protect
    await lock_sources(db)
    rows,_,latest=await load(db)
    reviews_rows=(await db.scalars(select(PublicOutingRuleVersion).where(PublicOutingRuleVersion.source_id==source_id))).all()
    ids={r.id for r in reviews_rows}
    for row,event in current(rows,latest):
        if row.outing_rule_id in ids or row.trip_rule_id in ids:
            await protect(db,row.employee_ids,row.start_date,row.end_date,neighbors=True)


async def statistical_overlap(db,employee_ids,start,end):
    """只有明确启用的双类型出勤方案，允许旧单列只统计自己那一类。

    不放开两个旧单列方案的互斥，不跳过批准来源、旧计时参数或日期核对。
    只读预览没有这项绑定，继续按原限制提示待核对。
    """
    rows,_,latest=await load(db);targets=set(employee_ids);result={}
    for row,event in current(rows,latest):
        if (event.action!='enabled' or row.outing_rule_id is None or row.trip_rule_id is None
                or row.end_date<start or row.start_date>end or not targets.intersection(row.employee_ids)):
            continue
        await references(db,row)
        token=digest([POLICY,row.id,row.digest,event.id,event.action])
        for eid in targets.intersection(row.employee_ids):
            for offset in range((row.end_date-row.start_date).days+1):
                day=row.start_date+timedelta(days=offset)
                if start<=day<=end:
                    if (eid,day) in result:raise ValueError('同一日期命中多个公出出勤方案，请先核对')
                    result[(eid,day)]=token
    return result
