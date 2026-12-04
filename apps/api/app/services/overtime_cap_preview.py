"""只读预览实际加班与有效申请的并集，不保存版本、不拦截任何业务。"""
from datetime import date,datetime,timedelta
from zoneinfo import ZoneInfo
from uuid import UUID
from sqlalchemy import select
from app.core.employment_dates import employment_day
from app.models.attendance import AttendanceSpecial,PunchRecord
from app.models.approval import FlowInstance
from app.models.system import User
from app.services import overtime_cap_rules as rules,overtime_execution,attendance_freshness,overtime_duration
from app.services import overtime_cap_utc
from app.services.daily_time_intervals import history_records, history_token
from app.services.overtime_intervals import subtract
from app.services.schedule_overtime_rest import trusted,attributed_day
from app.services.request_contract import RESERVED,normalize_detail,payload_hash
from app.services.overtime_completion import interval
from app.services.rule_versions import digest


def now():return datetime.now(ZoneInfo('Asia/Shanghai'))


def request_detail(inst,user):
    form=inst.form_snapshot
    if not isinstance(form,dict) or not isinstance(form.get('_request'),dict):raise ValueError('申请缺少可核对的来源')
    meta=form['_request'];owner=meta.get('owner_employee_id')
    if (user is None or user.status!='active' or type(owner) is not int or owner!=user.employee_id or
        owner!=form.get('applicant_employee_id') or form.get('request_type')!='overtime' or meta.get('version')!=1):
        raise ValueError('申请人员关联或类型无法核对')
    try:source=str(UUID(meta['source_id']))
    except (ValueError,TypeError,KeyError,AttributeError):raise ValueError('申请来源编号无法核对') from None
    if inst.business_id!='myreq-'+source or not inst.idempotency_key.startswith(('myreq:v1:','myreq:legacy:')):
        raise ValueError('申请来源标记无法核对')
    detail=normalize_detail('overtime',{k:v for k,v in form.items() if k not in RESERVED and not k.startswith('_')})
    if payload_hash('overtime',form.get('title'),detail,owner)!=meta.get('last_payload_hash',meta.get('payload_hash')):
        raise ValueError('申请内容与申请核对信息不一致')
    return detail,source


def owner_ids(inst,user,selected):
    form=inst.form_snapshot if isinstance(inst.form_snapshot,dict) else {}
    meta=form.get('_request') if isinstance(form.get('_request'),dict) else {}
    ids={i for i in [getattr(user,'employee_id',None),form.get('applicant_employee_id'),meta.get('owner_employee_id')] if type(i) is int}
    return ids&selected if ids else selected


async def application_spans(db,employees,start,end,exclude_instance_ids=()):
    from types import SimpleNamespace
    ids=set(employees);result={i:[] for i in ids};issues={i:[] for i in ids};refs={i:[] for i in ids};neighbors={i:{} for i in ids};seen={}
    a,b=start-timedelta(days=1),end+timedelta(days=1)
    instances=(await db.scalars(select(FlowInstance).where(FlowInstance.business_type=='overtime',
        FlowInstance.status.in_(['pending','approved'])).execution_options(populate_existing=True))).all()
    instances=[i for i in instances if i.id not in exclude_instance_ids]
    users={u.id:u for u in (await db.scalars(select(User).where(User.id.in_({i.applicant_id for i in instances})).execution_options(populate_existing=True))).all()}
    specials=(await db.scalars(select(AttendanceSpecial).where(AttendanceSpecial.special_type=='overtime',
        AttendanceSpecial.employee_id.in_(ids),AttendanceSpecial.start_date<=b,AttendanceSpecial.end_date>=a)
        .execution_options(populate_existing=True))).all()
    specials=[r for r in specials if r.approval_instance_id not in exclude_instance_ids]
    by_inst={}
    for r in specials:
        if r.approval_instance_id in by_inst and r.status=='approved':
            issues[r.employee_id].append('同一申请关联多个加班记录，请HR核对')
        by_inst.setdefault(r.approval_instance_id,[]).append(r)
    handled=set()
    for inst in instances:
        user=users.get(inst.applicant_id);targets=owner_ids(inst,user,ids)
        if not targets:continue
        form=inst.form_snapshot if isinstance(inst.form_snapshot,dict) else {}
        try:rough=date.fromisoformat(form.get('ot_date',''))
        except (ValueError,TypeError):rough=None
        if rough is not None and not a<=rough<=b:continue
        try:
            detail,source=request_detail(inst,user)
            owner=form['applicant_employee_id'];s,e,x,y=interval(detail)
            row=SimpleNamespace(start_date=s,end_date=e,employee_id=owner)
            if not employees[owner].hire_date or s>=employment_day(employees[owner].hire_date):pass
            else:raise ValueError('申请日期早于入职日期，请HR核对')
            if source in seen:raise ValueError('有效申请的来源编号重复，请HR核对')
            seen[source]=inst.id
            linked=by_inst.get(inst.id,[])
            if inst.status=='approved':
                if len(linked)!=1:raise ValueError('已批准申请缺少唯一的加班业务记录，请HR核对')
                actual=linked[0];handled.add(actual.id);await trusted(db,actual)
                if actual.status=='cancelled':continue
                if actual.status!='approved':raise ValueError('已批准申请的业务状态无法核对')
            elif any(r.status=='approved' for r in linked):raise ValueError('待审批申请已有生效加班记录，请HR核对')
            day=await attributed_day(db,row)
            end_minute=(e-s).days*1440+y
            spans=rules.absolute(s,[[x,end_minute]])
            if not start<=day<=end:
                neighbors[owner].setdefault(day,[]).extend(spans)
                continue
            result[owner].append((day,spans))
            refs[owner].append(dict(instance_id=inst.id,status=inst.status,attribution_date=str(day),
                source_id=source,payload_hash=payload_hash('overtime',form.get('title'),detail,owner),intervals=spans))
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            for eid in targets:issues[eid].append(f'申请#{inst.id}：{exc}')
    for r in specials:
        if r.id not in handled and r.status=='approved' and start<=r.start_date<=end:
            issues[r.employee_id].append(f'加班记录#{r.id}缺少可核对的有效申请来源')
    return result,issues,refs,neighbors


