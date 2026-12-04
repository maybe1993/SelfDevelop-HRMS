"""考勤管理员为负责的员工申请调班。借调员工可在借调期间申请管理员指定的备选班次。"""
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select

from app.api.attendance_schedule import _recheck_schedule_access
from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.approval import FlowActionLog, FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import AttendanceShift, ShiftSchedule
from app.models.schedule_change import ScheduleChangeRequest
from app.models.system import Employee
from app.services import approval_runtime
from app.services.attendance_freshness import lock_sources
from app.services.employee_access import employee_access
from app.services.payroll_inputs import period_bounds
from app.services.schedule_changes import (
    active_versions, checked_basis, conflict, employee_choice_ids, employee_shift_options, matching_version,
    require_employee_choice,
)
from app.services.secondment import active_in, attendance_assignment, require_attendance_dates


router = APIRouter(prefix='/api/v1/attendance/schedule', tags=['attendance-schedule'])
self_router = APIRouter(prefix='/api/v1/my/attendance', tags=['employee-portal'])


class SelfScheduleChangeIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    work_date: date
    expected_shift_id: StrictInt = Field(gt=0)
    new_shift_id: StrictInt = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)
    request_id: UUID


class ScheduleChangeIn(SelfScheduleChangeIn):
    employee_id: StrictInt = Field(gt=0)


def own_employee(principal):
    if not principal.has_permission('portal:access') or principal.employee_id is None:
        raise Forbidden('portal:access', '请使用关联本人档案的员工账号。')
    return principal.employee_id


@self_router.get('/secondment-schedule')
async def own_secondment_schedule(db: DbSession, principal: CurrentPrincipal,
                                  period: str = Query(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')):
    employee_id = own_employee(principal)
    try:
        start, end = period_bounds(period)
    except (OverflowError, ValueError):
        raise NotFound('请选择有效的考勤月份。') from None
    loans = (await db.scalars(active_in(employee_id, start, end))).all()
    if not loans:
        return {'rows': [], 'shifts': []}
    versions = await active_versions(db, start, end)
    schedules = (await db.execute(select(ShiftSchedule, AttendanceShift).join(AttendanceShift, AttendanceShift.id == ShiftSchedule.shift_id)
        .where(ShiftSchedule.employee_id == employee_id, ShiftSchedule.work_date.between(start, end))
        .order_by(ShiftSchedule.work_date))).all()
    active = []
    selected = set()
    for row, shift in schedules:
        if not any(loan.start_date <= row.work_date <= loan.end_date for loan in loans):
            continue
        version = matching_version(versions, employee_id, row.work_date)
        if version is not None:
            choices = employee_choice_ids(version[0]) - {shift.id}
            if choices:
                active.append((row, shift, choices))
                selected.update(choices)
    shifts = [{'id': shift.id, 'name': shift.name, 'code': shift.code,
               'standard_minutes': shift.standard_minutes, 'crosses_midnight': shift.crosses_midnight}
              for shift in await employee_shift_options(db, selected)]
    available = {item['id'] for item in shifts}
    rows = [{'employee_id': employee_id, 'work_date': row.work_date, 'shift_id': shift.id,
             'shift_name': shift.name, 'shift_code': shift.code, 'source': row.source,
             'employee_choice_shift_ids': sorted(choices & available)}
            for row, shift, choices in active if choices & available]
    return {'rows': rows, 'shifts': shifts}


@self_router.post('/secondment-schedule/change-requests', status_code=201)
async def submit_own(payload: SelfScheduleChangeIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    employee_id = own_employee(principal)
    return await submit_change(ScheduleChangeIn(employee_id=employee_id, **payload.model_dump()), request, db, principal, own=True)


@router.post('/change-requests', status_code=201)
async def submit(payload: ScheduleChangeIn, request: Request, db: DbSession, principal: CurrentPrincipal):
    if not principal.has_permission('attendance:write'):
        raise Forbidden('attendance:write')
    return await submit_change(payload, request, db, principal)


async def _confirm_scope(request, db, principal, spans, own):
    if own:
        await db.flush()
        _, user = await current_login(request, db, lock=True)
        if user.employee_id != spans[0][0]:
            raise NotFound('当前账号的员工资料已变化，请重新登录。')
    else:
        await _recheck_schedule_access(request, db, principal, spans=spans)


async def submit_change(payload, request, db, principal, *, own=False):
    await lock_sources(db)
    spans = [(payload.employee_id, payload.work_date, payload.work_date)]
    loan = await attendance_assignment(db, payload.employee_id, payload.work_date)
    if own:
        if loan is None:
            raise NotFound('这一天不在你的借调期间。如需调班，请联系考勤管理员提交申请。')
        version = matching_version(await active_versions(db, payload.work_date, payload.work_date),
                                   payload.employee_id, payload.work_date)
        if version is None:
            raise conflict('该日期尚未开放员工选择备选班次，请联系考勤管理员。')
        require_employee_choice(version[0], payload.new_shift_id)
    else:
        await require_attendance_dates(db, await employee_access(db, principal), spans)
    key = f'schedule-change:{principal.user_id}:{payload.request_id}'
    old = await db.scalar(select(FlowInstance).where(FlowInstance.idempotency_key == key))
    if old:
        change = await db.get(ScheduleChangeRequest, old.id)
        if (not change or change.employee_id != payload.employee_id or change.work_date != payload.work_date
                or change.old_shift_id != payload.expected_shift_id or change.new_shift_id != payload.new_shift_id
                or old.form_snapshot.get('reason') != payload.reason):
            raise conflict('上次提交使用了同一申请编号，内容有变化。请重新打开申请。')
        await _confirm_scope(request, db, principal, spans, own)
        await db.commit()
        return {'instance_id': old.id, 'status': old.status, 'message': '这份调班申请已提交。'}
    version, shifts, basis = await checked_basis(db, payload.employee_id, payload.work_date,
                                                 payload.expected_shift_id, payload.new_shift_id)
    from app.services.attendance_locks import protect
    await protect(db, [payload.employee_id], payload.work_date, payload.work_date, neighbors=True)
    proposed = {(payload.employee_id, payload.work_date): payload.new_shift_id}
    from app.services.schedule_hours_limit import check_proposed, warning_text
    weekly_warnings, period_warnings = await check_proposed(db, proposed)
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
    if loan is not None:
        form['_secondment_schedule'] = {'secondment_id': loan.id, 'host_department_id': loan.host_department_id,
                                        'own_request': own}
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
    await _confirm_scope(request, db, principal, spans, own)
    await db.commit()
    message = '已提交调班申请。批准前，员工仍按原班次出勤。'
    message += warning_text(weekly_warnings + period_warnings)
    return {'instance_id':inst.id, 'status':inst.status, 'message':message}
