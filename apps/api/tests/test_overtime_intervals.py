"""用户确认的当天审批交集：区间计算、可信来源、重算和工资引用。"""
from datetime import date,datetime,time,timedelta
from types import SimpleNamespace as N
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo
import json,pytest,pytest_asyncio
from sqlalchemy import select
from app.services.overtime_intervals import calculate
from app.services.attendance_rules import Shift,ShiftSegment
from app.services.attendance_calc import PunchRow
from app.services.overtime_execution import supported
from tests.test_overtime_execution import values,version,action,day
from tests.test_attendance_freshness import basis
from tests.test_hs01_scope import sample
from tests.test_hs01_extension import expanded
from app.models.attendance import AttendanceGroup,OvertimeRule,PunchRecord,AttendanceSpecial,DailyAttendance,ShiftSchedule
from app.models.approval import FlowTemplate,FlowTemplateVersion,FlowNodeInstance,FlowInstance,OvertimeApprovalEffect
from app.models.system import User
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_source_time import PunchSourceTimeVersion
from tests.portal_cookie_fixtures import login_existing_portal_user
from app.services.rule_versions import snapshot,digest

SHIFT=Shift('DAY','日班',(ShiftSegment(540,720),ShiftSegment(720,780,'rest'),ShiftSegment(780,1080)))
def cards(a=540,b=1157):return [PunchRow(date(2026,10,20),kind,m) for kind,m in [('punch_in',a),('punch_out',b)]] if a is not None and b is not None else [PunchRow(date(2026,10,20),'punch_in',540)]

@pytest.mark.parametrize('spans,kind,expected',[
 ([(1080,1200)],'work',77), ([(1080,1200),(1110,1230)],'work',77),
 ([(540,720),(720,780),(780,1080)],'work',0),
 ([(480,540),(1080,1200)],'work',77), ([(540,1200)],'rest',617),
 ([(540,1200)],'holiday',617),([], 'work',0),
 ([(1080,1110),(1140,1200)],'work',47),
])
def test_union_punch_intersection_and_workday_exclusion(spans,kind,expected):
 raw,accepted,note=calculate(spans,cards(),SHIFT,kind);assert raw==expected and raw==sum(b-a for a,b in accepted)

def test_missing_side_zero_and_night_refused():
 assert calculate([(1080,1200)],cards(None,1157),SHIFT,'work')[0]==0
 with pytest.raises(ValueError):calculate([(1080,1500)],cards(),SHIFT,'work')
 with pytest.raises(ValueError):calculate([(1080,1200)],cards(540,1500),SHIFT,'work')
 with pytest.raises(ValueError):calculate([],cards(),Shift('N','夜班',(ShiftSegment(1380,1800),)),'work')

def test_approval_methods_require_approval_and_punch_only_does_not():
 for mode in ('approval_n_punch_intersection','approval_only','approval_n_punch_min'):
  supported(version(judge_mode=mode,need_approval=True))
  with pytest.raises(ValueError):supported(version(judge_mode=mode))
 for patch in ({'need_approval':True},):
  with pytest.raises(ValueError):supported(version(**patch))

