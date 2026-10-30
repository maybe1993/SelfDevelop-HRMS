import asyncio, os, json
from decimal import Decimal
from sqlalchemy import select
from app.core.db import get_sessionmaker
from app.models.attendance import LeaveQuota, LeaveQuotaReview, LeaveUsage, LeaveRecord
async def main():
 async with get_sessionmaker()() as db:
  q=(await db.execute(select(LeaveQuota))).scalar_one()
  audits=(await db.execute(select(LeaveQuotaReview))).scalars().all()
  usage=(await db.execute(select(LeaveUsage))).scalars().all()
  leaves=(await db.execute(select(LeaveRecord).order_by(LeaveRecord.id))).scalars().all()
  stage=os.environ['CHECK_STAGE']
  assert q.granted_days==3
  assert leaves[0].reason=='合成旧账核对' and leaves[0].leave_days==1 and leaves[0].status=='approved'
  expected={'blocked':(0,0,0,0,1),'reviewed':(1,0,1,0,1),'reserved':(1,1,1,1,1),'used':(2,0,1,1,2)}[stage]
  actual=(q.used_days,q.reserved_days,len(audits),len(usage),len(leaves))
  assert actual==expected,(actual,expected)
  if audits:
   a=audits[0];assert a.historical_days==1 and a.evidence['before_used_days']=='0.000000' and Decimal(a.evidence['after_used_days'])==1
   assert len(a.evidence['records'])==1 and a.evidence['records'][0]['id']==leaves[0].id
   assert a.reason=='核对演示旧账，确认本年度历史已用1天'
  print(json.dumps({'status':'PASS','stage':stage,'granted':str(q.granted_days),'used':str(q.used_days),'reserved':str(q.reserved_days),'review_count':len(audits),'usage_count':len(usage),'leave_count':len(leaves),'old_record_unchanged':True},ensure_ascii=False))
asyncio.run(main())
