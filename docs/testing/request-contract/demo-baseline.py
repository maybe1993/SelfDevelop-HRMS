"""保存隔离申请的初始来源，供重提后回读；不连接正式库。"""
import asyncio,json,pathlib
from sqlalchemy import select
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.approval import FlowInstance
async def main():
 assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
 async with get_sessionmaker()() as db:
  rows=(await db.execute(select(FlowInstance).order_by(FlowInstance.id))).scalars().all();assert len(rows)==2
  data=[{'id':r.id,'business_id':r.business_id,'form':r.form_snapshot,'status':r.status} for r in rows]
  assert len({r['business_id'] for r in data})==2 and {r['status'] for r in data}=={'pending','rejected'}
  print(json.dumps(data,ensure_ascii=False))
asyncio.run(main())