@pytest_asyncio.fixture
async def approved(basis,request):
 s=basis
 anchor=getattr(request,'param',date(2026,10,20))
 mode='approval_n_punch_intersection'
 if isinstance(anchor, tuple):
  anchor,mode=anchor
 for offset in (-1,0,1,2):
  target=anchor+timedelta(days=offset)
  exists=(await s.db.execute(select(ShiftSchedule).where(ShiftSchedule.employee_id==s.eid,ShiftSchedule.work_date==target))).scalar_one_or_none()
  if not exists:
   s.db.add(ShiftSchedule(employee_id=s.eid,work_date=target,shift_id=s.shiftid))
 # 真实申请仍由接口和完成服务生成来源；仅测试登录主体由隔离fixture提供。
 from app.main import app
 from app.api.deps import get_current_principal
 from app.services.permissions import Principal
 user=User(username='interval-'+str(uuid4()),employee_id=s.eid,password_hash='unused',status='active');s.db.add(user);await s.db.flush();uid=user.id
 override=lambda:Principal(uid,'isolated',s.eid,frozenset({'portal:access'}),is_super=True,scopes=(('company',frozenset()),))
 app.dependency_overrides[get_current_principal]=override
 from tests.trusted_attendance_client import register_trusted_override
 register_trusted_override(s.client,override)
 t=FlowTemplate(business_type='overtime',name='审批交集隔离',status='published');s.db.add(t);await s.db.flush()
 v=FlowTemplateVersion(template_id=t.id,version=1,definition={'nodes':[{'id':'review','type':'approval','approver_rule':{'type':'specified_user','user_ids':[uid]}},{'id':'end','type':'end'}],'config':{'auto_pass_same_person':False}},variables=[]);s.db.add(v);await s.db.flush();t.current_version_id=v.id
 for r in (await s.db.execute(select(AttendanceSpecial).where(AttendanceSpecial.employee_id==s.eid))).scalars():r.status='cancelled'
 punches=(await s.db.execute(select(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==anchor))).scalars().all()
 for r in punches:
  if r.punch_type=='punch_out':r.punch_minute=1157
 if not any(r.punch_type=='punch_in' for r in punches):s.db.add(PunchRecord(employee_id=s.eid,work_date=anchor,punch_type='punch_in',punch_minute=540,source_system='isolated',external_id=uuid4().hex,content_hash='a'*64))
 if not any(r.punch_type=='punch_out' for r in punches):s.db.add(PunchRecord(employee_id=s.eid,work_date=anchor,punch_type='punch_out',punch_minute=1157,source_system='isolated',external_id=uuid4().hex,content_hash='b'*64))
 val=values(scope_values=json.dumps([s.eid]),judge_mode=mode,need_approval=True)
 row=OvertimeRule(code='interval-'+uuid4().hex[:16],name='审批交集规则',**{k:x for k,x in val.items() if k not in ('ratio','compensatory_ratio','min_apply_hours')},ratio=Decimal('1.5'),compensatory_ratio=Decimal(1),min_apply_hours=Decimal(0));s.db.add(row);await s.db.commit();await s.db.refresh(row)
 r=await s.client.post('/api/v1/attendance/rule-versions',json={'source_id':row.id,'expected_digest':digest(snapshot(row)),'effective_from':str(anchor),'effective_to':str(anchor+timedelta(days=1))});assert r.status_code==201,r.text
 s.version=r.json();r=await action(s,s.version,'enabled');assert r.status_code==200,r.text;s.version=r.json()
 async def create(start='18:00',end='20:00',hours='2',approve=True):
  r=await s.client.post('/api/v1/my/requests',json={'request_type':'overtime','title':'隔离审批交集','request_id':str(uuid4()),'detail':{'ot_date':str(anchor),'start_time':start,'end_time':end,'hours':hours,'ot_kind':'workday'}});assert r.status_code==201,r.text;iid=r.json()['instance_id']
  if approve:
   n=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid,FlowNodeInstance.status=='pending'))).scalar_one()
   r=await s.client.post(f'/api/v1/my/todo/{n.id}/act',json={'action':'approve'});assert r.status_code==200,r.text
  return iid
 s.create=create
 await login_existing_portal_user(s,user,actor_id=uid,employee_id=s.eid)
 yield s

@pytest.mark.asyncio
async def test_approval_overlap_cancel_and_stale_salary(approved):
 s=approved
 assert (await s.recalc()).status_code==200 and (await day(s)).workday_ot_minutes==0
 iid=await s.create(approve=False)
 assert (await s.recalc()).status_code==200 and (await day(s)).workday_ot_minutes==0
 n=(await s.db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==iid,FlowNodeInstance.status=='pending'))).scalar_one()
 assert (await s.client.post(f'/api/v1/my/todo/{n.id}/act',json={'action':'approve'})).status_code==200
 assert (await s.recalc()).status_code==200
 d=await day(s);assert d.workday_ot_minutes==60 and d.overtime_basis['raw_minutes']==77 and d.overtime_basis['source_records'][0]['instance_id']==iid
 before=d.input_signature
 await s.create('18:30','20:30')
 assert (await s.calc()).status_code==409
 assert (await s.recalc()).status_code==200
 d=await day(s);assert d.workday_ot_minutes==60 and len(d.overtime_basis['source_records'])==2 and d.input_signature!=before
 for r in (await s.db.execute(select(AttendanceSpecial).where(AttendanceSpecial.employee_id==s.eid,AttendanceSpecial.status=='approved'))).scalars().all():
  res=await s.client.post(f'/api/v1/attendance/overtime-records/{r.id}/cancel',json={'reason':'隔离核对取消'});assert res.status_code==200,res.text
 assert (await s.calc()).status_code==409
 assert (await s.recalc()).status_code==200 and (await day(s)).workday_ot_minutes==0
 assert (await s.calc()).status_code==200

