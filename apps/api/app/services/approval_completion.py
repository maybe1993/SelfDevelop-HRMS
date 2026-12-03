"""审批完成与请假落库；调用者持有实例锁，统一提交或回滚，不自行提交。"""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from uuid import UUID
from sqlalchemy import select
from app.models.approval import ApprovalBusinessEffect, FlowInstance, FlowNodeInstance
from app.models.attendance import LeaveRecord, LeaveType, LeaveQuota
from app.models.system import User, Employee
from app.services.request_contract import RESERVED, normalize_detail, payload_hash, minute

class CompletionError(ValueError):
    pass

def validate_leave_policy(detail, lt, has_quota, submitted_date):
    """纯函数核对已接入的假别规则，不访问数据库、不修改资料。"""
    days = Decimal(detail['days'])
    if days != days.quantize(Decimal('.000001')):
        raise CompletionError('请假天数最多保留六位小数，请修改申请后重提')
    if lt:
        if lt.status != 'active' or lt.is_public_rest:
            raise CompletionError('该假别已停用或属于排班公休，不能生成请假记录')
        if lt.require_proof and not detail.get('proof_id'):
            raise CompletionError('该假别需要请假证明，请员工补齐后重新提交。')
        use_legacy_step = lt.special_kind != 'compensatory' and getattr(lt, 'balance_step', None) is None
        if use_legacy_step and (lt.min_unit == 'day' or not lt.allow_half_day) and (days != days.to_integral_value()):
            raise CompletionError('该假别要求按整天请假，请修改起止时间和天数后重提')
        if use_legacy_step and lt.min_unit == 'half' and days * 2 != (days * 2).to_integral_value():
            raise CompletionError('该假别要求按半天请假，请修改天数后重提')
        if lt.max_continuous_days and days > lt.max_continuous_days:
            raise CompletionError('本次请假超过该假别的单次上限，请修改后重提')
        if lt.advance_notice_days and datetime.fromisoformat(detail['start_date']).date() < submitted_date + timedelta(days=lt.advance_notice_days):
            raise CompletionError('原申请未满足该假别的提前申请天数，请核对后重新发起')
    return days

