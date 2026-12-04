"""按已启用的加班版本汇总日报，应用门槛、取整及单日上限。"""
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from app.models.attendance import AttendanceSpecial, LeaveRecord
from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent
from app.services.rule_versions import scope, validate_version, validate_references, digest
from app.services.payroll_basis import OVERTIME_MULTIPLIERS
from app.services import overtime_duration

POLICY='attendance-ot-minutes-v1'
# 不支持的字段不能被悄悄忽略。仅这些固定组合可启用。
FIXED={'scope_type':'employee','judge_mode':'punch_only','need_approval':False,
       'pay_mode':'ot_pay','belong_mode':'start_day','fixed_belong_mode':'schedule_day',
       'type_judge':'schedule_calendar','carry_mode':'belong_date','overlap_punch_required':False,
       'max_minutes_per_month':0,'max_minutes_per_week':0,'apply_in_advance_days':0,
       'apply_max_defer_days':0,'show_month_accumulate':False,'rest_deduct_mode':'none',
       'rest_when':'on_calc','rest_deduct_scope':'shift_segment','rest_reduce_full_minutes':0,
       'rest_reduce_deduct_minutes':0,'business_trip_punch_mode':'system_overlap',
       'punch_window_start_min':0,'punch_window_end_min':0}


def uses_approval(mode):
    return mode == 'approval_n_punch_intersection' or mode in overtime_duration.POLICIES


def supported(row):
    validate_version(row)
    value=row.snapshot
    mode, approval = value.get('judge_mode'), value.get('need_approval')
    supported_mode = (mode == 'punch_only' and approval is False) or (uses_approval(mode) and approval is True)
    if not supported_mode or any(value.get(k)!=v for k,v in FIXED.items() if k not in ('judge_mode','need_approval','pay_mode','max_minutes_per_week','max_minutes_per_month')):
        raise ValueError('计时须选指定人员和按开始日归属。仅打卡须关闭审批；按审批、取较短或取交集须开启审批。其他设置组合请先保持仅核对。')
    for key in ('max_minutes_per_week', 'max_minutes_per_month'):
        limit = value.get(key)
        if type(limit) is not int or not 0 <= limit <= 10000:
            raise ValueError('每周和每月上限须填 0 到 10000 之间的整数分钟。')
        if limit and not value['need_approval']:
            raise ValueError('要检查加班申请上限，请选择需要审批的加班规则。')
    if Decimal(str(value.get('min_apply_hours',0)))!=0 or value.get('rest_fixed_segments') not in (None,'[]',[]):
        raise ValueError('申请限制或额外休息设置尚未接入，不能启用此版本')
    from app.services.overtime_engine import validate_pay_mode
    validate_pay_mode(value.get('pay_mode'))
    try:
        ratio = Decimal(str(value.get('ratio')))
        conversion = Decimal(str(value.get('compensatory_ratio')))
    except (InvalidOperation, ValueError):
        raise ValueError('请核对加班费倍率和调休换算比例。') from None
    if value['pay_mode'] == 'ot_pay':
        if not ratio.is_finite() or not OVERTIME_MULTIPLIERS[value['rule_type']] <= ratio <= 10:
            raise ValueError('请核对加班费倍率。标准工时工作日、休息日和法定节假日分别至少为1.5、2和3倍。')
    elif value['rule_type'] != 'restday' or type(value.get('comp_leave_type_id')) is not int:
        raise ValueError('标准工时仅休息日加班可选择调休，请先核对场景和调休假别。')
    if not conversion.is_finite() or not Decimal('.1') <= conversion <= 10:
        raise ValueError('请核对调休换算比例。')
    for key,lo,hi in [('min_minutes',0,480),('step_minutes',1,480),('max_minutes_per_day',0,1440)]:
        if type(value.get(key)) is not int or not lo<=value[key]<=hi:
            raise ValueError('起算、步长或单日上限无法确认，请先核对规则')
    if value.get('round_minutes')!=value['step_minutes']:
        raise ValueError('两处取整步长不一致，请先核对原规则')


