"""直接办理和审批到期办理共用同一套人事规则与历史流水；不提交事务。"""
from app.models.hr import LifecycleEvent, TransferRecord
from app.services.hr_lifecycle import EVENT_TRANSFER, apply_event


async def record_change(db, employee, action, *, effective_date, department_id=None,
                        position_id=None, reason=None, operated_by=None, approval_instance_id=None, last_pay_date=None):
    before = (employee.status, employee.department_id, employee.position_id)
    apply_event(employee, action, effective_date=effective_date,
                department_id=department_id, position_id=position_id)
    event = LifecycleEvent(employee_id=employee.id, action=action,
        status_before=before[0], status_after=employee.status, effective_date=effective_date,
        last_pay_date=(last_pay_date or employee.last_pay_date) if action == 'resign' else None,
        department_before=before[1], department_after=employee.department_id,
        position_before=before[2], position_after=employee.position_id,
        reason=reason, operated_by=operated_by, approval_instance_id=approval_instance_id)
    db.add(event)
    if action == EVENT_TRANSFER:
        db.add(TransferRecord(employee_id=employee.id, effective_date=effective_date,
            department_before=before[1], department_after=employee.department_id,
            position_before=before[2], position_after=employee.position_id,
            reason=reason, operated_by=operated_by))
    await db.flush()
    return event
