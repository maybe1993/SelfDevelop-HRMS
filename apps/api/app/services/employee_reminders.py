"""员工站内收件，同一来源重复办理时保留原文和查收时间。"""
from datetime import date

from sqlalchemy.dialects.postgresql import insert

from app.models.employee_reminder import EmployeeReminder


async def add_employee_reminder(db, *, employee_id: int, kind: str, source_key: str,
                                remind_on: date, message: str) -> bool:
    row = insert(EmployeeReminder).values(employee_id=employee_id, kind=kind, source_key=source_key,
                                          remind_on=remind_on, message=message)
    saved_id = await db.scalar(row.on_conflict_do_nothing(constraint='uq_employee_reminder_source')
                               .returning(EmployeeReminder.id))
    return saved_id is not None