def compensation_fields(value):
    fields = {key: value[key] for key in ('pay_mode', 'compensatory_ratio')}
    if value['pay_mode'] == 'compensatory':
        fields['comp_leave_type_id'] = value['comp_leave_type_id']
    return fields


def effective_minutes(raw, value):
    limited=min(raw,value['max_minutes_per_day']) if value['max_minutes_per_day'] else raw
    return 0 if limited<value['min_minutes'] else limited//value['step_minutes']*value['step_minutes']


async def states(db):
    rows=(await db.execute(select(AttendanceRuleVersion).execution_options(populate_existing=True))).scalars().all()
    events=(await db.execute(select(OvertimeExecutionEvent).order_by(OvertimeExecutionEvent.id))).scalars().all()
    latest={e.version_id:e for e in events}
    result=[]
    for row in rows:
        event=latest.get(row.id)
        if event:
            supported(row)
            await validate_references(db,row.snapshot)
            if event.action not in ('enabled','stopped'):raise ValueError('加班启用记录无法确认，请联系管理员')
            result.append((row,event))
    if set(latest)-{r.id for r in rows}:raise ValueError('加班版本引用缺失，请联系管理员')
    return result


def matches(row,eid,day):
    return row.effective_from<=day<=row.effective_to and eid in scope(row.snapshot)[1]


def approved_source(approved_inputs, ownership, employee_id, day):
    return ((ownership or {}).get((employee_id, day)) or (approved_inputs or {}).get((employee_id, day))
            or {'records': [], 'errors': []})


async def blockers(db,ids,start,end):
    result={}
    for model in (LeaveRecord,AttendanceSpecial):
        rows=(await db.execute(select(model).where(model.employee_id.in_(ids),model.status=='approved',model.start_date<=end,model.end_date>=start))).scalars().all()
        ignored=set()
        if model is AttendanceSpecial:
            from app.services.public_outing_completion import timing_ignored_ids
            ignored=await timing_ignored_ids(db,rows)
        for row in rows:
            if row.id in ignored:continue
            day=max(start,row.start_date)
            while day<=min(end,row.end_date):
                result.setdefault((row.employee_id,day),[]).append([model.__tablename__,row.id,row.status,str(row.start_date),str(row.end_date)])
                day+=timedelta(days=1)
    return result


async def tokens(db,ids,start,end):
    # 读取过期状态时，坏规则也必须得到“需更新”，不能变成500或默认有效。
    try: current=await states(db);bad=None
    except (ValueError,TypeError,KeyError):current=[];bad='规则资料无法核对'
    blocked=await blockers(db,ids,start,end) if current else {}
    from app.services.overtime_approved_inputs import load
    approval=await load(db,ids,start,end) if any(uses_approval(r.snapshot['judge_mode']) for r,e in current) else {}
    from app.services.day_policy_context import load as ownership_load
    try: ownership=await ownership_load(db,ids,start,end,current) if current else {};ownership_bad=False
    except (ValueError,TypeError,KeyError):ownership={};ownership_bad=True
    out={};day=start
    while day<=end:
        for eid in ids:
            chosen=[(r,e) for r,e in current if matches(r,eid,day)]
            if chosen:
                out[(eid,day)]=[POLICY,[[r.id,r.version,r.digest,str(r.effective_from),str(r.effective_to),e.id,e.action] for r,e in chosen],sorted(blocked.get((eid,day),[]))]
            if any(uses_approval(r.snapshot['judge_mode']) for r,e in chosen):out[(eid,day)].append(['approved-interval-v1',approval.get((eid,day))])
            elif bad:out[(eid,day)]=[POLICY,bad]
            if any(uses_approval(r.snapshot['judge_mode']) for r,e in chosen):
                if (eid,day) in ownership:out[(eid,day)].append(['day-ownership-v1',ownership[(eid,day)]['token']])
                elif ownership_bad:out[(eid,day)].append(['day-ownership-v1','归属方案无法核对'])
        day+=timedelta(days=1)
    return out