def duration_basis_intervals(basis, snapshot, day, approved_refs=None):
    """Check the daily duration and return only actual punch spans for the period union."""
    mode = basis.get('judge_mode')
    if overtime_duration.POLICIES.get(mode) != basis['policy'] or mode != snapshot['judge_mode']:
        raise ValueError('日报的加班时长判定与已启用规则不一致，请先重算')
    cross = bool(basis.get('ownership'))
    approvals = rules.spans(basis.get('approval_intervals'), cross=cross)
    approved_minutes = basis.get('approval_minutes')
    if type(approved_minutes) is not int or approved_minutes != rules.minutes(approvals):
        raise ValueError('日报的审批加班时段与分钟不一致，请先重算')
    if approved_refs is not None:
        verified = []
        used_ids = set()
        for record in basis['source_records']:
            if record['status'] != 'approved' or record.get('tail'):
                continue
            reference = approved_refs.get(record['instance_id'])
            original = rules.absolute(day, [overtime_duration.approval_span(record, day)])
            if (not reference or reference['source_id'] != record['source_id'] or
                reference['attribution_date'] != str(day) or original != reference['intervals']):
                raise ValueError('日报所用的审批时段与本期有效申请不一致，请先核对')
            if record['instance_id'] in used_ids:
                raise ValueError('日报重复引用了同一条加班审批，请先重算')
            used_ids.add(record['instance_id'])
            verified.extend(reference['intervals'])
        if used_ids != approved_refs.keys() or subtract(rules.absolute(day, approvals), verified):
            raise ValueError('日报与本期有效申请的来源不完整，请先核对并重算')
    actual = []
    expected = approved_minutes
    if mode == overtime_duration.SHORTER:
        actual = rules.spans(basis.get('punch_intervals'), cross=cross)
        punch_minutes = basis.get('punch_minutes')
        if type(punch_minutes) is not int or punch_minutes != rules.minutes(actual):
            raise ValueError('日报的实际打卡时段与分钟不一致，请先重算')
        if basis.get('punch_incomplete') is not False:
            raise ValueError('日报有打卡无法完整配对，周月上限须先核对实际时段')
        expected = min(approved_minutes, punch_minutes)
    raw = basis.get('raw_minutes')
    if type(raw) is not int or raw != expected:
        raise ValueError('日报的加班原始分钟与判定方式不一致，请先重算')
    return actual


