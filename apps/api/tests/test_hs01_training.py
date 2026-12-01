"""培训及配置关联人员范围；只使用隔离 PostgreSQL 的合成资料。"""
from datetime import date
import json,secrets
import pytest,pytest_asyncio
from sqlalchemy import select,func
from app.models.system import User
from app.models.training import TrainingCourse,TrainingPlan,TrainingEnrollment
from app.models.attendance import AttendanceGroup,AttendancePeriod,MakeupRule,ScheduleCompliance,ComprehensiveHoursRule,OutingRule,AttendanceExempt
from tests.test_hs01_scope import sample,MATRIX,PERMISSIONS
P=PERMISSIONS|frozenset({'training:read','training:write','attendance:read','attendance:write','portal:access'})
MODELS=[('groups',AttendanceGroup),('makeup-rules',MakeupRule),('compliances',ScheduleCompliance),('comprehensive-hours',ComprehensiveHoursRule),('outing-rules',OutingRule)]
@pytest_asyncio.fixture
async def training_sample(sample,monkeypatch):
 # 本夹具覆盖身份依赖，只核对人员范围；真实登录及等待收权由
 # test_training_write_access 的 accounts 夹具检查，不能以本矩阵代替。
 import app.api.training as training_api
 async def trusted_scope_identity(*args,**kwargs):return None
 monkeypatch.setattr(training_api,'current_login',trusted_scope_identity)
 s=sample;old=s.set_scope
 def scope(*a,**kw):kw.setdefault('permissions',P);old(*a,**kw)
 s.set_scope=scope;s.set_scope('dept')
 course=TrainingCourse(code=s.prefix,name='隔离课程',status='published');s.db.add(course);await s.db.flush()
 s.plan=TrainingPlan(course_id=course.id,title='隔离培训',training_date=date(2026,11,1),status='published',capacity=50);s.db.add(s.plan);await s.db.flush()
 s.enrollments=[];s.users=[];s.configs={};s.exempts=[];s.periods=[]
 for i,emp in enumerate(s.people):
  e=TrainingEnrollment(plan_id=s.plan.id,employee_id=emp.id,status='enrolled');s.db.add(e);s.enrollments.append(e)
  u=User(username=s.prefix+str(i),display_name='隔离账号'+str(i),employee_id=emp.id,password_hash=secrets.token_hex(16),status='active');s.db.add(u);s.users.append(u)
  ex=AttendanceExempt(target_type='employee',target_id=emp.id,reason='隔离原因');s.db.add(ex);s.exempts.append(ex)
  p=AttendancePeriod(name=s.prefix+str(i),start_day=1,end_day=31,exclude_employee_ids=json.dumps([emp.id]));s.db.add(p);s.periods.append(p)
  for path,model in MODELS:
   r=model(name=s.prefix+str(i),scope_type='employee',scope_values=json.dumps([emp.id]),**({'kind':'outing'} if model is OutingRule else {}));s.db.add(r);s.configs.setdefault(path,[]).append(r)
 await s.db.flush()
 s.unbound=User(username=s.prefix+'-none',password_hash=secrets.token_hex(16),status='active');s.db.add(s.unbound);await s.db.flush()
 yield s
@pytest.mark.asyncio
@pytest.mark.parametrize('scope,indices',MATRIX)
async def test_training_and_person_config_matrix(training_sample,scope,indices):
 s=training_sample;s.set_scope(scope,[s.departments[1].id] if scope=='dept_custom' else [])
 r=await s.client.get(f'/api/v1/training/plans/{s.plan.id}/enrollments');assert r.status_code==200
 assert {v['employee_id'] for v in r.json()}=={s.people[i].id for i in indices}
 for path,rows in list(s.configs.items())+[('periods',s.periods),('exempts',s.exempts)]:
  r=await s.client.get('/api/v1/attendance/settings/'+path);assert r.status_code==200
  # 这些周期是全公司范围，“排除某员工”不能将其变成仅此员工的周期。
  expected=set() if path=='periods' and scope!='company' else {rows[i].id for i in indices}
  assert {v['id'] for v in r.json()}==expected,path
 r=await s.client.get('/api/v1/attendance/settings/specialist-candidates');assert r.status_code==200
 expected={s.users[i].id for i in indices}
 if scope=='company':expected.add(s.unbound.id)
 assert {v['user_id'] for v in r.json()}==expected
