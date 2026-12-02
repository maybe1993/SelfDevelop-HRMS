"""请假证明的归属和查看范围。审批时和下载时都按当前资料核对。"""
from hashlib import sha256
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import undefer

from app.api.deps import NotFound
from app.models.approval import ApprovalBusinessEffect, FlowInstance, FlowNodeInstance, FlowTemplateVersion
from app.models.attendance import LeaveRecord
from app.models.leave_proof import LeaveProof
from app.models.system import Employee
from app.services.employee_access import employee_access

READ = 'attendance:leave_proof_read'
MISSING = '找不到这份证明，或当前没有查看权限'
KINDS = ('leave', 'compensatory')


class LeaveProofError(ValueError):
    pass


def receipt(doc):
    return dict(id=str(doc.id), filename=doc.filename, media_type=doc.media_type, size_bytes=doc.size_bytes)


def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        raise LeaveProofError('请重新选择已上传的证明文件') from None


def _target(instance_id, leave_record_id):
    if (instance_id is None) == (leave_record_id is None):
        raise LeaveProofError('请先核对证明对应的请假单')
    return (LeaveProof.instance_id == instance_id if instance_id is not None
            else LeaveProof.leave_record_id == leave_record_id)


async def _check_target(db, employee_id, instance_id, leave_record_id):
    if instance_id is not None:
        flow = await db.scalar(select(FlowInstance).where(FlowInstance.id == instance_id)
                               .with_for_update().execution_options(populate_existing=True))
        if (flow is None or flow.business_type not in KINDS
                or (flow.form_snapshot or {}).get('applicant_employee_id') != employee_id):
            raise LeaveProofError('这份证明与当前请假员工或申请不符')
    else:
        manual = await db.scalar(select(LeaveRecord).where(LeaveRecord.id == leave_record_id)
                                 .with_for_update().execution_options(populate_existing=True))
        if manual is None or manual.employee_id != employee_id or manual.approval_instance_id is not None:
            raise LeaveProofError('请核对证明和代录请假的员工及来源')


async def bind_proof(db, proof_id, *, employee_id, instance_id=None, leave_record_id=None):
    target = _target(instance_id, leave_record_id)
    await _check_target(db, employee_id, instance_id, leave_record_id)
    doc = await db.scalar(select(LeaveProof).where(LeaveProof.id == _uuid(proof_id))
                          .with_for_update().execution_options(populate_existing=True))
    if doc is None or doc.employee_id != employee_id or not doc.active:
        raise LeaveProofError('请重新选择这位员工当前可用的证明')
    if doc.instance_id is not None or doc.leave_record_id is not None:
        if (doc.instance_id, doc.leave_record_id) != (instance_id, leave_record_id):
            raise LeaveProofError('该证明已经用于另一张请假单，请重新上传')
        return receipt(doc)
    old = await db.scalar(select(LeaveProof).where(target, LeaveProof.active).with_for_update())
    if old is not None:
        old.active = False
        await db.flush()
    doc.instance_id, doc.leave_record_id = instance_id, leave_record_id
    await db.flush()
    return receipt(doc)


async def require_bound_proof(db, proof_id, *, employee_id, instance_id=None, leave_record_id=None):
    target = _target(instance_id, leave_record_id)
    doc = await db.scalar(select(LeaveProof).where(LeaveProof.id == _uuid(proof_id), target,
        LeaveProof.employee_id == employee_id, LeaveProof.active).options(undefer(LeaveProof.content))
        .with_for_update(read=True).execution_options(populate_existing=True))
    if doc is None:
        raise LeaveProofError('这张请假单没有对应的有效证明，请核对后重新提交')
    checked_bytes(doc)
    return receipt(doc)


def checked_bytes(doc):
    if len(doc.content) != doc.size_bytes or sha256(doc.content).hexdigest() != doc.sha256:
        raise LeaveProofError('证明文件与保存时不一致，请联系 HR 核对')
    return doc.content


async def _access_reasons(db, principal, documents):
    documents = [doc for doc in documents if doc.active]
    result = {}
    portal = principal.has_permission('portal:access')
    for doc in documents:
        if portal and doc.employee_id == principal.employee_id:
            result[doc.id] = 'employee'
    if principal.has_permission(READ):
        ids = {doc.employee_id for doc in documents}
        access = await employee_access(db, principal)
        allowed = set((await db.scalars(select(Employee.id).where(
            Employee.id.in_(ids), access.predicate()))).all()) if ids else set()
        for doc in documents:
            draft = doc.instance_id is None and doc.leave_record_id is None
            if (doc.id not in result and doc.employee_id in allowed
                    and (not draft or (doc.uploaded_by == principal.user_id and principal.has_permission('leave:write')))):
                result[doc.id] = 'hr'
    pending = {doc.instance_id: doc for doc in documents if doc.id not in result and doc.instance_id is not None}
    if portal and pending:
        # 并行分支的待办可能有不同节点名，每个仍在待办的实际审批节点都可办理。
        from app.services.approval_step_fields import field_access_for, frozen_step
        tasks = (await db.execute(select(FlowInstance, FlowNodeInstance.node_key, FlowTemplateVersion.definition)
            .join(FlowNodeInstance, FlowNodeInstance.instance_id == FlowInstance.id)
            .join(FlowTemplateVersion, FlowTemplateVersion.id == FlowInstance.template_version_id)
            .where(FlowInstance.id.in_(pending), FlowInstance.business_type.in_(KINDS), FlowInstance.status == 'pending',
                   FlowNodeInstance.assignee_id == principal.user_id, FlowNodeInstance.node_type == 'approval',
                   FlowNodeInstance.status == 'pending'))).all()
        for flow, key, definition in tasks:
            policy = field_access_for(principal, flow.business_type, frozen_step(definition, key))
            if policy is not None and 'proof_id' not in policy:
                continue
            doc = pending[flow.id]
            if (flow.form_snapshot or {}).get('applicant_employee_id') != doc.employee_id:
                continue
            result[doc.id] = 'approver'
    return result


