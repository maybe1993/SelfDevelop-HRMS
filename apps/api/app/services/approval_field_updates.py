"""审批人只能追加本次办理说明，申请正文由提交人维护。"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.approval import FlowActionLog
from app.services.approval_step_fields import field_access_for
from app.services.approval_visibility import _base
from app.services.field_visibility import field_mode


async def apply_updates(db, inst, node, principal, changes):
    if not changes:
        return
    if set(changes) != {'note'}:
        raise ValueError('申请内容有误，请驳回给提交人修改后重新提交。')
    note = changes['note']
    if not isinstance(note, str) or not note.strip() or len(note.strip()) > 2000:
        raise ValueError('请填写本次补充说明，最多 2000 个字。')
    # 与当前待办的办理结果使用同一事务，校验失败或提交失败时一并撤销。
    db.add(FlowActionLog(
        instance_id=inst.id, node_instance_id=node.id, node_key=node.node_key,
        actor_id=principal.user_id, template_version_id=inst.template_version_id,
        action='step_note', comment=None,
        form_snapshot={'note': note.strip(), 'node_name': node.name},
        created_at=datetime.now(timezone.utc),
    ))


async def current_notes(db, instance_ids):
    if not instance_ids:
        return {}
    logs = await db.scalars(select(FlowActionLog).where(
        FlowActionLog.instance_id.in_(instance_ids),
        FlowActionLog.action.in_(('step_note', 'resubmit')),
    ).order_by(FlowActionLog.instance_id, FlowActionLog.id))
    result = {}
    for log in logs:
        if log.action == 'resubmit':
            result.pop(log.instance_id, None)
        else:
            snapshot = log.form_snapshot or {}
            result.setdefault(log.instance_id, []).append({
                'note': snapshot.get('note'), 'node_name': snapshot.get('node_name'),
                'at': log.created_at.isoformat(),
            })
    return result


def attach_notes(row, notes, principal, frozen_node):
    policy = field_access_for(principal, row['business_type'], frozen_node)
    if ((policy is None or 'note' in policy)
            and field_mode(principal, _base(row['business_type']), 'approval') == 'visible'
            and not row.get('content_hidden') and notes):
        return {**row, 'step_notes': notes}
    return row
