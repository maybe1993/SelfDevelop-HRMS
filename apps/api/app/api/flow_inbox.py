"""员工中心的办理提醒和抄送。每一条收件记录都属于一个实际收件账号。"""
from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, Forbidden, NotFound
from app.core.login_access import current_login
from app.models.approval import FlowCC, FlowInstance, FlowNodeInstance, FlowTemplateVersion
from app.models.system import Employee, User
from app.services.approval_step_fields import frozen_step, project_step_row, step_field_catalog
from app.services.approval_visibility import approval_row_view
from app.services.employee_access import employee_access

router = APIRouter(prefix='/api/v1/my/flow-inbox', tags=['employee-portal'])


def receipts(principal):
    if not principal.has_permission('portal:access'):
        raise Forbidden('portal:access', '当前账号不能使用员工中心。')
    return (select(FlowCC, FlowInstance, FlowTemplateVersion.definition)
            .join(FlowInstance, FlowInstance.id == FlowCC.instance_id)
            .join(FlowTemplateVersion, FlowTemplateVersion.id == FlowInstance.template_version_id)
            .where(FlowCC.receiver_id == principal.user_id))


def describe(receipt, instance, definition):
    step = frozen_step(definition, receipt.node_key)
    kind = ('approval_due' if receipt.reminder_task_id is not None else
            {'notify': 'notice', 'cc_or': 'copy'}.get(step.get('type'), 'unknown'))
    return {'id': receipt.id, 'kind': kind, 'is_read': receipt.is_read, 'received_at': receipt.created_at,
            'business_type': instance.business_type}, step


@router.get('')
async def list_receipts(db: DbSession, principal: CurrentPrincipal,
                        before_id: int | None = Query(default=None, gt=0)):
    query = receipts(principal)
    if before_id is not None:
        query = query.where(FlowCC.id < before_id)
    rows = (await db.execute(query.order_by(FlowCC.id.desc()).limit(51))).all()
    rows_on_page = rows[:50]
    return {'rows': [describe(*row)[0] for row in rows_on_page],
            'next_before_id': rows_on_page[-1][0].id if len(rows) > len(rows_on_page) else None}


async def get_receipt(db, principal, receipt_id, *, lock=False):
    query = receipts(principal).where(FlowCC.id == receipt_id)
    if lock:
        query = query.with_for_update(of=FlowCC)
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise NotFound('没有找到这条收件记录。')
    return row


@router.get('/{receipt_id}')
async def receipt_detail(receipt_id: int, db: DbSession, principal: CurrentPrincipal):
    receipt, instance, definition = await get_receipt(db, principal, receipt_id)
    summary, step = describe(receipt, instance, definition)
    result = {**summary, 'fields': []}
    if summary['kind'] == 'approval_due':
        result['pending'] = instance.status == 'pending' and (await db.scalar(
            select(FlowNodeInstance.id).where(FlowNodeInstance.id == receipt.reminder_task_id,
                FlowNodeInstance.instance_id == instance.id, FlowNodeInstance.assignee_id == principal.user_id,
                FlowNodeInstance.status == 'pending'))) is not None
        return result
    if summary['kind'] != 'copy':
        return result
    form = receipt.content_snapshot
    if not isinstance(form, dict):
        return result
    access = await employee_access(db, principal)
    if instance.business_type == 'schedule_change':
        from app.models.schedule_change import ScheduleChangeRequest
        from app.services.secondment import attendance_date_scope
        subject = await db.scalar(select(ScheduleChangeRequest.employee_id).where(
            ScheduleChangeRequest.instance_id == instance.id,
            attendance_date_scope(access, ScheduleChangeRequest.employee_id, ScheduleChangeRequest.work_date)))
    else:
        request = form.get('_request')
        owner = form.get('applicant_employee_id')
        if (not isinstance(request, dict) or request.get('version') != 1 or type(owner) is not int
                or type(request.get('owner_employee_id')) is not int or request['owner_employee_id'] != owner
                or instance.business_id != 'myreq-' + str(request.get('source_id'))):
            return result
        subject = await db.scalar(select(Employee.id).join(User, User.employee_id == Employee.id).where(
            User.id == instance.applicant_id, Employee.id == owner, access.predicate()))
    if subject is None:
        return result
    projected = approval_row_view({'instance_id': instance.id, 'business_type': instance.business_type,
                                   'form': form}, principal)
    projected = project_step_row(projected, step, principal)
    from app.services.leave_labels import attach_approval_leave_labels
    await attach_approval_leave_labels(db, [projected])
    values = projected['form']
    # 使用业务字段清单展示。证明原件及其编号有独立查看权限，抄送不提供原件入口。
    for field in step_field_catalog(instance.business_type):
        key = field['value']
        value = values.get(key)
        if key != 'proof_id' and value is not None and not isinstance(value, (list, dict)):
            shown = {'key': key, 'label': field['label'], 'value': value}
            if key == 'leave_type' and 'leave_type_label' in projected:
                shown['leave_type_label'] = projected['leave_type_label']
            result['fields'].append(shown)
    return result


@router.post('/{receipt_id}/read')
async def mark_read(receipt_id: int, request: Request, db: DbSession, principal: CurrentPrincipal):
    receipt, _, _ = await get_receipt(db, principal, receipt_id, lock=True)
    await current_login(request, db, lock=True)
    receipt.is_read = True
    await db.commit()
    return {'is_read': True}
