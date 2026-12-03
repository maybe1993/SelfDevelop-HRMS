"""只为当前审批待办发送站内提醒。"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from app.models.approval import NODE_APPROVAL, FlowCC, FlowInstance, FlowNodeInstance
from app.models.system import Permission, Role, RolePermission, User, UserRole

SETTING_KEYS = ('after_minutes', 'interval_minutes', 'max_count')
MAX_SETTING = 2_147_483_647


def valid_due_reminder(settings):
    return (isinstance(settings, dict) and set(settings) == set(SETTING_KEYS)
            and all(type(settings[key]) is int and 0 < settings[key] <= MAX_SETTING for key in SETTING_KEYS))


def due_reminder_schedule(node_type, settings, assignee_id):
    if node_type != NODE_APPROVAL or not valid_due_reminder(settings):
        return {}
    schedule = {'due_reminder': dict(settings)}
    if assignee_id is not None:
        schedule['due_reminder_at'] = datetime.now(timezone.utc) + timedelta(minutes=settings['after_minutes'])
    return schedule


def _due_tasks(now):
    node = FlowNodeInstance
    portal_access = (select(UserRole.id).join(Role, Role.id == UserRole.role_id)
        .outerjoin(RolePermission, RolePermission.role_id == Role.id)
        .outerjoin(Permission, Permission.id == RolePermission.permission_id)
        .where(UserRole.user_id == node.assignee_id, Role.status == 'active',
               or_(Role.is_super.is_(True), Permission.code == 'portal:access'))
        .correlate(node).exists())
    return (select(node).join(User, User.id == node.assignee_id)
        .where(node.node_type == NODE_APPROVAL, node.status == 'pending', node.due_reminder_at <= now,
               User.status == 'active', portal_access))


async def check_due_flow_reminders(db, *, now=None, limit=100):
    now = now or datetime.now(timezone.utc)
    due = _due_tasks(now)
    # 审批、转交和退回先锁申请。沿用同一顺序，且让正在办理的申请等下一轮。
    first_due = (due.with_only_columns(func.min(FlowNodeInstance.due_reminder_at), maintain_column_froms=True)
                 .where(FlowNodeInstance.instance_id == FlowInstance.id).correlate(FlowInstance).scalar_subquery())
    instance_ids = (await db.scalars(select(FlowInstance.id)
        .where(FlowInstance.status == 'pending', first_due.is_not(None))
        .order_by(first_due, FlowInstance.id).limit(limit).with_for_update(skip_locked=True))).all()
    if not instance_ids:
        return 0
    tasks = (await db.scalars(due.where(FlowNodeInstance.instance_id.in_(instance_ids))
        .order_by(FlowNodeInstance.id).with_for_update(of=FlowNodeInstance, skip_locked=True))).all()
    sent = 0
    for node in tasks:
        settings = node.due_reminder
        if not valid_due_reminder(settings) or node.due_reminders_sent >= settings['max_count']:
            node.due_reminder_at = None
            continue
        occurrence = node.due_reminders_sent + 1
        receipt = insert(FlowCC).values(instance_id=node.instance_id, receiver_id=node.assignee_id,
            reminder_task_id=node.id, dispatch_round=occurrence, created_at=now)
        delivered = await db.scalar(receipt.on_conflict_do_nothing(constraint='uq_flow_cc_reminder_task_round')
                                    .returning(FlowCC.id))
        sent += delivered is not None
        node.due_reminders_sent = occurrence
        # 服务重启后从实际发送时间计间隔，避免把错过的提醒一次发完。
        node.due_reminder_at = (now + timedelta(minutes=settings['interval_minutes'])
                                if occurrence < settings['max_count'] else None)
    return sent


async def process_due_flow_reminders(factory):
    async with factory.begin() as db:
        if await db.scalar(text("SELECT to_regclass('public.ix_flow_due_pending') IS NOT NULL")):
            return await check_due_flow_reminders(db)
    return 0
