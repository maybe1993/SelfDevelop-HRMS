"""班次调整即时预警，仅运行于独立PostgreSQL合成资料。"""
from datetime import date,timedelta
import pytest,pytest_asyncio
from app.services.shift_schedule_warnings import pack
from tests.test_schedule_period import period_case,sample,expanded

@pytest_asyncio.fixture
async def checked_shift(period_case):
 o=period_case
 r,_=await o.save();assert r.status_code==201,r.text;assert (await o.act(r.json())).status_code==200
 assert (await o.assign()).status_code==200
 path='/api/v1/attendance/settings/weekly-warning-versions'
 r=await o.s.client.post('/api/v1/attendance/settings/compliances',json=dict(name='隔离班次周预警',weekly_warn_hours=56));assert r.status_code==201
 src=r.json()['id'];d=(await o.s.client.get(f'{path}/sources/{src}')).json()['digest']
 r=await o.s.client.post(path,json=dict(source_id=src,expected_digest=d,start_date='2026-11-30',end_date='2026-12-06',employee_ids=[o.eid]));assert r.status_code==201,r.text
 v=r.json();r=await o.s.client.post(f"{path}/{v['id']}/action",json=dict(action='enabled',expected_event_id=0,reason='隔离启用周预警'));assert r.status_code==200
 o.week_source=src;o.week_path=path
 yield o

async def update(o,**patch):
 rows=(await o.s.client.get('/api/v1/attendance/shifts')).json();body=next(r for r in rows if r['id']==o.sid)
 return await o.s.client.put(f'/api/v1/attendance/shifts/{o.sid}',json=body|patch)

@pytest.mark.asyncio
async def test_no_enabled_rules_does_not_claim_compliance(period_case):
 o=period_case;await o.assign()
 r=await update(o,name='只改名称');assert r.status_code==200,r.text
 assert r.json()['schedule_warning_check']==pack([])
 rows=(await o.s.client.get('/api/v1/attendance/shifts')).json()
 assert all(r['schedule_warning_check'] is None for r in rows)

@pytest.mark.asyncio
async def test_save_reports_new_shift_hours_for_full_week_and_period(checked_shift):
 o=checked_shift;r=await update(o,end_minute=1140);assert r.status_code==200,r.text
 check=r.json()['schedule_warning_check'];assert check['total']==2 and check['exceeded']==2
 rows={r['kind']:r for r in check['items']}
 assert rows['weekly']['known_minutes']==3780 and rows['period']['known_minutes']==16200
 assert rows['period']['start_date']=='2026-11-26' and rows['period']['end_date']=='2026-12-25'
 r=await update(o,end_minute=1080);assert r.status_code==200
 check=r.json()['schedule_warning_check'];assert check['exceeded']==0 and check['needs_review']==0
 assert all(x['status']=='ok' for x in check['items'])

@pytest.mark.asyncio
async def test_disable_enable_and_idempotent_enable_return_current_checks(checked_shift):
 o=checked_shift;path=f'/api/v1/attendance/shifts/{o.sid}'
 r=await o.s.client.delete(path);assert r.status_code==200,r.text
 check=r.json()['schedule_warning_check'];assert check['needs_review']==2 and check['exceeded']==0
 assert all(x['status']=='needs_review' for x in check['items'])
 for expected in (False,True):
  r=await o.s.client.post(path+'/enable',json={});assert r.status_code==200,r.text
  assert r.json()['idempotent'] is expected
  check=r.json()['schedule_warning_check'];assert check['total']==2 and check['needs_review']==0

@pytest.mark.asyncio
async def test_unreliable_period_still_saves_and_uses_plain_message(checked_shift):
 o=checked_shift;o.period.scope_values='{bad';await o.s.db.commit()
 r=await update(o,end_minute=1140);assert r.status_code==200,r.text
 check=r.json()['schedule_warning_check'];assert check['exceeded']==1 and check['needs_review']==1
 assert any('考勤周期的适用名单无法核对' in issue for x in check['items'] for issue in x['issues'])

@pytest.mark.asyncio
async def test_warning_results_filter_staff_before_calculation(checked_shift):
 o=checked_shift;foreign=o.s.people[3].id;path=o.week_path
 d=(await o.s.client.get(f'{path}/sources/{o.week_source}')).json()['digest']
 r=await o.s.client.post(path,json=dict(source_id=o.week_source,expected_digest=d,start_date='2026-12-07',end_date='2026-12-13',employee_ids=[foreign]));assert r.status_code==201
 v=r.json();assert (await o.s.client.post(f"{path}/{v['id']}/action",json=dict(action='enabled',expected_event_id=0,reason='隔离另一部门周预警'))).status_code==200
 r=await o.s.client.post('/api/v1/attendance/schedule/assign',json=dict(items=[dict(employee_id=foreign,work_date=str(date(2026,12,7)+timedelta(days=i)),shift_id=o.sid) for i in range(7)]));assert r.status_code==200
 o.s.set_scope('self')
 r=await update(o,end_minute=1140);assert r.status_code==200,r.text
 check=r.json()['schedule_warning_check'];assert check['total']==2
 assert {x['employee_id'] for x in check['items']}=={o.eid}

@pytest.mark.asyncio
async def test_invalid_shift_preserves_old_hours_and_returns_no_success_check(checked_shift):
 o=checked_shift;r=await update(o,end_minute=540);assert r.status_code==404,r.text
 assert 'schedule_warning_check' not in r.json()
 assert (await o.read())[0]['known_minutes']==14400

@pytest.mark.asyncio
async def test_read_permission_cannot_edit_or_obtain_mutation_result(checked_shift):
 o=checked_shift;o.s.set_scope('self',permissions=frozenset({'attendance:read'}))
 r=await update(o,end_minute=1140);assert r.status_code==403
 assert 'schedule_warning_check' not in r.json()

@pytest.mark.asyncio
async def test_write_only_permission_never_returns_personal_hours(checked_shift):
 o=checked_shift;rows=(await o.s.client.get('/api/v1/attendance/shifts')).json();body=next(r for r in rows if r['id']==o.sid)
 o.s.set_scope('company',permissions=frozenset({'attendance:write'}))
 r=await o.s.client.put(f'/api/v1/attendance/shifts/{o.sid}',json=body|{'end_minute':1140});assert r.status_code==200,r.text
 check=r.json()['schedule_warning_check'];assert check['scope']=='not_checked' and check['items']==[]
 assert check['reason']=='当前账号没有考勤查看权限，工时预警未核对'

def test_large_result_has_explicit_truncation_and_complete_counts():
 rows=[dict(status='ok')]*99+[dict(status='exceeded'),dict(status='needs_review')]
 result=pack(rows)
 assert result['total']==101 and result['exceeded']==1 and result['needs_review']==1
 assert len(result['items'])==100 and result['truncated'] is True