@pytest.mark.asyncio
async def test_training_foreign_writes_and_unknown_equal(training_sample):
 s=training_sample
 await s.db.delete(s.enrollments[3]);await s.db.flush()
 for eid in [s.people[3].id,99999999]:
  r=await s.client.post(f'/api/v1/training/plans/{s.plan.id}/enroll',params={'employee_id':eid},json={});assert r.status_code==404
  assert r.json()['message']=='员工不存在或无权访问'
 for eid in [s.enrollments[4].id,99999999]:
  r=await s.client.post(f'/api/v1/training/enrollments/{eid}/record',params={'status':'completed','score':90},json={});assert r.status_code==404
 await s.db.refresh(s.enrollments[4]);assert s.enrollments[4].score is None
 assert (await s.db.execute(select(func.count(TrainingEnrollment.id)))).scalar_one()==4
@pytest.mark.asyncio
async def test_training_visible_writes_and_portal_self(training_sample):
 s=training_sample
 r=await s.client.post(f'/api/v1/training/enrollments/{s.enrollments[1].id}/record',params={'status':'completed','score':85},json={});assert r.status_code==200
 r=await s.client.post(f'/api/v1/training/plans/{s.plan.id}/enroll',params={'employee_id':s.people[0].id},json={});assert r.status_code==201 and r.json()['idempotent']
 r=await s.client.get('/api/v1/my/training',params={'employee_id':s.people[3].id});assert r.status_code==200
 assert {v['enrollment_id'] for v in r.json()}=={s.enrollments[0].id}
@pytest.mark.asyncio
@pytest.mark.parametrize('path,model',MODELS)
async def test_person_rule_write_scope(training_sample,path,model):
 s=training_sample;base='/api/v1/attendance/settings/'+path
 own={'name':'本部规则','scope_type':'employee','scope_values':[s.people[0].id]}
 if model is OutingRule:own['kind']='outing'
 foreign=dict(own,scope_values=[s.people[0].id,s.people[3].id])
 for method,url,body in [('POST',base,foreign),('PUT',base+'/'+str(s.configs[path][3].id),own),('PUT',base+'/'+str(s.configs[path][0].id),foreign)]:
  r=await s.client.request(method,url,json=body);assert r.status_code==404,(path,r.text)
 await s.db.refresh(s.configs[path][0]);assert json.loads(s.configs[path][0].scope_values)==[s.people[0].id]
 r=await s.client.post(base,json=own);assert r.status_code==201,(path,r.text)
@pytest.mark.asyncio
@pytest.mark.parametrize('action',['create','update','lock','unlock'])
async def test_period_foreign_refs_protected(training_sample,action):
 s=training_sample;base='/api/v1/attendance/settings/periods';payload={'name':'周期','start_day':1,'end_day':31,
  'scope_type':'department','scope_values':[s.departments[0].id],'exclude_employee_ids':[s.people[3].id]}
 row=s.periods[3];original_excluded=[s.people[3].id]
 method='POST';url=base
 if action=='update':
  original_excluded=[s.people[0].id]
  row=AttendancePeriod(name=s.prefix+'-owned',start_day=1,end_day=31,scope_type='department',
    scope_values=json.dumps([s.departments[0].id]),exclude_employee_ids=json.dumps(original_excluded));s.db.add(row);await s.db.flush()
  method='PUT';url+='/'+str(row.id)
 if action in ['lock','unlock']:url+='/'+str(row.id)+'/'+action;payload={}
 r=await s.client.request(method,url,json=payload);assert r.status_code==404
 await s.db.refresh(row);assert not row.locked and json.loads(row.exclude_employee_ids)==original_excluded
@pytest.mark.asyncio
async def test_exempt_scope_before_duplicates_or_delete(training_sample):
 s=training_sample;base='/api/v1/attendance/settings/exempts'
 for t,i in [('employee',s.people[3].id),('department',s.departments[1].id),('employee',99999999)]:
  r=await s.client.post(base,json={'target_type':t,'target_id':i});assert r.status_code==404
 r=await s.client.delete(base+'/'+str(s.exempts[3].id));assert r.status_code==404
 assert await s.db.get(AttendanceExempt,s.exempts[3].id) is not None