def actual_spans(clock, states, eid, row, approved_refs=None):
    day = row.work_date
    basis = row.overtime_basis
    if not isinstance(basis,dict):raise ValueError('日报缺少取整前实际加班依据，请核对规则并重算')
    pairs = [(v,e) for v,e in states if v.id == basis.get('version_id') and e.id == basis.get('event_id')
             and e.action == 'enabled' and overtime_execution.matches(v,eid,day)]
    if len(pairs) != 1 or pairs[0][0].digest != basis.get('digest') or row.rule_version != overtime_execution.reference(basis):
        raise ValueError('日报引用的加班规则版本无法核对，请先重算')
    settings = pairs[0][0].snapshot
    raw = basis.get('raw_minutes')
    if basis.get('policy') in overtime_cap_utc.POLICIES:
        actual = clock.daily(day, basis, settings, approved_refs)
    else:
        if basis.get('policy') in overtime_duration.POLICIES.values():
            normalized = duration_basis_intervals(basis, settings, day, approved_refs)
        else:
            if basis.get('policy') not in ('approved-crossday-v1','approved-interval-v1',overtime_execution.POLICY):
                raise ValueError('实际加班的计算方式无法核对')
            value = basis.get('accepted_intervals')
            if value is None and raw == 0 and type(raw) is int:
                value = []
            normalized = rules.spans(value, cross=basis.get('policy') == 'approved-crossday-v1')
            if type(raw) is not int or rules.minutes(normalized) != raw:
                raise ValueError('实际加班原始分钟与时段不一致，请先重算')
        actual = clock.wall(day, rules.absolute(day, normalized))
        if clock.timed and rules.minutes(actual, scale=clock.scale) != rules.minutes(normalized):
            raise ValueError('旧日报的钟表分钟与当日时区的真实时长不一致，请先重算。')
    effective = basis.get('effective_minutes')
    if (type(effective) is not int or effective != overtime_execution.effective_minutes(raw, settings)
            or effective != sum(getattr(row,k) for k in ('workday_ot_minutes','restday_ot_minutes','holiday_ot_minutes'))):
        raise ValueError('日报加班结果与原始分钟规则不一致，请先重算')
    return actual


