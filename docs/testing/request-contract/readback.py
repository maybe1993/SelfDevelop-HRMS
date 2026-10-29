import asyncio,json,pathlib
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.approval import FlowInstance,FlowNodeInstance,FlowActionLog
from app.models.attendance import LeaveRecord,LeaveQuota,PunchRecord
from app.models.system import User
async def main():
 assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
 baseline=json.loads(pathlib.Path('/tmp/baseline.json').read_text())
 async with get_sessionmaker()() as db:
  rows=(await db.execute(select(FlowInstance).order_by(FlowInstance.id))).scalars().all();assert len(rows)==2
  for r,b in zip(rows,baseline):
   assert r.business_id==b['business_id'] and r.form_snapshot['applicant_employee_id']==b['form']['applicant_employee_id']
   assert r.form_snapshot['_request']['source_id']==b['form']['_request']['source_id']
   assert r.form_snapshot['_request']['payload_hash']==b['form']['_request']['payload_hash']
  assert all(r.form_snapshot['title']=='同名请假验证' for r in rows)
  assert {r.form_snapshot['start_date'] for r in rows}=={'2026-11-02','2026-11-03'}
  assert [r.action_count for r in rows].count(1)==1 and all(r.status=='pending' for r in rows)
  pending=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.status=='pending'))).scalars().all();assert len(pending)==2
  actors={u.id:u.username for u in (await db.execute(select(User))).scalars()}
  assert {actors[n.assignee_id] for n in pending}=={'admin','emp01'}
  counts=[(await db.execute(select(func.count(m.id)))).scalar_one() for m in [LeaveRecord,LeaveQuota,PunchRecord]];assert counts==[0,0,0]
  actions=(await db.execute(select(func.count(FlowActionLog.id)).where(FlowActionLog.action=='resubmit'))).scalar_one();assert actions==1
  print(json.dumps({'status':'PASS','instances':2,'same_title_retained':all(r.form_snapshot['title']=='同名请假验证' for r in rows),'distinct_dates':[r.form_snapshot['start_date'] for r in rows],'source_and_owner_unchanged':True,'resubmit_actions':actions,'action_counts':[r.action_count for r in rows],'pending_assignees':sorted(actors[n.assignee_id] for n in pending),'business_row_counts':{'leaves':counts[0],'quotas':counts[1],'punches':counts[2]},'final_approval_not_executed':True},ensure_ascii=False,indent=2))
asyncio.run(main())
