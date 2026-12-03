"""主管和考勤管理员从排班表为自己负责的员工申请调班。"""
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select

from app.api.attendance_schedule import _recheck_schedule_access
from app.api.deps import CurrentPrincipal, DbSession, Forbidden
from app.models.approval import FlowActionLog, FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.schedule_change import ScheduleChangeRequest
from app.models.system import Employee
from app.services import approval_runtime
from app.services.attendance_freshness import lock_sources
from app.services.employee_access import employee_access
from app.services.schedule_changes import checked_basis, conflict


router = APIRouter(prefix='/api/v1/attendance/schedule', tags=['attendance-schedule'])


class ScheduleChangeIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    employee_id: StrictInt = Field(gt=0)
    work_date: date
    expected_shift_id: StrictInt = Field(gt=0)
    new_shift_id: StrictInt = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)
    request_id: UUID


@router.post('/change-requests', status_code=201)
async def submit(payload: ScheduleChangeIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('attendance:write'):
        raise Forbidden('attendance:write')
    access = await employee_access(db, principal)
    await access.require_ids(db, [payload.employee_id])
    await lock_sources(db)
    key = f'schedule-change:{principal.user_id}:{payload.request_id}'
    old = await db.scalar(select(FlowInstance).where(FlowInstance.idempotency_key == key))
    if old:
        change = await db.get(ScheduleChangeRequest, old.id)
        if (not change or change.employee_id != payload.employee_id or change.work_date != payload.work_date
                or change.old_shift_id != payload.expected_shift_id or change.new_shift_id != payload.new_shift_id
                or old.form_snapshot.get('reason') != payload.reason):
            raise conflict('上次提交使用了同一申请编号，内容有变化。请重新打开申请。')
        await _recheck_schedule_access(request, db, principal, [payload.employee_id])
        await db.commit()
        return {'instance_id': old.id, 'status': old.status, 'message': '这份调班申请已提交。'}
    version, shifts, basis = await checked_basis(db, payload.employee_id, payload.work_date,
                                                 payload.expected_shift_id, payload.new_shift_id)
    from app.services.attendance_locks import protect
    await protect(db, [payload.employee_id], payload.work_date, payload.work_date, neighbors=True)
    proposed = {(payload.employee_id, payload.work_date): payload.new_shift_id}
    from app.services import schedule_week, schedule_period
    warnings = await schedule_week.saved_warnings(db, proposed, proposed=proposed)
    warnings += await schedule_period.saved_warnings(db, proposed, proposed=proposed)
    template = await db.scalar(select(FlowTemplateVersion).join(FlowTemplate,
        FlowTemplate.current_version_id == FlowTemplateVersion.id).where(FlowTemplate.business_type == 'schedule_change',
        FlowTemplate.status == 'published', FlowTemplateVersion.published.is_(True)))
    if template is None:
        raise conflict('排班变更审批流程尚未发布，请联系流程管理员。')
    target = await db.get(Employee, payload.employee_id)
    actor = await db.get(Employee, principal.employee_id) if principal.employee_id else None
    form = {'employee_name': target.name, 'work_date': str(payload.work_date),
            'old_shift_name': shifts[payload.expected_shift_id].name, 'new_shift_name': shifts[payload.new_shift_id].name,
            'reason': payload.reason, 'applicant_name': actor.name if actor else principal.username,
            'applicant_employee_id': principal.employee_id,
            'title': f'{target.name}的排班变更申请', 'request_type': 'schedule_change'}
    inst = FlowInstance(business_type='schedule_change', business_id=key, idempotency_key=key,
        template_version_id=template.id, applicant_id=principal.user_id, status='pending',
        current_node_key='start', form_snapshot=form)
    db.add(inst)
    await db.flush()
    db.add(ScheduleChangeRequest(instance_id=inst.id, version_id=version[0].id, activation_id=version[1],
        employee_id=target.id, work_date=payload.work_date, old_shift_id=payload.expected_shift_id,
        new_shift_id=payload.new_shift_id, basis_digest=basis, applied=False))
    definition = template.definition
    result = await approval_runtime.advance(db, inst, definition['nodes'], None, {**form, '_definition':definition}, action_count=0)
    if result.finished:
        raise conflict('此流程没有可办理的人工审批步骤，请联系流程管理员核对。原排班保留。')
    for log in result.logs:
        db.add(FlowActionLog(instance_id=inst.id, node_instance_id=None, node_key=log.get('node_key'),
            action=log['action'], actor_id=log.get('actor_id',principal.user_id),
            comment=log.get('comment'), form_snapshot={}, created_at=datetime.now(timezone.utc)))
    await _recheck_schedule_access(request, db, principal, [target.id])
    await db.commit()
    message = '已提交调班申请。批准前，员工仍按原班次出勤。'
    from app.services.schedule_hours_limit import warning_text
    message += warning_text(warnings)
    return {'instance_id':inst.id, 'status':inst.status, 'message':message}
