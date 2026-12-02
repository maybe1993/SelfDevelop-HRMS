"""员工本人查看和签收培训、考勤提醒。"""
from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, NotFound
from app.api.employee import _commit_request_write, _require_employee
from app.models.employee_reminder import EmployeeReminder

router = APIRouter(prefix='/api/v1/my/reminders', tags=['employee-portal'])


@router.get('')
async def list_reminders(db: DbSession, principal: CurrentPrincipal,
                         before_id: int | None = Query(None, gt=0)):
    employee = await _require_employee(db, principal)
    query = select(EmployeeReminder).where(EmployeeReminder.employee_id == employee.id)
    if before_id is not None:
        query = query.where(EmployeeReminder.id < before_id)
    rows = (await db.scalars(query.order_by(EmployeeReminder.id.desc()).limit(51))).all()
    return {'rows': [{'id': row.id, 'kind': row.kind, 'remind_on': row.remind_on,
                      'message': row.message, 'read_at': row.read_at} for row in rows[:50]],
            'next_before_id': rows[49].id if len(rows) > 50 else None}


@router.post('/{reminder_id}/read')
async def mark_reminder_read(reminder_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    employee = await _require_employee(db, principal)
    row = await db.scalar(select(EmployeeReminder).where(
        EmployeeReminder.id == reminder_id, EmployeeReminder.employee_id == employee.id).with_for_update())
    if row is None:
        raise NotFound('没有找到这条提醒。')
    if row.read_at is None:
        row.read_at = datetime.now(timezone.utc)
    read_at = row.read_at
    await _commit_request_write(request, db, principal)
    return {'read_at': read_at}
