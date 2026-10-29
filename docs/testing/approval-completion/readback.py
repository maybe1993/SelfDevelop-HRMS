"""仅隔离演示的最终只读核对。"""
import asyncio,json
from decimal import Decimal
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.approval import FlowInstance,FlowNodeInstance,FlowActionLog,ApprovalBusinessEffect
from app.models.attendance import LeaveRecord,LeaveQuota,DailyAttendance,PunchRecord
from app.models.payroll import PayrollDetail
async def main():
    assert get_settings().DATABASE_URL.endswith('/request_contract_demo')
    async with get_sessionmaker()() as db:
        instances=(await db.execute(select(FlowInstance).order_by(FlowInstance.id))).scalars().all()
        assert len(instances)==2
        passed=next(i for i in instances if i.form_snapshot.get('title')=='审批生效验证')
        blocked=next(i for i in instances if i.form_snapshot.get('title')=='额度核对拦截验证')
        assert passed.status=='approved' and blocked.status=='pending' and blocked.action_count==1
        row=(await db.execute(select(LeaveRecord))).scalar_one()
        effect=(await db.execute(select(ApprovalBusinessEffect))).scalar_one()
        assert row.status=='approved' and row.approval_instance_id==passed.id and row.employee_id==passed.form_snapshot['applicant_employee_id']
        assert row.start_date.isoformat()==row.end_date.isoformat()=='2026-11-04' and row.start_minute==0 and row.end_minute==1440 and row.leave_days==Decimal('1')
        assert effect.instance_id==passed.id and effect.leave_record_id==row.id and effect.source_id==passed.form_snapshot['_request']['source_id'] and effect.payload_hash==passed.form_snapshot['_request']['payload_hash']
        nodes=(await db.execute(select(FlowNodeInstance).where(FlowNodeInstance.instance_id==blocked.id,FlowNodeInstance.status=='pending'))).scalars().all()
        assert len(nodes)==1 and nodes[0].node_key=='admin'
        logs=(await db.execute(select(FlowActionLog).where(FlowActionLog.instance_id==blocked.id,FlowActionLog.action=='approve'))).scalars().all();assert len(logs)==1
        quota=(await db.execute(select(LeaveQuota))).scalar_one();assert quota.used_days==0
        counts={model.__tablename__:(await db.execute(select(func.count()).select_from(model))).scalar_one() for model in (DailyAttendance,PunchRecord,PayrollDetail)}
        assert not any(counts.values())
        print(json.dumps({'status':'PASS','approved_instances':1,'leave_records':1,'effect_receipts':1,'source_owner_and_content_match':True,'blocked_instance_pending':True,'blocked_admin_todo_preserved':True,'blocked_approval_log_not_saved':True,'quota_used_unchanged':True,'automatic_business_refresh_rows':counts},ensure_ascii=False,indent=2))
asyncio.run(main())