def apply(result,rows,shift,current,blocked,eid,day,approved_inputs=None,ownership=None, *, time_context=None):
    scene={'work':'workday','rest':'restday','holiday':'holiday'}.get(result.day_type)
    chosen=[(r,e) for r,e in current if matches(r,eid,day) and r.snapshot['rule_type']==scene]
    if not chosen:return None
    if len(chosen)!=1:raise ValueError('命中多个已启用加班版本，不能自动选择')
    row,event=chosen[0]
    if event.action=='stopped':raise ValueError('该日加班版本已暂停，请先核对处理；不能自动改用旧规则')
    mode = row.snapshot['judge_mode']
    if time_context is not None:
        from app.services.overtime_timezone import approved_overtime, punch_only
        settings = row.snapshot
        if mode == 'punch_only':
            if blocked.get((eid, day)):
                raise ValueError('当天有已批准请假或专项记录，时区加班请先由考勤管理员核对。')
            timed = punch_only(day, rows, shift, scene, time_context)
        else:
            if settings['max_minutes_per_week'] or settings['max_minutes_per_month']:
                raise ValueError('此审批加班已有周或月上限，须先核对时区统计依据，本次保留原日报。')
            source = approved_source(approved_inputs, ownership, eid, day)
            trusted = {record['record_id'] for record in source['records'] if record['status'] == 'approved'}
            if any(item[0] != 'attendance_special' or item[1] not in trusted for item in blocked.get((eid, day), [])):
                raise ValueError('当天另有已批准请假或专项记录，时区加班请先由考勤管理员核对。')
            timed = approved_overtime(mode, day, rows, shift, scene, time_context, source,
                                      (ownership or {}).get((eid, day)))
        final = effective_minutes(timed['raw_minutes'], settings)
        setattr(result, scene + '_ot_minutes', final)
        return dict(timed, version_id=row.id, version=row.version, name=settings['name'], digest=row.digest,
                    event_id=event.id, scene=scene, effective_minutes=final, min_minutes=settings['min_minutes'],
                    step_minutes=settings['step_minutes'], max_minutes_per_day=settings['max_minutes_per_day'],
                    ratio=settings['ratio'], **compensation_fields(settings))
    context = (ownership or {}).get((eid, day)) if uses_approval(mode) else None
    if mode in overtime_duration.POLICIES:
        source = context or (approved_inputs or {}).get((eid, day), {'records': [], 'errors': []})
        if source['errors']:
            raise ValueError(source['errors'][0])
        trusted = {record['record_id'] for record in source['records'] if record['status'] == 'approved'}
        if any(item[0] != 'attendance_special' or item[1] not in trusted for item in blocked.get((eid, day), [])):
            raise ValueError('当天有已批准请假或其他专项，当前加班规则暂不能合并处理，请先核对')
        basis = overtime_duration.calculate(mode, day, rows, shift, source, context)
        final = effective_minutes(basis['raw_minutes'], row.snapshot)
        field = {'workday': 'workday_ot_minutes', 'restday': 'restday_ot_minutes', 'holiday': 'holiday_ot_minutes'}[scene]
        setattr(result, field, final)
        return dict(basis, version_id=row.id, version=row.version, name=row.snapshot['name'], digest=row.digest,
                    event_id=event.id, scene=scene, effective_minutes=final, min_minutes=row.snapshot['min_minutes'],
                    step_minutes=row.snapshot['step_minutes'], max_minutes_per_day=row.snapshot['max_minutes_per_day'],
                    ratio=row.snapshot['ratio'], **compensation_fields(row.snapshot))
    selection = []
    if context:
        from app.services.day_policy_context import calculate
        raw,intervals,explanation=calculate(context,day,result.day_type,selection)
        field={'workday':'workday_ot_minutes','restday':'restday_ot_minutes','holiday':'holiday_ot_minutes'}[scene]
        final=effective_minutes(raw,row.snapshot);setattr(result,field,final)
        if any(b[0]!='attendance_special' or b[1] not in {r['record_id'] for r in context['records']} for b in blocked.get((eid,day),[])):
            raise ValueError('当天有已批准请假或其他专项，当前归属方案尚不能合并处理')
        return {'policy':'approved-crossday-v1','version_id':row.id,'version':row.version,'name':row.snapshot['name'],'digest':row.digest,'event_id':event.id,'scene':scene,'raw_minutes':raw,'effective_minutes':final,'min_minutes':row.snapshot['min_minutes'],'step_minutes':row.snapshot['step_minutes'],'max_minutes_per_day':row.snapshot['max_minutes_per_day'],'ratio':row.snapshot['ratio'],**compensation_fields(row.snapshot),'ownership':context['token'],'accepted_intervals':intervals,**({'punch_selection': selection} if selection else {}),'source_records':context['records'],'basis':explanation+'；归属方案：'+context['name']+'，版本'+str(context['token']['version'])+'；审批编号：'+(', '.join(str(r['instance_id']) for r in context['records'] if r['status']=='approved' and not r.get('tail')) or '无有效审批')}
    from app.services.attendance_calc import pair_punches
    a,b=pair_punches(rows)
    if shift.is_cross_day or any(not 0<=p.punch_minute<1440 for p in rows) or (a is not None and b is not None and b<a):
        raise ValueError('首批加班规则只支持当天班次和当天打卡，跨夜请先保持仅核对')
    approval_mode=row.snapshot['judge_mode']=='approval_n_punch_intersection'
    source=(approved_inputs or {}).get((eid,day),{'records':[],'errors':[]})
    if approval_mode and source['errors']:raise ValueError(source['errors'][0])
    trusted={r['record_id'] for r in source['records'] if r['status']=='approved'}
    if any(not approval_mode or b[0]!='attendance_special' or b[1] not in trusted for b in blocked.get((eid,day),[])):
        raise ValueError('当天有已批准请假或专项记录，首批加班规则暂不能合并处理，请先核对')
    field={'workday':'workday_ot_minutes','restday':'restday_ot_minutes','holiday':'holiday_ot_minutes'}[scene]
    raw=getattr(result,field)
    if not approval_mode and (shift.irregular or not shift.punch_required):
        from app.services.irregular_attendance import pairs, net_intervals
        from app.services.punch_selection import select_cards
        from app.services.leave_work_minutes import work_intervals
        planned = work_intervals(shift)
        selected, selection = select_cards(rows, (planned[0][0],planned[-1][1]), irregular=shift.irregular)
        spans, _ = pairs(((r.punch_minute,r.punch_type) for r in selected))
        actual = sum(end-start for start,end in net_intervals(shift,spans))
        raw = max(0,actual - shift.work_minutes) if scene == 'workday' else actual
    intervals=None; explanation=None
    if approval_mode:
        from app.services.overtime_intervals import calculate
        raw,intervals,explanation=calculate([(r['start_minute'],r['end_minute']) for r in source['records'] if r['status']=='approved'],rows,shift,result.day_type,selection)
    final=effective_minutes(raw,row.snapshot)
    setattr(result,field,final)
    return {'policy':'approved-interval-v1' if approval_mode else POLICY,'version_id':row.id,'version':row.version,'name':row.snapshot['name'],
        'digest':row.digest,'event_id':event.id,'scene':scene,'raw_minutes':raw,'effective_minutes':final,
        'min_minutes':row.snapshot['min_minutes'],'step_minutes':row.snapshot['step_minutes'],
        'max_minutes_per_day':row.snapshot['max_minutes_per_day'],'ratio':row.snapshot['ratio'],**compensation_fields(row.snapshot),
        'source_records':source['records'] if approval_mode else [],'accepted_intervals':intervals,**({'punch_selection': selection} if selection else {}),
        'basis':(explanation+'；审批编号：'+(', '.join(str(r['instance_id']) for r in source['records'] if r['status']=='approved') or '无有效审批')) if approval_mode else '沿用现有出勤扣休后的候选加班时长，再按本版本起算、取整和限制单日上限，按当天生效的规则办理加班补偿'}


def reference(basis):
    if not basis:return None
    if basis.get('ownership'):
        return 'otx:'+digest([basis['version_id'],basis['event_id'],basis['ownership']['version_id'],basis['ownership']['event_id']])[:24]
    return f"ot{basis['version_id']}.e{basis['event_id']}"
