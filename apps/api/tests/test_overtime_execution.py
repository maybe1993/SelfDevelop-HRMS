"""显式启用的首批分钟规则；服务器隔离库验证。"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
import json,secrets
import pytest
from sqlalchemy import select,func,update
from app.models.attendance import OvertimeRule,DailyAttendance,AttendanceShift,PunchRecord,LeaveRecord,AttendanceSpecial
from app.models.rule_version import OvertimeExecutionEvent
from app.models.payroll import PayrollDetail, SalaryItem
from app.services.rule_versions import snapshot,digest
from app.services.overtime_execution import supported,effective_minutes,FIXED
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from tests.test_attendance_freshness import basis,complete_month_punches


def values(**kw):
    v=dict(FIXED,rule_type='workday',scope_values='[1]',min_apply_hours='0',compensatory_ratio='1',rest_fixed_segments=None,ratio='1.5',min_minutes=30,step_minutes=30,round_minutes=30,max_minutes_per_day=0)
    v.update(kw);return v


def version(**kw):
    v=values(**kw);v['name']='合成分钟规则';return SimpleNamespace(snapshot=v,digest=digest(v),effective_from=date(2026,10,1),effective_to=date(2026,10,31))


@pytest.mark.parametrize('change',[{'scope_type':'department'},{'judge_mode':'approval_only'},{'need_approval':True},{'pay_mode':'both'},{'belong_mode':'natural_split'},{'type_judge':'self'},{'ratio':'1.4'},{'max_minutes_per_month':2160},{'step_minutes':0},{'round_minutes':60},{'rest_deduct_mode':'direct'},{'punch_window_start_min':60},{'min_apply_hours':'1'}])
def test_unsupported_combinations_refused(change):
    with pytest.raises(ValueError):supported(version(**change))


@pytest.mark.parametrize('raw,expected',[(0,0),(29,0),(30,30),(59,30),(60,60),(119,90),(180,90)])
def test_cap_threshold_then_round(raw,expected):
    v=values(max_minutes_per_day=100)
    supported(version(max_minutes_per_day=100));assert effective_minutes(raw,v)==expected


async def setup(s):
    s.set_scope('company',permissions=frozenset({'attendance:overtime_rule_manage','attendance:write','attendance:read','attendance:calculate','payroll:calculate','payroll:read','payroll:lock'}))
    await s.db.execute(update(AttendanceSpecial).where(AttendanceSpecial.employee_id==s.eid).values(status='cancelled'))
    v=values(scope_values=json.dumps([s.eid]))
    # ORM全部默认值刷新后再取摘要，模拟正常保存的核对版本。
    row=OvertimeRule(code='ot_'+secrets.token_hex(5),name='首批分钟演示',**{k:v for k,v in v.items() if k not in ('ratio','compensatory_ratio','min_apply_hours')},ratio=Decimal('1.5'),compensatory_ratio=Decimal(1),min_apply_hours=Decimal(0))
    s.db.add(row);await s.db.commit();await s.db.refresh(row)
    r=await s.client.post('/api/v1/attendance/rule-versions',json={'source_id':row.id,'expected_digest':digest(snapshot(row)),'effective_from':'2026-10-20','effective_to':'2026-10-20'})
    assert r.status_code==201,r.text
    return r.json()


async def action(s,v,kind):
    r=await s.client.post(f"/api/v1/attendance/rule-versions/{v['id']}/execution/{kind}",json={'expected_digest':v['digest'],'expected_event_id':v.get('execution_event_id',0)})
    return r


async def day(s):
    return (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid,DailyAttendance.work_date==date(2026,10,20)).execution_options(populate_existing=True))).scalar_one()


@pytest.mark.asyncio
async def test_activation_recalc_idempotent_stale_salary_month_and_stop(basis):
    s=basis
    item=(await s.db.execute(select(SalaryItem).where(SalaryItem.scheme_id==s.sid))).scalar_one()
    item.formula='1000 + workday_ot_minutes'  # 隔离示例用每分钟1元显出引用变化，不是正式薪酬规则
    # 原演示日9-18，改为19:17下班，候选77分钟。
    rows=(await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==date(2026,10,20)))).scalars().all()
    for p in rows:
        if p.punch_type=='punch_out':p.punch_minute=1157
    if not any(p.punch_type=='punch_out' for p in rows):
        s.db.add(PunchRecord(employee_id=s.eid,work_date=date(2026,10,20),punch_type='punch_out',punch_minute=1157,source_system='isolated',external_id='ot-out-'+secrets.token_hex(5),content_hash='b'*64))
    await s.db.commit()
    assert (await s.recalc()).status_code==200
    assert (await day(s)).workday_ot_minutes==77
    salary=await s.calc();assert salary.status_code==200,salary.text
    pay=(await s.db.execute(select(PayrollDetail).where(PayrollDetail.task_id==salary.json()['task_id']).execution_options(populate_existing=True))).scalar_one();assert pay.net_pay==1077
    from app.services.attendance_inputs import month_snapshot,month_status
    month=SimpleNamespace(employee_id=s.eid,input_snapshot=await month_snapshot(s.db,s.eid,date(2026,10,1),date(2026,10,31)))
    v=await setup(s)
    assert await month_status(s.db,month,date(2026,10,1),date(2026,10,31)) is None
    # 仅保存快照不影响摘要、原结果或工资引用。
    assert (await s.calc()).status_code==200
    r=await action(s,v,'enabled');assert r.status_code==200,r.text;v=r.json()
    assert await month_status(s.db,month,date(2026,10,1),date(2026,10,31)) is not None
    assert (await s.calc()).status_code==409
    r=await s.recalc('2026-10-20','2026-10-20');assert r.status_code==200,r.text
    d=await day(s);assert d.workday_ot_minutes==60 and d.overtime_basis['raw_minutes']==77
    assert d.rule_version and d.overtime_basis['version_id']==v['id']
    view=await s.client.get(f'/api/v1/attendance/records/{d.id}/detail');assert view.status_code==200 and view.json()['record']['overtime_basis']['effective_minutes']==60,view.text
    assert await month_status(s.db,month,date(2026,10,1),date(2026,10,31)) is not None
    month.input_snapshot=await month_snapshot(s.db,s.eid,date(2026,10,1),date(2026,10,31))
    assert await month_status(s.db,month,date(2026,10,1),date(2026,10,31)) is None
    old_signature=d.input_signature
    assert (await s.recalc('2026-10-20','2026-10-20')).status_code==200
    assert (await day(s)).input_signature==old_signature
    r=await action(s,v,'enabled');assert r.status_code==200 and r.json()['idempotent']
    trial=await s.calc();assert trial.status_code==200,trial.text
    pay=(await s.db.execute(select(PayrollDetail).where(PayrollDetail.task_id==trial.json()['task_id']).execution_options(populate_existing=True))).scalar_one();assert pay.net_pay==1060
    r=await action(s,v,'stopped');assert r.status_code==200,r.text;v=r.json()
    assert (await s.calc()).status_code==409
    d=await day(s)  # 409回滚后必须显式回读，不能访问已过期的ORM对象
    before=(d.workday_ot_minutes,d.input_signature,d.calculated_at)
    r=await s.recalc();assert r.status_code==404 and '暂停' in r.text,r.text
    d=await day(s);assert (d.workday_ot_minutes,d.input_signature,d.calculated_at)==before
    r=await action(s,v,'enabled');assert r.status_code==200,r.text
    assert (await s.recalc()).status_code==200
    assert (await s.calc()).status_code==200
    count=(await s.db.execute(select(func.count(OvertimeExecutionEvent.id)).where(OvertimeExecutionEvent.version_id==v['id']))).scalar_one()
    assert count==3


@pytest.mark.asyncio
async def test_night_or_approved_leave_blocks_entire_batch_without_writes(basis):
    s=basis;v=await setup(s);assert (await s.recalc()).status_code==200
    r=await action(s,v,'enabled');assert r.status_code==200,r.text
    shift=await s.db.get(AttendanceShift,s.shiftid);shift.start_minute=1320;shift.end_minute=1800;shift.break_start_minute=None;shift.break_end_minute=None
    await s.db.commit()
    before=[(x.id,x.input_signature,x.calculated_at) for x in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
    r=await s.recalc();assert r.status_code==404 and '跨夜' in r.text,r.text
    after=[(x.id,x.input_signature,x.calculated_at) for x in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
    assert before==after
    shift.start_minute=540;shift.end_minute=1080;shift.break_start_minute=720;shift.break_end_minute=780
    s.db.add(LeaveRecord(employee_id=s.eid,leave_type='personal',start_date=date(2026,10,20),end_date=date(2026,10,20),start_minute=540,end_minute=600,leave_days=Decimal('0.125'),status='approved'))
    await s.db.commit();r=await s.recalc();assert r.status_code==404 and '请假或专项' in r.text,r.text
    after=[(x.id,x.input_signature,x.calculated_at) for x in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
    assert before==after


@pytest.mark.asyncio
async def test_execution_permissions_expected_state_and_snapshot_unchanged(basis):
    s=basis;v=await setup(s)
    s.set_scope('self',permissions=frozenset({'attendance:overtime_rule_manage','attendance:write','attendance:calculate'}));assert (await action(s,v,'enabled')).status_code==404
    s.set_scope('company',permissions=frozenset({'attendance:overtime_rule_manage','attendance:write'}));assert (await action(s,v,'enabled')).status_code==403
    s.set_scope('company',permissions=frozenset({'attendance:overtime_rule_manage','attendance:write','attendance:calculate'}))
    bad=dict(v,execution_event_id=999);assert (await action(s,bad,'enabled')).status_code==404
    r=await action(s,v,'enabled');assert r.status_code==200,r.text
    # 非幂等的旧状态不能覆盖新的启用记录。
    assert (await action(s,v,'stopped')).status_code==404

@pytest.mark.parametrize('day_type,scene,ratio,field',[('work','workday','1.5','workday_ot_minutes'),('rest','restday','2','restday_ot_minutes'),('holiday','holiday','3','holiday_ot_minutes')])
def test_three_scenes_remain_separate(day_type,scene,ratio,field):
    from app.services.overtime_execution import apply
    from app.services.attendance_rules import AttendanceResult, Shift, ShiftSegment
    row=version(rule_type=scene,ratio=ratio);row.id=1;row.version=1
    result=AttendanceResult(date(2026,10,20),'UNIT',day_type)
    setattr(result,field,119)
    segments = (ShiftSegment(540, 720), ShiftSegment(780, 1080)) if day_type == 'work' else ()
    shift = Shift('UNIT', '演示当天班次', segments, day_type=day_type)
    basis=apply(result,[],shift,[(row,SimpleNamespace(id=1,action='enabled'))],{},1,date(2026,10,20))
    assert getattr(result,field)==90 and result.total_ot_minutes==90 and basis['scene']==scene


@pytest.mark.asyncio
async def test_locked_salary_retained_when_version_is_enabled(basis):
    s=basis;await complete_month_punches(s);v=await setup(s);assert (await s.recalc()).status_code==200
    r=await s.calc();assert r.status_code==200,r.text;tid=r.json()['task_id']
    locked=await s.client.post(f'/api/v1/payroll/tasks/{tid}/lock',json={});assert locked.status_code==200,locked.text
    d=(await s.db.execute(select(PayrollDetail).where(PayrollDetail.task_id==tid))).scalar_one()
    amount=str(d.net_pay)
    r=await action(s,v,'enabled');assert r.status_code==200,r.text
    assert (await s.recalc()).status_code==200
    assert (await s.calc()).status_code==404
    d=(await s.db.execute(select(PayrollDetail).where(PayrollDetail.task_id==tid).execution_options(populate_existing=True))).scalar_one()
    assert str(d.net_pay)==amount and d.status=='locked'
