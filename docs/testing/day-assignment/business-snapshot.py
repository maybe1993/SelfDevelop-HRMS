import asyncio,json,hashlib,os
from decimal import Decimal
from sqlalchemy import text
from app.core.db import get_sessionmaker
TABLES=['attendance_rule','overtime_rule','work_calendar','attendance_group','punch_method','makeup_rule','attendance_period','exception_alert_rule','schedule_compliance','attendance_exempt','comprehensive_hours_rule','outing_rule','leave_type','attendance_month_summary','attendance_change','attendance_shift','holiday_calendar','punch_record','attendance_import_batch','daily_attendance','payroll_detail','leave_quota','leave_record','shift_schedule','flow_instance','flow_node_instance','flow_action_log','approval_business_effect','payroll_task','payroll_detail_item','tax_ledger','leave_usage','leave_quota_review','attendance_rule_version','overtime_execution_event','overtime_approval_effect','attendance_day_plan','attendance_day_version','attendance_day_event']
def canonical(v):
    if isinstance(v,Decimal):return format(v.normalize(),'f')
    if isinstance(v,list):return [canonical(x) for x in v]
    if isinstance(v,dict):return {k:canonical(x) for k,x in v.items()}
    return v
async def main():
    expected=json.loads(os.environ.get('BASELINE_FIELDS','{}'))
    async with get_sessionmaker()() as db:
        await db.execute(text('SET TRANSACTION READ ONLY'))
        out={}
        for table in TABLES:
            actual=(await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=:name ORDER BY column_name"),{'name':table})).scalars().all()
            fields=expected.get(table,actual)
            assert fields and set(fields)<=set(actual)
            raw=(await db.execute(text('SELECT row_to_json(t)::text FROM '+table+' t'))).scalars().all()
            rows=[canonical({k:v for k,v in json.loads(r,parse_float=Decimal).items() if k in fields}) for r in raw]
            serialized=sorted(json.dumps(r,sort_keys=True,separators=(',',':')) for r in rows)
            out[table]={'fields':fields,'count':len(rows),'digest':hashlib.sha256(json.dumps(serialized,separators=(',',':')).encode()).hexdigest()}
        print(json.dumps(out))
asyncio.run(main())
