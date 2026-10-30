"""仅服务器隔离演示：按阶段核对预占、已用与释放。"""
import asyncio,json,os
from decimal import Decimal
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.attendance import LeaveQuota,LeaveUsage,LeaveRecord,DailyAttendance
from app.models.approval import FlowInstance,ApprovalBusinessEffect
from app.models.payroll import PayrollDetail
async def main():
    assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
    stage=os.environ['CHECK_STAGE']
    async with get_sessionmaker()() as db:
        q=(await db.execute(select(LeaveQuota))).scalar_one()
        flows=(await db.execute(select(FlowInstance).order_by(FlowInstance.id))).scalars().all()
        usages=(await db.execute(select(LeaveUsage).order_by(LeaveUsage.id))).scalars().all()
        records=(await db.execute(select(LeaveRecord))).scalars().all()
        effects=(await db.execute(select(ApprovalBusinessEffect))).scalars().all()
        assert q.granted_days==2
        if stage=='reserved':
            assert len(flows)==len(usages)==1 and flows[0].status=='pending' and usages[0].state=='reserved'
            assert q.reserved_days==1 and q.used_days==0 and not records and not effects
        else:
            assert len(records)==len(effects)==1 and q.used_days==1 and q.reserved_days==0
            first=flows[0];assert first.status=='approved'
            assert first.form_snapshot['days']=='1' and records[0].leave_days==1
            assert records[0].employee_id==first.form_snapshot['applicant_employee_id'] and records[0].approval_instance_id==first.id
            assert records[0].start_date.isoformat()==records[0].end_date.isoformat()=='2026-11-02'
            assert effects[0].source_id==first.form_snapshot['_request']['source_id']
            assert usages[0].state=='used' and usages[0].leave_record_id==records[0].id
            if stage=='released':
                assert len(flows)==len(usages)==2 and flows[1].status=='withdrawn' and usages[1].state=='released'
        counts={m.__tablename__:(await db.execute(select(func.count()).select_from(m))).scalar_one() for m in (DailyAttendance,PayrollDetail)}
        assert not any(counts.values())
        print(json.dumps({'status':'PASS','stage':stage,'granted':str(q.granted_days),'reserved':str(q.reserved_days),'used':str(q.used_days),'available':str(q.granted_days-q.used_days-q.reserved_days),'instances':len(flows),'usage_states':[u.state for u in usages],'leave_records':len(records),'effect_receipts':len(effects),'automatic_refresh_rows':counts},ensure_ascii=False,indent=2))
asyncio.run(main())
