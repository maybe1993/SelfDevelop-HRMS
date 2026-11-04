import asyncio,json,os
from datetime import date
from sqlalchemy import select,func
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models.attendance import DailyAttendance,PunchRecord
from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent
from app.models.rule_version import AttendanceRuleVersion,OvertimeExecutionEvent
from app.services.attendance_freshness import status
assert get_settings().DATABASE_URL.endswith('/request_contract_demo')


async def main():
    async with get_sessionmaker()() as db:
        stage=os.environ['CHECK_STAGE'];day=date(2026,11,4)
        row=(await db.execute(select(DailyAttendance).where(DailyAttendance.employee_id==1,DailyAttendance.work_date==day))).scalar_one()
        counts={cls.__tablename__:(await db.execute(select(func.count()).select_from(cls))).scalar_one() for cls in (AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent,AttendanceRuleVersion,OvertimeExecutionEvent)}
        cards=(await db.execute(select(PunchRecord).order_by(PunchRecord.id))).scalars().all()
        assert [(p.work_date,p.punch_type,p.punch_minute) for p in cards]==[(day,'punch_in',1320),(day,'punch_out',1800)]
        assert row.standard_minutes==row.actual_minutes==450
        assert row.workday_ot_minutes==row.restday_ot_minutes==row.holiday_ot_minutes==0 and row.overtime_basis is None
        assert counts['attendance_rule_version']==counts['overtime_execution_event']==0
        _,pending=await status(db,[1],day,day)
        if stage=='baseline':
            assert counts['attendance_day_plan']==0 and row.day_ownership_basis is None and not pending
        elif stage in ('saved','enabled'):
            assert counts['attendance_day_plan']==counts['attendance_day_version']==2
            assert counts['attendance_day_event']==(0 if stage=='saved' else 2) and row.day_ownership_basis is None
            assert len(pending)==(0 if stage=='saved' else 1)
        else:
            assert counts['attendance_day_plan']==counts['attendance_day_version']==2
            assert counts['attendance_day_event']==(2 if stage=='calculated' else 3 if stage in ('stopped','blocked') else 4)
            refs=row.day_ownership_basis['versions'];assert len(refs)==2 and {v['scenario'] for v in refs}=={'schedule','punch'}
            assert {v['event_id'] for v in refs}==({1,4} if stage=='refreshed' else {1,2})
            assert len(pending)==(0 if stage in ('calculated','refreshed') else 1)
        print(json.dumps({'status':'PASS','stage':stage,'counts':counts,'actual_minutes':row.actual_minutes,'standard_minutes':row.standard_minutes,'pending_count':len(pending),'input_signature':row.input_signature,'calculated_at':str(row.calculated_at),'day_ownership_basis':row.day_ownership_basis,'cards':[{'id':p.id,'day':str(p.work_date),'kind':p.punch_type,'minute':p.punch_minute,'source':p.source_system,'external_id':p.external_id} for p in cards]},ensure_ascii=False))
asyncio.run(main())
