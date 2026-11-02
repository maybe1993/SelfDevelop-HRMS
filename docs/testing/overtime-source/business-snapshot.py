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
        for table,key in [('attendance_rule', 'id'), ('overtime_rule', 'id'), ('work_calendar', 'id'), ('attendance_group', 'id'), ('punch_method', 'id'), ('makeup_rule', 'id'), ('attendance_period', 'id'), ('exception_alert_rule', 'id'), ('schedule_compliance', 'id'), ('attendance_exempt', 'id'), ('comprehensive_hours_rule', 'id'), ('outing_rule', 'id'), ('leave_type', 'id'),('attendance_month_summary','id'),('attendance_change','id'),('attendance_shift','id'),('holiday_calendar','id'),('punch_record','id'),('attendance_import_batch','id'),('daily_attendance','id'),('payroll_detail','id'),('leave_quota','id'),('leave_record','id'),('shift_schedule','id'),('flow_instance','id'),('flow_node_instance','id'),('flow_action_log','id'),('approval_business_effect','instance_id'),('payroll_task','id'),('payroll_detail_item','id'),('tax_ledger','id'),('leave_usage','id'),('leave_quota_review','id')]:
            rows=(await db.execute(text('SELECT row_to_json(t)::text FROM '+table+' t ORDER BY '+key))).scalars().all()
            normalized=[]
            for r in rows:
                obj=json.loads(r,parse_float=Decimal)
                if table=='daily_attendance':obj.setdefault('overtime_basis',None)
                if table=='attendance_change':obj.setdefault('special_record_id',None)
                normalized.append(canonical(obj))
            out[table]={'count':len(rows),'digest':hashlib.sha256(json.dumps(normalized,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
        print(json.dumps(out))
asyncio.run(main())