@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['legacy','hours','receipt','cross_day','business_id','form','business_type','applicant','metadata'])
async def test_untrusted_or_crossday_keeps_whole_batch(approved,damage):
 s=approved;assert (await s.recalc()).status_code==200
 iid=await s.create('22:00','02:00','4') if damage=='cross_day' else await s.create()
 if damage!='cross_day':
  row=(await s.db.execute(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))).scalar_one()
  if damage=='hours':row.hours=Decimal('3')
  elif damage=='legacy':
   effect=await s.db.get(OvertimeApprovalEffect,iid);await s.db.delete(effect)
  elif damage=='receipt':
   effect=await s.db.get(OvertimeApprovalEffect,iid);effect.payload_hash='0'*64
  else:
   inst=await s.db.get(FlowInstance,iid)
   if damage=='form':inst.form_snapshot=['broken']
   elif damage=='business_type':inst.business_type='leave'
   elif damage in ('applicant','metadata'):
    from copy import deepcopy
    form=deepcopy(inst.form_snapshot)
    if damage=='applicant':form['applicant_employee_id']=s.other
    else:form['_request']['last_payload_hash']='0'*64
    inst.form_snapshot=form
   else:inst.business_id='legacy-other'
  await s.db.commit()
 before=[(r.id,r.workday_ot_minutes,r.input_signature,str(r.calculated_at)) for r in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
 res=await s.recalc();assert res.status_code==404,res.text
 if damage=='form':assert '审批来源无法核对' in res.text and 'AttributeError' not in res.text
 after=[(r.id,r.workday_ot_minutes,r.input_signature,str(r.calculated_at)) for r in (await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.eid).order_by(DailyAttendance.id).execution_options(populate_existing=True))).scalars()]
 assert before==after


def test_round_once_after_daily_union():
 from app.services.overtime_execution import apply
 from app.services.attendance_rules import AttendanceResult
 row=version(judge_mode='approval_n_punch_intersection',need_approval=True);row.id=8;row.version=1
 day=date(2026,10,20);result=AttendanceResult(day,'DAY','work')
 records=[{'record_id':1,'instance_id':1,'status':'approved','start_minute':1080,'end_minute':1100},{'record_id':2,'instance_id':2,'status':'approved','start_minute':1140,'end_minute':1160}]
 data={(1,day):{'records':records,'errors':[]}}
 proof=apply(result,cards(),SHIFT,[(row,N(id=1,action='enabled'))],{},1,day,data)
 assert proof['raw_minutes']==37 and result.workday_ot_minutes==30


@pytest.mark.asyncio
async def test_cancel_crossday_then_missing_punch_and_stop(approved):
 s=approved;iid=await s.create('22:00','02:00','4')
 assert (await s.recalc()).status_code==404
 row=(await s.db.execute(select(AttendanceSpecial).where(AttendanceSpecial.approval_instance_id==iid))).scalar_one()
 assert (await s.client.post(f'/api/v1/attendance/overtime-records/{row.id}/cancel',json={'reason':'不再安排跨日加班'})).status_code==200
 assert (await s.recalc()).status_code==200
 await s.create()
 from sqlalchemy import delete
 await s.db.execute(delete(PunchRecord).where(PunchRecord.employee_id==s.eid,PunchRecord.work_date==date(2026,10,20),PunchRecord.punch_type=='punch_out'));await s.db.commit()
 assert (await s.recalc()).status_code==200
 d=await day(s);assert d.workday_ot_minutes==0 and '缺少完整' in d.overtime_basis['basis']
 res=await action(s,s.version,'stopped');assert res.status_code==200,res.text
 before=(d.input_signature,str(d.calculated_at))
 assert (await s.recalc()).status_code==404
 d=await day(s);assert (d.input_signature,str(d.calculated_at))==before