@pytest.mark.asyncio
async def test_specialist_binding_cannot_leak_or_replace_hidden_group(training_sample):
 s=training_sample;g=s.configs['groups'][0];g.specialist_user_id=s.users[3].id;await s.db.flush()
 r=await s.client.get('/api/v1/attendance/settings/groups');assert g.id not in {v['id'] for v in r.json()}
 body={'name':'本部组','scope_type':'employee','scope_values':[s.people[0].id]}
 r=await s.client.put('/api/v1/attendance/settings/groups/'+str(g.id),json=body);assert r.status_code==404
 for uid in [s.users[3].id,s.unbound.id,99999999]:
  r=await s.client.post('/api/v1/attendance/settings/groups',json=dict(body,specialist_user_id=uid));assert r.status_code==404
 r=await s.client.post('/api/v1/attendance/settings/groups',json=dict(body,specialist_user_id=s.users[0].id));assert r.status_code==201
@pytest.mark.asyncio
async def test_mixed_and_corrupt_refs_not_trimmed(training_sample):
 s=training_sample
 for path in s.configs:
  s.configs[path][0].scope_values=json.dumps([s.people[0].id,s.people[3].id]);s.configs[path][1].scope_values='{"unexpected":1}'
 s.periods[0].exclude_employee_ids='[true]';await s.db.flush()
 for path in s.configs:
  r=await s.client.get('/api/v1/attendance/settings/'+path);assert r.status_code==200
  assert not {s.configs[path][i].id for i in [0,1]}&{v['id'] for v in r.json()}
 r=await s.client.get('/api/v1/attendance/settings/periods');assert r.status_code==200 and s.periods[0].id not in {v['id'] for v in r.json()}
@pytest.mark.asyncio
async def test_without_employee_or_permission_cannot_gain_people(training_sample):
 s=training_sample;s.set_scope('dept',own=False)
 for path in ['specialist-candidates','exempts','groups','periods']:
  r=await s.client.get('/api/v1/attendance/settings/'+path);assert r.status_code==200 and r.json()==[]
 s.set_scope('company',permissions=frozenset())
 for url in [f'/api/v1/training/plans/{s.plan.id}/enrollments','/api/v1/attendance/settings/specialist-candidates']:
  r=await s.client.get(url);assert r.status_code==403
@pytest.mark.asyncio
async def test_visible_period_and_department_exempt_writes(training_sample):
 s=training_sample;base='/api/v1/attendance/settings'
 for action in ['lock','unlock']:
  r=await s.client.post(base+'/periods/'+str(s.periods[0].id)+'/'+action,json={});assert r.status_code==404
 await s.db.refresh(s.periods[0]);assert not s.periods[0].locked
 # 合法用例明确限定本部门；范围外和全公司旧周期继续拒绝。
 r=await s.client.post(base+'/periods',json={'name':'本部周期','start_day':1,'end_day':31,
   'scope_type':'department','scope_values':[s.departments[0].id],'exclude_employee_ids':[s.people[1].id]});assert r.status_code==201
 own_id=r.json()['id']
 for action in ['lock','unlock']:
  r=await s.client.post(base+'/periods/'+str(own_id)+'/'+action,json={});assert r.status_code==200
 r=await s.client.post(base+'/exempts',json={'target_type':'department','target_id':s.departments[0].id});assert r.status_code==201
 r=await s.client.get(base+'/exempts');assert any(v['target_type']=='department' and v['target_id']==s.departments[0].id for v in r.json())
 s.set_scope('self');r=await s.client.get(base+'/exempts');assert not any(v['target_type']=='department' for v in r.json())
@pytest.mark.asyncio
async def test_hidden_enable_and_unknown_share_response(training_sample):
 s=training_sample;base='/api/v1/attendance/settings/comprehensive-hours/'
 responses=[]
 for rid in [s.configs['comprehensive-hours'][3].id,99999999]:
  r=await s.client.post(base+str(rid)+'/enable',json={});assert r.status_code==404;responses.append(r.json()['message'])
 assert responses[0]==responses[1]
 r=await s.client.post(base+str(s.configs['comprehensive-hours'][0].id)+'/enable',json={});assert r.status_code==200
