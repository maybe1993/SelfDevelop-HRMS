"""已批准请假必须按班次净工作段计时，使用隔离 PostgreSQL。"""
from datetime import date
from decimal import Decimal
import pytest,pytest_asyncio
from sqlalchemy import select
from app.models.attendance import AttendanceShift,ShiftSchedule,LeaveRecord,DailyAttendance
from tests.test_hs01_scope import sample,PERMISSIONS
DAY=date(2026,10,20)
@pytest_asyncio.fixture
async def leave_sample(sample):
 s=sample;old=s.set_scope
 def scope(*a,**kw):kw.setdefault('permissions',PERMISSIONS|frozenset({'attendance:read','attendance:calculate'}));old(*a,**kw)
 s.set_scope=scope;s.set_scope('company')
 s.shift=AttendanceShift(code=s.prefix,name='午休标准班',start_minute=540,end_minute=1080,break_start_minute=720,break_end_minute=780,standard_minutes=480)
 s.db.add(s.shift);await s.db.flush();s.db.add(ShiftSchedule(employee_id=s.people[0].id,work_date=DAY,shift_id=s.shift.id,source='manual'));await s.db.flush()
 yield s
@pytest.mark.asyncio
@pytest.mark.parametrize('windows,expected',[
 ([(0,1440,'approved')],480),
 ([(0,720,'approved')],180),
 ([(720,1440,'approved')],300),
 ([(720,780,'approved')],0),
 ([(0,1440,'pending')],0),
 ([(0,1440,'cancelled')],0),
 ([(540,660,'approved'),(600,840,'approved')],240),
 ([(0,1440,'approved'),(0,1440,'approved')],480),
])
async def test_real_recalculation_intersects_work_segments(leave_sample,windows,expected):
 s=leave_sample
 for a,b,status in windows:s.db.add(LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=DAY,end_date=DAY,start_minute=a,end_minute=b,status=status,leave_days=Decimal('1')))
 await s.db.flush()
 payload={'start_date':str(DAY),'end_date':str(DAY),'employee_ids':[s.people[0].id]}
 for _ in range(2):
  r=await s.client.post('/api/v1/attendance/calculate',json=payload);assert r.status_code==200,r.text
  row=(await s.db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==s.people[0].id,DailyAttendance.work_date==DAY).execution_options(populate_existing=True))).scalar_one()
  assert row.standard_minutes==480 and row.leave_minutes==expected
@pytest.mark.asyncio
@pytest.mark.parametrize('case',['no_shift','unique_shift','many_shifts','disabled','bypass','partial','invalid_leave'])
async def test_missing_schedule_preserves_entire_batch(leave_sample,case):
 s=leave_sample;foreign=s.people[1]
 old=DailyAttendance(employee_id=s.people[0].id,work_date=DAY,shift_id=s.shift.id,standard_minutes=480,actual_minutes=321,leave_minutes=37);s.db.add(old);await s.db.flush()
 payload={'start_date':str(DAY),'end_date':str(DAY),'employee_ids':[s.people[0].id,foreign.id]}
 if case=='no_shift':await s.db.execute(__import__('sqlalchemy').delete(ShiftSchedule));s.shift.status='disabled'
 if case=='many_shifts':s.db.add(AttendanceShift(code=s.prefix+'-night',name='夜班',start_minute=1320,end_minute=420,standard_minutes=540))
 if case=='disabled':s.shift.status='disabled';payload['employee_ids']=[s.people[0].id]
 if case=='bypass':payload.update(employee_ids=[s.people[0].id],use_schedule=False)
 if case=='partial':payload['employee_ids']=[s.people[0].id];payload['end_date']='2026-10-21'
 if case=='invalid_leave':
  s.db.add(ShiftSchedule(employee_id=foreign.id,work_date=DAY,shift_id=s.shift.id,source='manual'))
  s.db.add(LeaveRecord(employee_id=foreign.id,leave_type='personal',start_date=DAY,end_date=DAY,start_minute=900,end_minute=500,status='approved',leave_days=Decimal('1')))
 await s.db.flush();r=await s.client.post('/api/v1/attendance/calculate',json=payload);assert r.status_code==404,r.text
 await s.db.refresh(old);assert old.actual_minutes==321 and old.leave_minutes==37
 assert len((await s.db.execute(select(DailyAttendance))).scalars().all())==1