async def add_new_york_time(s, effective_day):
    actor = await s.db.scalar(select(User.id).where(User.employee_id == s.eid, User.username.like('interval-%')))
    group = AttendanceGroup(name='合成纽约排班时区', timezone='America/New_York', scope_type='employee',
                            scope_values=json.dumps([s.eid]))
    policy = PunchSourceTimeVersion(source_system='isolated', time_mode='explicit_offset', created_by_user_id=actor)
    s.db.add_all([group, policy])
    await s.db.flush()
    history = AttendanceGroupTimezoneHistory(employee_id=s.eid, group_id=group.id, group_name=group.name,
        timezone=group.timezone, effective_date=effective_day, scope_snapshot={'scope_values':[s.eid]}, created_by=actor)
    s.db.add(history)
    await s.db.flush()
    from app.services.punch_time import normalize_punch_time
    for card in (await s.db.scalars(select(PunchRecord).where(PunchRecord.employee_id == s.eid,
                                                       PunchRecord.work_date >= effective_day))).all():
        wall = datetime.combine(card.work_date, time()) + timedelta(minutes=card.punch_minute)
        raw = wall.replace(tzinfo=ZoneInfo(group.timezone)).isoformat()
        proof = normalize_punch_time(work_date=card.work_date, source_time=raw, policy=policy, group_timezone=history)
        for key, value in proof.record_fields().items():
            setattr(card, key, value)
    await s.db.commit()
    return history.id


APPROVAL_MODES = ('approval_only', 'approval_n_punch_min', 'approval_n_punch_intersection')
APPROVAL_DAY = date(2026, 10, 20)


@pytest.mark.asyncio
@pytest.mark.parametrize(('approved','raw','effective'), [
    ((APPROVAL_DAY, mode), raw, effective) for mode, raw, effective in zip(APPROVAL_MODES, (120,77,47), (120,60,30))
], indirect=['approved'])
async def test_overseas_approved_overtime_methods_keep_distinct_raw_and_rounded_minutes(approved, raw, effective):
    s = approved
    history_id = await add_new_york_time(s, APPROVAL_DAY)
    pending = await s.create('18:30','20:30','2',approve=False)
    assert (await s.recalc('2026-10-20','2026-10-20')).status_code == 200
    assert (await day(s)).workday_ot_minutes == 0
    node = await s.db.scalar(select(FlowNodeInstance).where(FlowNodeInstance.instance_id == pending,
                                                             FlowNodeInstance.status == 'pending'))
    response = await s.client.post(f'/api/v1/my/todo/{node.id}/act', json={'action':'approve'})
    assert response.status_code == 200, response.text
    response = await s.recalc('2026-10-20','2026-10-20')
    assert response.status_code == 200, response.text
    report = await day(s)
    evidence = report.overtime_basis
    assert report.actual_minutes == 480 and report.workday_ot_minutes == effective
    assert evidence['raw_minutes'] == raw and evidence['group_timezone_history_id'] == history_id
    assert evidence['approval_utc_intervals'] == [['2026-10-20T22:30:00+00:00','2026-10-21T00:30:00+00:00']]
    assert [record['instance_id'] for record in evidence['source_records']] == [pending]
    from app.models.system import Employee
    from app.services.overtime_cap_preview import evaluate

    person = await s.db.get(Employee, s.eid)
    summary = (await evaluate(s.db, {s.eid:person}, APPROVAL_DAY, APPROVAL_DAY, 150))['items'][0]
    expect_actual = {120:0, 77:77, 47:47}[raw]
    expect_overlap = {120:0, 77:47, 47:47}[raw]
    assert (summary['actual_minutes'], summary['application_minutes'], summary['overlap_minutes'], summary['total_minutes']) == (
        expect_actual, 120, expect_overlap, 150 if raw == 77 else 120)


