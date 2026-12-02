"""用上海日期查找已报名、即将开课的培训。"""
from datetime import timedelta

from sqlalchemy import String, cast, select, text

from app.models.employee_reminder import EmployeeReminder
from app.models.training import TrainingEnrollment, TrainingPlan
from app.services.employee_reminders import add_employee_reminder
from app.services.employment_cutoffs import shanghai_today


async def check_training_reminders(db, *, today=None) -> int:
    today = today or shanghai_today()
    sent = 0
    for offset in (0, 1):
        starts = today + timedelta(days=offset)
        source_key = cast(TrainingPlan.id, String) + f':{starts.isoformat()}:{offset}'
        delivered = select(EmployeeReminder.id).where(
            EmployeeReminder.employee_id == TrainingEnrollment.employee_id,
            EmployeeReminder.kind == 'training', EmployeeReminder.source_key == source_key,
        ).exists()
        query = (select(TrainingEnrollment.employee_id, TrainingPlan.title, source_key.label('source_key'))
                 .join(TrainingPlan, TrainingPlan.id == TrainingEnrollment.plan_id)
                 .where(TrainingPlan.training_date == starts, TrainingPlan.status == 'published',
                        TrainingEnrollment.status == 'enrolled', ~delivered)
                 .order_by(TrainingPlan.id, TrainingEnrollment.id)
                 .with_for_update(read=True, of=(TrainingPlan, TrainingEnrollment), skip_locked=True))
        # 正在取消的单据留到下一轮，确认有效的报名才投递。
        for employee_id, title, key in await db.execute(query):
            when = '明天' if offset else '今天'
            message = f'你报名的培训《{title}》将于{when}（{starts.isoformat()}）开课。'
            if await add_employee_reminder(db, employee_id=employee_id, kind='training', source_key=key,
                                           remind_on=today, message=message):
                sent += 1
    return sent


async def process_due_training_reminders(factory):
    async with factory.begin() as db:
        if await db.scalar(text("SELECT to_regclass('public.employee_reminder') IS NOT NULL")):
            return await check_training_reminders(db)
    return 0