@pytest.mark.asyncio
async def test_new_visible_enrollment_and_full_scope_foreign_result(training_sample):
 s=training_sample;await s.db.delete(s.enrollments[1]);await s.db.flush()
 r=await s.client.post(f'/api/v1/training/plans/{s.plan.id}/enroll',params={'employee_id':s.people[1].id},json={});assert r.status_code==201 and not r.json().get('idempotent',False)
 s.set_scope('self',superuser=True)
 r=await s.client.post(f'/api/v1/training/enrollments/{s.enrollments[3].id}/record',params={'status':'completed','score':92},json={});assert r.status_code==200
 r=await s.client.get('/api/v1/attendance/settings/specialist-candidates');assert s.unbound.id in {v['user_id'] for v in r.json()}
@pytest.mark.asyncio
async def test_inactive_user_not_candidate_and_company_invalid_person_rejected(training_sample):
 s=training_sample;s.users[0].status='disabled';await s.db.flush()
 r=await s.client.get('/api/v1/attendance/settings/specialist-candidates');assert s.users[0].id not in {v['user_id'] for v in r.json()}
 s.set_scope('company')
 r=await s.client.post('/api/v1/attendance/settings/groups',json={'name':'未知员工','scope_type':'employee','scope_values':[99999999]});assert r.status_code==404
@pytest.mark.asyncio
async def test_exam_read_and_submit_cannot_choose_another_employee(training_sample):
 from datetime import datetime,timezone
 from app.models.training import ExamQuestion,ExamPaper,PlanExamPaper,TrainingExamAttempt
 s=training_sample
 q=ExamQuestion(course_id=s.plan.course_id,question_type='true_false',stem='隔离题',answer='true');s.db.add(q);await s.db.flush()
 paper=ExamPaper(course_id=s.plan.course_id,title='隔离试卷',question_ids=json.dumps([q.id]),seed=1);s.db.add(paper);await s.db.flush()
 s.db.add(PlanExamPaper(plan_id=s.plan.id,paper_id=paper.id))
 foreign=TrainingExamAttempt(plan_id=s.plan.id,paper_id=paper.id,employee_id=s.people[3].id,answers='{}',score=13,submitted_at=datetime.now(timezone.utc));s.db.add(foreign);await s.db.flush()
 base=f'/api/v1/my/training/catalog/{s.plan.id}/exam'
 # 只更正本项的固定模拟账号1，实际员工、权限和原业务断言不变。
 from dataclasses import replace
 from app.api.deps import get_current_principal
 from app.main import app
 from tests.portal_cookie_fixtures import login_existing_portal_user
 actor=s.users[0]
 principal=replace(app.dependency_overrides[get_current_principal](),user_id=actor.id)
 def assigned_exam_actor():return principal
 app.dependency_overrides[get_current_principal]=assigned_exam_actor
 await login_existing_portal_user(s,actor,actor_id=actor.id,employee_id=s.people[0].id)
 r=await s.client.get(base,params={'employee_id':s.people[3].id});assert r.status_code==200 and r.json()['last_attempt'] is None
 assert all('answer' not in v for v in r.json()['questions'])
 r=await s.client.post(base+'/submit',params={'employee_id':s.people[3].id},json={'answers':{str(q.id):'true'},'employee_id':s.people[3].id});assert r.status_code==200 and r.json()['score']==100
 a=await s.db.get(TrainingExamAttempt,r.json()['attempt_id']);assert a.employee_id==s.people[0].id
 await s.db.refresh(foreign);await s.db.refresh(s.enrollments[3]);assert foreign.score==13 and s.enrollments[3].score is None
@pytest.mark.asyncio
async def test_read_permission_does_not_grant_grade_or_settings_write(training_sample):
 s=training_sample;s.set_scope('company',permissions=frozenset({'training:read','attendance:read'}))
 r=await s.client.post(f'/api/v1/training/enrollments/{s.enrollments[0].id}/record',params={'status':'completed','score':90},json={});assert r.status_code==403
 r=await s.client.post('/api/v1/attendance/settings/groups',json={'name':'权限测试'});assert r.status_code==403