async def visible_record_proofs(db, principal, rows):
    records = {r.id: r for r in rows}
    if not records:
        return {}
    associated = {iid: rid for iid, rid in (await db.execute(select(
        ApprovalBusinessEffect.instance_id, ApprovalBusinessEffect.leave_record_id).where(
            ApprovalBusinessEffect.leave_record_id.in_(records)))).all()
        if records[rid].approval_instance_id == iid}
    docs = (await db.scalars(select(LeaveProof).where(LeaveProof.active, or_(
        LeaveProof.leave_record_id.in_(records), LeaveProof.instance_id.in_(associated))))).all()
    reasons = await _access_reasons(db, principal, docs)
    result = {}
    for doc in docs:
        rid = associated.get(doc.instance_id) if doc.instance_id is not None else doc.leave_record_id
        if rid in records and doc.employee_id == records[rid].employee_id and doc.id in reasons:
            result[rid] = receipt(doc)
    return result


async def step_proofs(db, principal, instances):
    """逐单核对文件归属，原件查看权单独计算。列表只读取文件信息。"""
    leaves = {i.id: i.form_snapshot or {} for i in instances if i.business_type == 'leave' and isinstance(i.form_snapshot, dict)}
    if not leaves:
        return {}
    documents = list(await db.scalars(select(LeaveProof).where(LeaveProof.instance_id.in_(leaves), LeaveProof.active)))
    documents = [doc for doc in documents if leaves[doc.instance_id].get('applicant_employee_id') == doc.employee_id
                 and leaves[doc.instance_id].get('proof_id') == str(doc.id)]
    readers = await _access_reasons(db, principal, documents)
    return {doc.instance_id: receipt(doc) if doc.id in readers else None for doc in documents}


def step_proof_fields(row, principal, iid, proofs):
    from app.services.approval_visibility import OTHER
    from app.services.field_visibility import field_mode

    policy = row.get('field_access')
    if row['business_type'] != 'leave' or policy is not None and 'proof_id' not in policy:
        return {}
    if field_mode(principal, OTHER, 'approval') != 'visible' and not (policy is None and proofs.get(iid)):
        return {}
    fields = {'proof_submitted': iid in proofs}
    if proofs.get(iid) is not None:
        fields['proof'] = proofs[iid]
    return fields


async def visible_proof(db, principal, *, instance_id=None, leave_record_id=None):
    _target(instance_id, leave_record_id)
    if leave_record_id is not None:
        record = await db.get(LeaveRecord, leave_record_id)
        return (await visible_record_proofs(db, principal, [record])).get(leave_record_id) if record else None
    doc = await db.scalar(select(LeaveProof).where(LeaveProof.instance_id == instance_id, LeaveProof.active))
    return receipt(doc) if doc and await _access_reasons(db, principal, [doc]) else None


async def for_download(db, principal, proof_id):
    # 与重提、批准使用相同的顺序。若绑定刚好发生在首次读取后，要求再查一次。
    first = await db.scalar(select(LeaveProof).where(LeaveProof.id == proof_id))
    if first is None or not first.active:
        raise NotFound(MISSING)
    initial = (first.instance_id, first.leave_record_id)
    if initial[0] is not None:
        await db.scalar(select(FlowInstance.id).where(FlowInstance.id == initial[0]).with_for_update(read=True))
    elif initial[1] is not None:
        await db.scalar(select(LeaveRecord.id).where(LeaveRecord.id == initial[1]).with_for_update(read=True))
    doc = await db.scalar(select(LeaveProof).where(LeaveProof.id == proof_id, LeaveProof.active)
        .with_for_update(read=True).execution_options(populate_existing=True))
    if doc is None or (doc.instance_id, doc.leave_record_id) != initial:
        raise NotFound(MISSING)
    reason = (await _access_reasons(db, principal, [doc])).get(doc.id)
    if reason is None:
        raise NotFound(MISSING)
    await db.refresh(doc, attribute_names=['content'])
    return doc, reason, checked_bytes(doc)


async def verify_download_scope(db, principal, doc, reason):
    if reason == 'hr':
        # 等待登录核对期间，员工或人事可能已经调动；以两人的当前部门为准。
        ids = {n for n in (doc.employee_id, principal.employee_id) if n is not None}
        await db.execute(select(Employee).where(Employee.id.in_(ids)).order_by(Employee.id)
                         .with_for_update(read=True).execution_options(populate_existing=True))
        if not await _access_reasons(db, principal, [doc]):
            raise NotFound(MISSING)
    return reason


async def clear_instance_proof(db, *, instance_id, employee_id):
    await _check_target(db, employee_id, instance_id, None)
    current = await db.scalar(select(LeaveProof).where(LeaveProof.instance_id == instance_id,
        LeaveProof.employee_id == employee_id, LeaveProof.active).with_for_update())
    if current is not None:
        current.active = False
        await db.flush()