async def complete_leave(db, inst):
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    await db.flush()
    inst = (await db.execute(select(FlowInstance).where(FlowInstance.id == inst.id)
        .with_for_update().execution_options(populate_existing=True))).scalar_one()
    if inst.status not in ('pending', 'approved'):
        raise CompletionError('该申请尚未通过，不能生成请假记录')
    form = inst.form_snapshot or {}
    meta = form.get('_request') or {}
    if not isinstance(meta, dict) or meta.get('version') != 1:
        raise CompletionError('原申请缺少可靠的来源信息，请联系管理员核对后重新发起')
    try:
        source = str(UUID(meta['source_id']))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise CompletionError('原申请来源信息异常，请联系管理员核对')
    # 旧编号不自动接入业务写入；避免相信历史表单内的伪造处理字段。
    if not inst.idempotency_key.startswith(('myreq:v1:', 'myreq:legacy:')) or inst.business_id != 'myreq-' + source:
        raise CompletionError('这张历史申请尚未接入请假生效，请核对后重新发起；本次审批未保存')
    owner = meta.get('owner_employee_id')
    user = (await db.execute(select(User).where(User.id == inst.applicant_id)
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if user is None or owner != form.get('applicant_employee_id') or owner != user.employee_id:
        raise CompletionError('申请人关联的员工信息已变化，请联系管理员核对；本次审批未保存')
    emp = (await db.execute(select(Employee).where(Employee.id == owner).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()
    if emp is None or emp.status not in ('active', 'probation'):
        raise CompletionError('申请员工当前不在职，请联系管理员核对；本次审批未保存')
    business = {k: v for k, v in form.items() if k not in RESERVED and not k.startswith('_')}
    try:
        detail = normalize_detail('leave', business)
    except ValueError as exc:
        raise CompletionError(str(exc))
    digest = payload_hash('leave', form.get('title'), detail, owner)
    if digest != meta.get('last_payload_hash', meta.get('payload_hash')):
        raise CompletionError('申请内容与来源记录不一致，请联系管理员核对')
    effect = await db.get(ApprovalBusinessEffect, inst.id)
    if effect:
        row = await db.get(LeaveRecord, effect.leave_record_id)
        if effect.source_id != source or effect.payload_hash != digest or row is None or row.approval_instance_id != inst.id or row.employee_id != owner:
            raise CompletionError('已有请假记录与原申请不一致，请联系管理员核对')
        if (row.leave_type, row.start_date.isoformat(), row.end_date.isoformat(), row.start_minute, row.end_minute, row.leave_days, row.reason) != (detail['leave_type'], detail['start_date'], detail['end_date'], minute(detail['start_time']), minute(detail['end_time'], True), Decimal(detail['days']), detail.get('note')):
            raise CompletionError('已有请假内容与原申请不一致，请联系管理员核对，不能覆盖原记录')
        return row
    if inst.status == 'approved':
        raise CompletionError('历史已通过申请不自动补写请假，请先核对原业务资料')
    linked = (await db.execute(select(LeaveRecord.id).where(LeaveRecord.approval_instance_id == inst.id))).first()
    if linked:
        raise CompletionError('该申请已有其他请假记录，请联系管理员核对，不能重复生成')
    lt = (await db.execute(select(LeaveType).where(LeaveType.key == detail['leave_type']).with_for_update())).scalar_one_or_none()
    quota = (await db.execute(select(LeaveQuota.id).where(LeaveQuota.employee_id == owner, LeaveQuota.leave_type == detail['leave_type']))).first()
    days = validate_leave_policy(detail, lt, bool(quota), inst.created_at.date())
    row = LeaveRecord(employee_id=owner, leave_type=detail['leave_type'],
        start_date=datetime.fromisoformat(detail['start_date']).date(), end_date=datetime.fromisoformat(detail['end_date']).date(),
        start_minute=minute(detail['start_time']), end_minute=minute(detail['end_time'], True),
        leave_days=days, reason=detail.get('note'), approval_instance_id=inst.id, status='approved')
    db.add(row)
    await db.flush()
    from app.services.leave_usage import consume
    await consume(db, inst, row)
    from app.services.attendance_freshness import leave_changed
    await leave_changed(db, row)
    db.add(ApprovalBusinessEffect(instance_id=inst.id, source_id=source, leave_record_id=row.id, payload_hash=digest))
    await db.flush()
    return row

async def finish_advance(db, inst, result, *, salary_approver_id=None):
    """所有完成路径共用；仍有其他并行待办时不结束整单。"""
    if not result.finished:
        return
    await db.flush()
    notice = None
    if result.finished_status == 'approved':
        pending = (await db.execute(select(FlowNodeInstance.id).where(FlowNodeInstance.instance_id == inst.id, FlowNodeInstance.status == 'pending'))).first()
        if pending:
            return
        if inst.business_type == 'compensatory':
            from app.services.comp_credit import LEGACY_APPLICATION
            raise CompletionError(LEGACY_APPLICATION)
        if inst.business_type == 'leave':
            await complete_leave(db, inst)
        elif inst.business_type == 'overtime':
            from app.services.overtime_completion import complete_overtime
            await complete_overtime(db, inst)
        elif inst.business_type in ('outing','business_trip'):
            from app.services.public_outing_completion import complete_public_outing
            await complete_public_outing(db, inst)
        elif inst.business_type == 'makeup':
            from app.services.makeup_completion import complete_makeup
            await complete_makeup(db, inst)
        elif inst.business_type == 'salary_adjust':
            from app.services.salary_adjust_approval import complete
            await complete(db, inst, salary_approver_id)
        elif inst.business_type == 'contract':
            from app.services.contract_approval import complete
            await complete(db, inst)
        elif inst.business_type == 'schedule_change':
            from app.services.schedule_changes import complete
            notice = await complete(db, inst)
        elif inst.business_type == 'training':
            from app.services.training_reservations import confirm
            await confirm(db, inst)
        elif inst.business_type in ('regular', 'transfer', 'resign'):
            from app.services.personnel_approval_effects import complete
            await complete(db, inst)
    inst.status = result.finished_status or 'approved'
    inst.finished_at = datetime.now(timezone.utc)
    if inst.status == 'terminated':
        from app.services.leave_usage import release_instance
        await release_instance(db, inst)
        if inst.business_type == 'training':
            from app.services.training_reservations import release
            await release(db, inst)
    return notice