@pytest.mark.asyncio
@pytest.mark.parametrize('night,kind',[(False,'fixed'),(True,'fixed'),(False,'rest')])
async def test_continuous_multiday_and_rest_shift(leave_sample,night,kind):
 from datetime import timedelta
 s=leave_sample;s.shift.shift_kind=kind
 if night:s.shift.start_minute=1320;s.shift.end_minute=420;s.shift.break_start_minute=120;s.shift.break_end_minute=180
 next_day=DAY+timedelta(days=1)
 s.db.add(ShiftSchedule(employee_id=s.people[0].id,work_date=next_day,shift_id=s.shift.id,source='manual'))
 # 连续区间：首日下午2点到次日上午10点；夜班横跨的整段540分钟减60休息=480。
 s.db.add(LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=DAY,end_date=next_day,start_minute=840,end_minute=600,status='approved',leave_days=Decimal('1')))
 await s.db.flush()
 r=await s.client.post('/api/v1/attendance/calculate',json={'start_date':str(DAY),'end_date':str(next_day),'employee_ids':[s.people[0].id]});assert r.status_code==200,r.text
 rows=(await s.db.execute(select(DailyAttendance).order_by(DailyAttendance.work_date))).scalars().all()
 assert [r.leave_minutes for r in rows]==([0,0] if kind=='rest' else [480,0] if night else [240,60])
 if kind=='rest':assert all(r.standard_minutes==0 and not r.is_absent and not r.is_missing_punch for r in rows)

@pytest.mark.asyncio
async def test_night_reads_next_day_leave_and_preserves_daily_scope(leave_sample):
 from datetime import timedelta
 s=leave_sample;s.shift.start_minute=1380;s.shift.end_minute=420;s.shift.break_start_minute=None;s.shift.break_end_minute=None
 next_day=DAY+timedelta(days=1)
 s.db.add(LeaveRecord(employee_id=s.people[0].id,leave_type='personal',start_date=next_day,end_date=next_day,start_minute=0,end_minute=1440,status='approved',leave_days=Decimal('1')))
 await s.db.flush()
 r=await s.client.post('/api/v1/attendance/calculate',json={'start_date':str(DAY),'end_date':str(DAY),'employee_ids':[s.people[0].id]});assert r.status_code==200
 rows=(await s.db.execute(select(DailyAttendance))).scalars().all();assert len(rows)==1 and rows[0].leave_minutes==420

 r=await s.client.get('/api/v1/attendance/records/'+str(rows[0].id)+'/detail');assert r.status_code==200
 assert r.json()['leaves']==[] and r.json()['record']['leave_minutes']==420
 s.set_scope('company',permissions=PERMISSIONS|frozenset({'attendance:read','leave:read'}))
 r=await s.client.get('/api/v1/attendance/records/'+str(rows[0].id)+'/detail');assert r.status_code==200
 assert len(r.json()['leaves'])==1 and r.json()['leaves'][0]['start_date']==str(next_day)


@pytest.mark.asyncio
async def test_continuous_leave_input_and_rest_shift_save(leave_sample):
 s=leave_sample;s.set_scope('company',permissions=PERMISSIONS|frozenset({'attendance:read','attendance:write','leave:write'}))
 body={'employee_id':s.people[0].id,'leave_type':'personal','start_date':str(DAY),'end_date':'2026-10-21','start_minute':840,'end_minute':600,'leave_days':1}
 r=await s.client.post('/api/v1/attendance/leaves',json=body);assert r.status_code==201,r.text
 r=await s.client.post('/api/v1/attendance/leaves',json=dict(body,end_date=str(DAY)));assert r.status_code==404
 r=await s.client.post('/api/v1/attendance/shifts',json={'code':s.prefix+'-rest','name':'休息班','start_minute':540,'end_minute':1080,'shift_kind':'rest'});assert r.status_code==201 and r.json()['standard_minutes']==0
