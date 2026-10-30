import asyncio,json,hashlib
from decimal import Decimal
from sqlalchemy import text
from app.core.db import get_sessionmaker
def canonical(v):
    if isinstance(v,Decimal):return format(v.normalize(),'f')
    if isinstance(v,list):return [canonical(x) for x in v]
    if isinstance(v,dict):return {k:canonical(x) for k,x in v.items()}
    return v
async def main():
    async with get_sessionmaker()() as db:
        out={}
        for table,key in [('daily_attendance','id'),('payroll_detail','id'),('leave_quota','id'),('leave_record','id'),('shift_schedule','id'),('flow_instance','id'),('flow_node_instance','id'),('flow_action_log','id'),('approval_business_effect','instance_id'),('payroll_task','id'),('payroll_detail_item','id'),('tax_ledger','id'),('leave_usage','id'),('leave_quota_review','id')]:
            rows=(await db.execute(text('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY '+key))).scalars().all()
            normalized=[]
            for r in rows:
                obj=json.loads(r,parse_float=Decimal)
                if table=='daily_attendance':obj.pop('basis_event_id',None)
                if table=='payroll_detail':obj.pop('attendance_snapshot',None)
                normalized.append(canonical(obj))
            out[table]={'count':len(rows),'digest':hashlib.sha256(json.dumps(normalized,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
        print(json.dumps(out))
asyncio.run(main())