async def evaluate(db,employees,start,end,limit,*,exclude_instance_ids=(),candidate=None):
    instant=now();today=instant.date();ids=set(employees);days=[start+timedelta(days=i) for i in range((end-start).days+1)]
    rows=[];pending={};global_issue=None;states=[]
    try:
        rows,pending=await attendance_freshness.status(db,ids,start-timedelta(days=1),end+timedelta(days=1))
        states=await overtime_execution.states(db)
    except (ValueError,TypeError,KeyError,AttributeError) as exc:global_issue='考勤输入依据暂无法核对：'+str(exc)
    mapping={(r.employee_id,r.work_date):r for r in rows}
    apps,app_issues,refs,neighbors=await application_spans(db,employees,start,end,exclude_instance_ids)
    if candidate is not None and candidate['employee_id'] in employees and start<=candidate['day']<=end:
        apps[candidate['employee_id']].append((candidate['day'],candidate['intervals']))
    histories_by_employee = {}
    for (eid, day), history in (await history_records(db, ids, start-timedelta(days=1), end+timedelta(days=1))).items():
        histories_by_employee.setdefault(eid, {})[day] = history
    timed_employees = {row.employee_id for row in rows if isinstance(row.overtime_basis, dict)
                       and row.overtime_basis.get('policy') in overtime_cap_utc.POLICIES}
    future_punches=set((await db.execute(select(PunchRecord.employee_id,PunchRecord.work_date).where(
        PunchRecord.employee_id.in_(ids),PunchRecord.work_date>=today-timedelta(days=1),PunchRecord.work_date>=start,
        PunchRecord.work_date<=end,PunchRecord.effective()))).all())
    result=[]
    for eid,emp in employees.items():
        actual=[];requests=[];issues=app_issues[eid][:];detail=[];actual_refs=[];groups={}
        histories = histories_by_employee.get(eid, {})
        timed = (eid in timed_employees or any(start <= day <= end for day in histories)
                 or any(day in histories for day in neighbors[eid]))
        clock = overtime_cap_utc.EmployeeClock(histories, timed=timed)
        converted_apps = {}
        approved_refs = {}
        for ref in refs[eid]:
            owner = date.fromisoformat(ref['attribution_date'])
            if owner in histories:
                ref['timezone_history'] = history_token(histories[owner])
            if ref['status'] == 'approved':
                approved_refs.setdefault(ref['attribution_date'], {})[ref['instance_id']] = ref
        if global_issue:issues.append(global_issue)
        for day,values in apps[eid]:
            try:
                values = clock.wall(day, values)
            except (ValueError, OverflowError) as exc:
                issues.append(f'{day}：申请时段待核对：{exc}')
                continue
            requests.extend(values)
            converted_apps.setdefault(day, []).extend(values)
            groups.setdefault(day,[]).extend(values)
        for day in days:
            day_issues=[];accepted=[];row=mapping.get((eid,day))
            local_today = today
            in_service=(not emp.hire_date or day>=employment_day(emp.hire_date)) and (not emp.leave_date or day<=employment_day(emp.leave_date))
            if in_service:
                try:
                    local_today = clock.today(day, instant)
                    if row is None:
                        if day<=local_today:raise ValueError('缺少日报，不能把实际加班当作0，请先核对排班并重算')
                        if (eid,day) in future_punches:raise ValueError('未来日期存在打卡，实际发生时间待核对')
                    else:
                        if day>local_today:raise ValueError('未来日期存在日报，实际发生时间待核对')
                        if (eid,day) in pending:raise ValueError(pending[(eid,day)])
                        actual_day = actual_spans(clock, states, eid, row, approved_refs.get(str(day), {}))
                        if any(y>clock.cutoff(instant) for _,y in actual_day):raise ValueError('日报包含尚未发生的实际时段，请HR核对')
                        accepted=actual_day
                        actual_refs.append(dict(daily_id=row.id,date=str(day),basis_digest=digest(row.overtime_basis),input_signature=row.input_signature))
                except (ValueError,TypeError,KeyError,AttributeError) as exc:day_issues.append(str(exc))
            actual.extend(accepted);groups.setdefault(day,[]).extend(accepted)
            application=converted_apps.get(day, [])
            detail.append(dict(date=str(day),actual_minutes=None if day_issues else rules.minutes(accepted, scale=clock.scale),
                application_minutes=rules.minutes(application, scale=clock.scale),
                merged_minutes=rules.minutes(accepted+application, scale=clock.scale),
                actual_state='needs_review' if day_issues else 'reviewed' if row else 'not_yet_occurred' if day>=local_today else 'outside_employment',issues=day_issues))
            issues.extend(f'{day}：{message}' for message in day_issues)
        for day,values in neighbors[eid].items():
            try:
                groups.setdefault(day,[]).extend(clock.wall(day, values))
            except (ValueError, OverflowError) as exc:
                issues.append(f'{day}：相邻日期的申请时段待核对：{exc}')
        for row in rows:
            if row.employee_id!=eid or start<=row.work_date<=end:continue
            try:
                basis=row.overtime_basis
                if not isinstance(basis,dict):continue
                if basis.get('policy') in overtime_cap_utc.POLICIES:
                    if not basis.get('cross_day'):
                        continue
                    values = actual_spans(clock, states, eid, row)
                elif basis.get('policy') in overtime_duration.POLICIES.values():
                    if not basis.get('ownership'):
                        continue
                    version = next((version for version, _ in states if version.id == basis.get('version_id')), None)
                    if version is None:
                        raise ValueError('相邻日报引用的加班版本无法核对')
                    values = clock.wall(row.work_date, rules.absolute(row.work_date,
                        duration_basis_intervals(basis, version.snapshot, row.work_date)))
                else:
                    values=clock.wall(row.work_date, rules.absolute(row.work_date,
                        rules.spans(basis.get('accepted_intervals'),cross=basis.get('policy')=='approved-crossday-v1')))
                overlaps=any(min(b,d)>max(a,c) for a,b in values for owner,spans in groups.items() if start<=owner<=end for c,d in spans)
                if overlaps:
                    if (eid,row.work_date) in pending:raise ValueError('相邻日实际时段的日报已过期')
                    groups.setdefault(row.work_date,[]).extend(values)
            except (ValueError,TypeError,KeyError):
                if isinstance(row.overtime_basis,dict) and (row.overtime_basis.get('policy')=='approved-crossday-v1' or
                    (row.overtime_basis.get('policy') in overtime_cap_utc.POLICIES and row.overtime_basis.get('cross_day')) or
                    (row.overtime_basis.get('policy') in overtime_duration.POLICIES.values() and row.overtime_basis.get('ownership'))):
                    issues.append('相邻日期跨夜实际时段无法核对')
        if rules.cross_owner_conflict(groups):issues.append('不同归属日认领了重叠的实际时段，请先核对跨天归属')
        item=rules.summary(actual,requests,limit,issues,scale=clock.scale)
        item.update(employee_id=eid,employee_name=emp.name,employee_no=emp.employee_no,days=detail,
            application_refs=refs[eid],actual_refs=actual_refs)
        result.append(item)
    return dict(preview_only=True,as_of=instant.isoformat(),start_date=str(start),end_date=str(end),items=result,
        message='仅为截至本次核对时点的预览，不预测尚未提交的加班；未来日期只计有效申请，今天或以前缺少日报仍须核对。本次只预览，不改变考勤、审批或工资；申请和审批是否受限，以另行启用的加班上限版本为准。')