@pytest.mark.asyncio
@pytest.mark.parametrize('approved', [(APPROVAL_DAY, mode) for mode in APPROVAL_MODES], indirect=True)
async def test_overseas_overnight_overtime_uses_start_day_and_rejects_unproven_neighbor_cards(approved):
    from tests.test_day_policies import night_cards, prepare

    s = approved
    assert (await s.recalc('2026-10-20','2026-10-21')).status_code == 200
    before = await day(s)
    before_values = (before.input_signature, before.overtime_basis, before.calculated_at)
    await night_cards(s)
    history_id = await add_new_york_time(s, APPROVAL_DAY - timedelta(days=1))
    await s.create('22:00','02:00','4')
    missing_plan = await s.recalc('2026-10-20','2026-10-21')
    assert missing_plan.status_code == 404, missing_plan.text
    current = await day(s)
    assert (current.input_signature, current.overtime_basis, current.calculated_at) == before_values

    ownership = await prepare(s)
    response = await s.recalc('2026-10-20','2026-10-21')
    assert response.status_code == 200, response.text
    beginning = await day(s)
    following = await s.db.scalar(select(DailyAttendance).where(DailyAttendance.employee_id == s.eid,
                                                                DailyAttendance.work_date == date(2026,10,21)))
    evidence = beginning.overtime_basis
    assert (beginning.workday_ot_minutes, following.workday_ot_minutes) == (240,0)
    assert evidence['ownership']['version_id'] == ownership['id']
    assert evidence['group_timezone_history_id'] == history_id
    assert evidence['approval_utc_intervals'] == [['2026-10-21T02:00:00+00:00','2026-10-21T06:00:00+00:00']]
    from app.models.system import Employee
    from app.services.overtime_cap_preview import evaluate

    person = await s.db.get(Employee, s.eid)
    total = 480 if evidence['judge_mode'] == 'approval_n_punch_min' else 240
    report = (await evaluate(s.db, {s.eid:person}, APPROVAL_DAY, APPROVAL_DAY, total))['items'][0]
    assert report['total_minutes'] == total and report['status'] == 'within_preview'
    before_values = (beginning.input_signature, beginning.overtime_basis, beginning.calculated_at)
    s.db.add(PunchRecord(employee_id=s.eid, work_date=date(2026,10,21), punch_minute=60,
        punch_type='punch_in', source_system='isolated', external_id=uuid4().hex, content_hash='a'*64))
    await s.db.commit()
    blocked = await s.recalc('2026-10-20','2026-10-20')
    assert blocked.status_code == 404 and '时间依据不完整' in blocked.text
    current = await day(s)
    assert (current.input_signature, current.overtime_basis, current.calculated_at) == before_values

@pytest.mark.parametrize(('mode','minutes'), zip(APPROVAL_MODES, (240,60,60)))
def test_overseas_approval_interval_and_actual_punches_across_fall_back(mode, minutes):
    from datetime import timezone
    from app.services.daily_time_intervals import DailyTimeContext
    from app.services.overtime_timezone import approved_overtime

    clock_day = date(2026, 11, 1)
    rest = Shift('rest','休息班',(), 'rest')
    rows = [PunchRow(clock_day,'punch_in',90,record_id=8), PunchRow(clock_day,'punch_out',90,record_id=9)]
    zone = DailyTimeContext(1,'America/New_York',(), {
        8:(datetime(2026,11,1,5,30,tzinfo=timezone.utc),4,-240),
        9:(datetime(2026,11,1,6,30,tzinfo=timezone.utc),4,-300),
    })
    source = {'records':[dict(status='approved',start_minute=30,end_minute=210,record_id=1)], 'errors':[]}
    proof = approved_overtime(mode,clock_day,rows,rest,'restday',zone,source,None)
    assert proof['raw_minutes'] == minutes
    source['records'][0]['start_minute'] = 90
    with pytest.raises(ValueError, match='当地调整时钟时出现了两次'):
        approved_overtime(mode,clock_day,rows,rest,'restday',zone,source,None)
