"""提前天数、每月截止日及旧版本兼容；服务器独立资料。"""
from datetime import date,datetime,timezone
import pytest
from sqlalchemy import select
from app.models.attendance import ScheduleCompliance
from app.models.schedule_edit import ScheduleEditVersion
from app.services import schedule_edit_window as service
from app.services.schedule_edit_window_rules import earliest_date
from app.services.rule_versions import digest
from tests.test_schedule_edit_window import edit_window,sample,expanded,blocked,BASE

@pytest.mark.parametrize('today,mode,n,expected',[
 ('2026-11-10','next_n_days',0,'2026-11-10'),('2026-11-10','next_n_days',3,'2026-11-13'),
 ('2026-11-10','next_n_days',92,'2027-02-10'),('2026-12-31','next_n_days',1,'2027-01-01'),
 ('2024-02-28','next_n_days',1,'2024-02-29'),('2026-11-07','day_of_month',7,'2026-10-01'),
 ('2026-11-08','day_of_month',7,'2026-11-01'),('2026-11-01','day_of_month',1,'2026-10-01'),
 ('2026-11-02','day_of_month',1,'2026-11-01'),('2026-02-28','day_of_month',31,'2026-01-01'),
 ('2024-02-29','day_of_month',31,'2024-01-01'),('2026-04-30','day_of_month',31,'2026-03-01'),
 ('2026-01-07','day_of_month',7,'2025-12-01')])
def test_explicit_date_boundaries(today,mode,n,expected):
 assert str(earliest_date(date.fromisoformat(today),mode,n))==expected

@pytest.mark.parametrize('mode,n',[
 ('next_n_days',None),('next_n_days',True),('next_n_days',1.5),('next_n_days','3'),('next_n_days',-1),('next_n_days',93),
 ('day_of_month',None),('day_of_month',False),('day_of_month',1.5),('day_of_month','7'),('day_of_month',0),('day_of_month',32)])
def test_invalid_parameters_fail_closed(mode,n):
 with pytest.raises(ValueError):earliest_date(date(2026,11,10),mode,n)

async def save(o,mode,n):
 src=await o.source(mode,n);d=(await o.s.client.get(f'{BASE}/sources/{src}')).json()['digest']
 r=await o.s.client.post(BASE,json=dict(source_id=src,expected_digest=d,start_date='2026-09-01',end_date='2027-03-01',employee_ids=[o.eid]))
 assert r.status_code==201,r.text
 assert r.json()['edit_window_days']==n
 return r.json(),src

@pytest.mark.asyncio
async def test_lead_time_inclusive_batch_cycle_clear_and_shift(edit_window):
 o=edit_window
 assert (await o.assign([(o.eid,'2026-11-12',o.sid)])).status_code==200
 v,_=await save(o,'next_n_days',3);assert (await o.act(v)).status_code==200
 # fixture today Nov9: earliest Nov12. A mixed allowed/forbidden batch must preserve all.
 before=await o.current()
 blocked(await o.assign([(o.other,'2026-11-20',o.sid),(o.eid,'2026-11-11',o.sid)]));assert await o.current()==before
 assert (await o.assign([(o.eid,'2026-11-12',o.sid)])).status_code==200
 blocked(await o.s.client.post('/api/v1/attendance/schedule/cycle',json=dict(employee_ids=[o.eid],anchor_date='2026-11-11',end_date='2026-11-12',pattern=[o.sid])))
 before=await o.current()
 blocked(await o.s.client.delete('/api/v1/attendance/schedule',params=dict(employee_id=o.eid,start_date='2026-10-01',end_date='2026-11-30')))
 assert await o.current()==before
 blocked(await o.s.client.put(f'/api/v1/attendance/shifts/{o.sid}',json=dict(code=o.s.prefix,name='保持旧时段',start_minute=480,end_minute=1080)))

@pytest.mark.asyncio
async def test_monthly_deadline_and_shanghai_midnight(edit_window,monkeypatch):
 o=edit_window;v,_=await save(o,'day_of_month',9);assert (await o.act(v)).status_code==200
 monkeypatch.setattr(service,'now_utc',lambda:datetime(2026,11,9,15,59,tzinfo=timezone.utc))
 assert (await o.assign([(o.eid,'2026-10-01',o.sid)])).status_code==200
 blocked(await o.assign([(o.eid,'2026-09-30',o.sid)]))
 monkeypatch.setattr(service,'now_utc',lambda:datetime(2026,11,9,16,0,tzinfo=timezone.utc))
 before=await o.current();blocked(await o.assign([(o.eid,'2026-10-01',o.sid)]));assert await o.current()==before
 assert (await o.assign([(o.eid,'2026-11-01',o.sid)])).status_code==200

@pytest.mark.asyncio
async def test_source_change_cannot_mutate_snapshot_or_bypass_digest(edit_window):
 o=edit_window;v,src=await save(o,'next_n_days',3)
 old_digest=(await o.s.client.get(f'{BASE}/sources/{src}')).json()['digest']
 source=await o.s.db.get(ScheduleCompliance,src);source.edit_window_days=0;await o.s.db.commit()
 r=await o.s.client.post(BASE,json=dict(source_id=src,expected_digest=old_digest,start_date='2026-09-01',end_date='2027-03-01',employee_ids=[o.eid]));assert r.status_code==404
 assert (await o.act(v)).status_code==200
 row=await o.s.db.get(ScheduleEditVersion,v['id']);assert row.snapshot['edit_window_days']==3
 blocked(await o.assign([(o.eid,'2026-11-11',o.sid)]))

@pytest.mark.asyncio
async def test_parameter_validation_at_input_and_corrupt_legacy_version(edit_window):
 o=edit_window
 for mode,n in [('next_n_days',None),('next_n_days',True),('next_n_days',1.5),('day_of_month',0),('day_of_month',32)]:
  r=await o.s.client.post('/api/v1/attendance/settings/compliances',json=dict(name='不合法期限',edit_window=mode,edit_window_days=n));assert r.status_code==422,r.text
 v,src=await save(o,'day_of_month',7);assert (await o.act(v)).status_code==200
 row=await o.s.db.get(ScheduleEditVersion,v['id']);bad=dict(row.snapshot);bad['edit_window_days']=0;row.snapshot=bad;row.digest=digest(bad);await o.s.db.commit()
 blocked(await o.assign([(o.eid,'2026-10-20',o.sid)]))
 assert (await o.s.client.get(BASE)).json()[0]['data_issue']
 assert (await o.assign([(o.eid,'2027-04-01',o.sid)])).status_code==200

@pytest.mark.asyncio
async def test_zero_lead_time_and_legacy_snapshot_remain_valid(edit_window):
 o=edit_window;v,_=await save(o,'next_n_days',0);assert (await o.act(v)).status_code==200
 blocked(await o.assign([(o.eid,'2026-11-08',o.sid)]))
 assert (await o.assign([(o.eid,'2026-11-09',o.sid)])).status_code==200
 stopped=(await o.act((await o.s.client.get(BASE)).json()[0],'stopped')).json()
 assert stopped['state']=='stopped'
 legacy=await o.save('last_month');row=await o.s.db.get(ScheduleEditVersion,legacy['id']);assert 'edit_window_days' not in row.snapshot
 assert (await o.act(legacy)).status_code==200
 assert (await o.assign([(o.eid,'2026-10-01',o.sid)])).status_code==200
