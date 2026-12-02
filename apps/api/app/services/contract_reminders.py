"""按北京时间检查合同，只投递一次，每次查收仍受当前员工范围限制。"""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import or_, select, text

from app.models.contract_reminder import ContractReminder, ContractReminderEvent, ContractReminderSetting
from app.models.hr import Contract
from app.models.system import DataScopeRule, Employee, Permission, Role, RolePermission, User, UserRole
from app.services.employee_access import employee_access
from app.services.employment_cutoffs import shanghai_today
from app.services.hr_lifecycle import CONTRACT_EXPIRING, contract_status
from app.services.permissions import Principal, scopes_for_roles

RECEIVE = 'employee:contract_alert_receive'
MANAGE = 'employee:contract_alert_manage'
READ = 'employee:read'


async def _recipients(db, contracts, today):
    # 先从启用角色筛出负责提醒的账号。合同查看权和数据范围仍按全部有效角色取并集。
    can_receive = select(RolePermission.role_id).join(Permission).where(Permission.code == RECEIVE)
    rows = await db.execute(select(User.id, User.username, User.employee_id)
        .join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
        .outerjoin(Employee, Employee.id == User.employee_id)
        .where(User.status == 'active', Role.status == 'active', Role.id.in_(can_receive),
               or_(Employee.last_pay_date.is_(None), Employee.last_pay_date >= today)).distinct())
    people = {c.employee_id for c in contracts}
    by_employee = defaultdict(list)
    for uid, username, eid in rows.all():
        roles = (await db.scalars(select(Role).join(UserRole).where(UserRole.user_id == uid, Role.status == 'active'))).all()
        ids = [role.id for role in roles]
        superuser = any(role.is_super for role in roles)
        permissions = set(await db.scalars(select(Permission.code).join(RolePermission)
            .where(RolePermission.role_id.in_(ids), Permission.code.in_((READ, RECEIVE)))))
        if RECEIVE not in permissions or (not superuser and READ not in permissions):
            continue
        rules = (await db.scalars(select(DataScopeRule).where(DataScopeRule.role_id.in_(ids)))).all()
        scopes = scopes_for_roles(roles, rules)
        principal = Principal(uid, username, eid, is_super=superuser,
            scopes=tuple((key, frozenset(value)) for key, value in scopes.items()))
        access = await employee_access(db, principal)
        visible = people if access.unrestricted else await db.scalars(access.employee_ids().where(Employee.id.in_(people)))
        for emp_id in visible:
            by_employee[emp_id].append(uid)
    return by_employee


async def check_contracts(db, *, today=None):
    today = today or shanghai_today()
    setting = await db.scalar(select(ContractReminderSetting).where(ContractReminderSetting.id == 1)
                              .with_for_update(skip_locked=True))
    if not setting or not setting.enabled or setting.last_checked_on == today:
        return 0
    contracts = (await db.scalars(select(Contract).where(
        Contract.terminated.is_(False), Contract.contract_type != 'open_ended',
        Contract.end_date.between(today, today + timedelta(days=setting.advance_days)),
        ~select(ContractReminderEvent).where(ContractReminderEvent.contract_id == Contract.id).exists())
        .order_by(Contract.id).with_for_update())).all()
    recipients = await _recipients(db, contracts, today) if contracts else {}
    receipts = []
    for contract in contracts:
        users = recipients.get(contract.employee_id)
        if not users or contract_status(start_date=contract.start_date, end_date=contract.end_date,
                                       today=today, warn_days=setting.advance_days) != CONTRACT_EXPIRING:
            continue
        db.add(ContractReminderEvent(contract_id=contract.id, end_date=contract.end_date, sent_on=today))
        receipts.extend(ContractReminder(contract_id=contract.id, user_id=uid) for uid in users)
    await db.flush()
    db.add_all(receipts)
    setting.last_checked_on = today
    return len(receipts)


async def process_due_reminders(factory):
    async with factory.begin() as db:
        if await db.scalar(text("SELECT to_regclass('public.contract_reminder_setting') IS NOT NULL")):
            await check_contracts(db)
