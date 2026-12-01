"""转正与调动按上海生效日办理；服务不提交，调用方统一提交或回撤。"""
import hashlib
import hmac
import json
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from app.core.config import get_settings
from app.core.employment_dates import SHANGHAI, employment_day
from app.models.approval import FlowInstance
from app.models.personnel_effect import PersonnelApprovalEffect
from app.models.system import Department, Employee, Position, User
from app.services.approval_completion import CompletionError
from app.services.hr_lifecycle import InvalidTransition, can_transition
from app.services.personnel_changes import record_change
from app.services.request_contract import RESERVED, normalize_detail, payload_hash

KINDS = {'regular': 'confirm', 'transfer': 'transfer', 'resign': 'resign'}
OPEN = ('pending', 'needs_review')


def shanghai_today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date()


def _signature(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return hmac.new(get_settings().SECRET_KEY.encode(), b'personnel-approval-v1:' + raw,
                    hashlib.sha256).hexdigest()


def _state(emp):
    return {key: (getattr(emp, key).isoformat() if getattr(emp, key) is not None else None)
            if key in ('hire_date', 'leave_date') else getattr(emp, key)
            for key in ('status', 'department_id', 'position_id', 'hire_date', 'leave_date')}


def _detail(inst):
    form = inst.form_snapshot or {}
    detail = normalize_detail(inst.business_type,
        {k: v for k, v in form.items() if k not in RESERVED and not k.startswith('_')})
    return detail, payload_hash(inst.business_type, form.get('title'), detail, form.get('applicant_employee_id'))


def _effect_day(kind, detail):
    if kind == 'resign':
        return date.fromisoformat(detail['last_work_date']) + timedelta(days=1)
    return date.fromisoformat(detail['effective_date'])


def _record_departure_dates(emp, detail):
    work_end = date.fromisoformat(detail['last_work_date'])
    emp.leave_date = datetime.combine(work_end, time.min, SHANGHAI)
    emp.last_pay_date = date.fromisoformat(detail['last_pay_date'])


def _dates_match(emp, proof):
    return (emp.leave_date is not None and employment_day(emp.leave_date).isoformat() == proof['last_work_date']
            and emp.last_pay_date is not None and emp.last_pay_date.isoformat() == proof['last_pay_date'])


async def cancel_departure_dates(db, row):
    if row.business_type != 'resign':
        return
    emp = await _employee(db, row.employee_id)
    proof = row.source_snapshot
    if row.status == 'needs_review' and emp and emp.leave_date is None and emp.last_pay_date is None:
        return
    if not emp or not _dates_match(emp, proof):
        raise CompletionError('员工的离职日期已发生变化，请 HR 核对原安排。')
    if min(emp.last_pay_date, employment_day(emp.leave_date)) < shanghai_today():
        raise CompletionError('这项安排已经开始执行，请 HR 核对已办理的考勤、工资和账号记录。')
    emp.leave_date = None
    emp.last_pay_date = None


async def _employee(db, employee_id):
    return await db.scalar(select(Employee).where(Employee.id == employee_id)
        .with_for_update().execution_options(populate_existing=True))


async def _targets(db, detail, emp):
    if 'department_id' not in detail:
        return emp.department_id, emp.position_id
    dept = await db.scalar(select(Department).where(Department.id == detail['department_id'])
        .with_for_update().execution_options(populate_existing=True))
    if dept is None or dept.status != 'active':
        raise CompletionError('目标部门已停用或不存在，请重新选择后提交审批')
    position_id = detail.get('position_id') if detail.get('position_id') is not None else emp.position_id
    if position_id is not None:
        pos = await db.scalar(select(Position).where(Position.id == position_id)
            .with_for_update().execution_options(populate_existing=True))
        if pos is None or pos.status != 'active' or pos.department_id not in (None, dept.id):
            raise CompletionError('岗位已停用或不属于目标部门，请重新选择后提交审批')
    if (dept.id, position_id) == (emp.department_id, emp.position_id):
        raise CompletionError('目标部门和岗位与当前相同，请核对后再提交调动申请')
    return dept.id, position_id


async def capture(db, inst):
    """提交、重提均重新取真实员工及原状态，不接收客户端提供的处理依据。"""
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    form = inst.form_snapshot or {}
    owner = form.get('applicant_employee_id')
    user = await db.get(User, inst.applicant_id, populate_existing=True)
    emp = await _employee(db, owner)
    if user is None or user.status != 'active' or user.employee_id != owner or emp is None:
        raise CompletionError('申请人关联的员工信息已变化，请联系HR核对后重新提交')
    if not can_transition(emp.status, KINDS[inst.business_type]):
        raise CompletionError('当前员工状态不能办理这项人事变更，请联系HR核对')
    detail, digest = _detail(inst)
    effective = _effect_day(inst.business_type, detail)
    if inst.business_type == 'resign':
        effective = min(date.fromisoformat(detail[k]) for k in ('last_work_date', 'last_pay_date'))
        if emp.leave_date or emp.last_pay_date:
            raise CompletionError('员工已有离职安排，请 HR 核对原安排后再提交。')
    hire = emp.hire_date
    if hire is not None:
        hired = employment_day(hire)
        if effective < hired:
            raise CompletionError('生效日期不能早于本次入职日期，请核对后再提交')
    target_dept, target_pos = await _targets(db, detail, emp)
    proof = dict(version=1, instance_id=inst.id, applicant_id=inst.applicant_id,
        employee_id=emp.id, business_type=inst.business_type, payload_hash=digest,
        employee_state=_state(emp), target_department_id=target_dept, target_position_id=target_pos)
    if inst.business_type == 'resign':
        proof.update(last_work_date=detail['last_work_date'], last_pay_date=detail['last_pay_date'])
    names = {}
    if inst.business_type == 'transfer':
        dept = await db.get(Department, target_dept)
        pos = await db.get(Position, target_pos) if target_pos is not None else None
        names = {'target_department_name': dept.name, 'target_position_name': pos.name if pos else None}
        proof.update(names)
    proof['signature'] = _signature(proof)
    inst.form_snapshot = {**form, **names, '_personnel': proof}


def _checked_proof(inst):
    if inst is None or inst.business_type not in KINDS:
        raise CompletionError('原人事审批不存在或类型已改变，请HR核对')
    form = inst.form_snapshot or {}
    proof = form.get('_personnel')
    if not isinstance(proof, dict) or not isinstance(proof.get('signature'), str):
        raise CompletionError('这张旧申请尚未核对人事变更信息，请重新选择生效日期、部门和岗位后提交审批')
    raw = {k: v for k, v in proof.items() if k != 'signature'}
    detail, digest = _detail(inst)
    if (proof.get('version') != 1 or proof.get('instance_id') != inst.id
            or proof.get('applicant_id') != inst.applicant_id
            or proof.get('employee_id') != form.get('applicant_employee_id')
            or proof.get('business_type') != inst.business_type or proof.get('payload_hash') != digest
            or any(form.get(key) != proof.get(key) for key in ('target_department_name', 'target_position_name'))
            or not hmac.compare_digest(proof['signature'], _signature(raw))):
        raise CompletionError('原申请的生效日期或部门、岗位信息已变化，请修改后重新审批')
    return proof, detail, digest


def _matches(row, proof, detail, digest):
    return (row.source_hash == digest and row.source_snapshot == proof
        and row.business_type == proof['business_type'] and row.employee_id == proof['employee_id']
        and row.effective_date == _effect_day(row.business_type, detail)
        and row.target_department_id == proof['target_department_id']
        and row.target_position_id == proof['target_position_id'])


async def _reason(db, inst, proof, emp, detail, *, scheduled=False):
    user = await db.get(User, inst.applicant_id, populate_existing=True)
    planned = scheduled and inst.business_type == 'resign'
    # 计薪日可先于工作日。已按本安排停用的账号不应阻止到期离职。
    pay_ended = planned and emp and _dates_match(emp, proof) and emp.last_pay_date < shanghai_today()
    if user is None or (user.status != 'active' and not pay_ended) or user.employee_id != proof['employee_id']:
        return '申请人的账号或员工关联已变化，请HR核对；如需办理，请取消原安排后重新审批。'
    current = _state(emp) if emp is not None else None
    if planned and current and _dates_match(emp, proof):
        current['leave_date'] = proof['employee_state']['leave_date']
    if current != proof['employee_state'] or (planned and not _dates_match(emp, proof)):
        return '员工状态、入职日期或原部门、岗位已变化，请HR核对；如需办理，请取消原安排后重新审批。'
    try:
        dept, pos = await _targets(db, detail, emp)
    except CompletionError as exc:
        return str(exc)
    if (dept, pos) != (proof['target_department_id'], proof['target_position_id']):
        return '原岗位或目标信息已变化，请HR取消原安排后重新审批。'
    return None


async def complete(db, inst):
    """最终批准同事务保存安排；到期当场办理，条件改变则留下待HR核对。"""
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    proof, detail, digest = _checked_proof(inst)
    existing = await db.scalar(select(PersonnelApprovalEffect).where(PersonnelApprovalEffect.instance_id == inst.id))
    if existing:
        if not _matches(existing, proof, detail, digest):
            raise CompletionError('该审批已有其他人事安排，不能覆盖，请HR核对')
        return existing
    emp = await _employee(db, proof['employee_id'])
    other = await db.scalar(select(PersonnelApprovalEffect.id).where(
        PersonnelApprovalEffect.employee_id == proof['employee_id'], PersonnelApprovalEffect.status.in_(OPEN)))
    if other is not None:
        raise CompletionError('该员工还有待生效或待核对的人事安排，请HR先取消原安排，再办理新的审批')
    row = PersonnelApprovalEffect(instance_id=inst.id, employee_id=proof['employee_id'],
        business_type=inst.business_type, effective_date=_effect_day(inst.business_type, detail),
        source_hash=digest, source_snapshot=proof, target_department_id=proof['target_department_id'],
        target_position_id=proof['target_position_id'], status='pending',
        message='审批已通过，等待生效日期；到期时系统将核对并办理。')
    db.add(row)
    await db.flush()
    reason = await _reason(db, inst, proof, emp, detail)
    if reason:
        row.status, row.message = 'needs_review', reason
    else:
        if row.business_type == 'resign':
            _record_departure_dates(emp, detail)
            row.message = '离职安排已批准，最后工作日之后停止考勤，最后计薪日之后停用账号。'
        if row.effective_date <= shanghai_today():
            await _apply(db, row, inst, emp, detail)
    return row


async def _apply(db, row, inst, emp, detail):
    if row.status != 'pending':
        return row
    try:
        event = await record_change(db, emp, KINDS[row.business_type], effective_date=(date.fromisoformat(detail['last_work_date']) if row.business_type == 'resign' else row.effective_date),
            department_id=row.target_department_id if row.business_type == 'transfer' else None,
            position_id=row.target_position_id if row.business_type == 'transfer' else None,
            reason=detail.get('note'), approval_instance_id=inst.id)
    except InvalidTransition:
        row.status, row.message = 'needs_review', '员工状态已变化，请HR取消原安排后重新审批。'
        return row
    row.status, row.message = 'applied', '已按审批确认的生效日期完成人事变更。'
    row.applied_event_id, row.applied_at = event.id, datetime.now(timezone.utc)
    await db.flush()
    return row


async def apply_effect(db, effect_id):
    """人工及自动共用；按统一来源闸、审批、员工顺序，原记录只生效一次。"""
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    found = await db.get(PersonnelApprovalEffect, effect_id)
    if found is None:
        raise CompletionError('人事安排不存在')
    inst = await db.scalar(select(FlowInstance).where(FlowInstance.id == found.instance_id)
        .with_for_update().execution_options(populate_existing=True))
    row = await db.scalar(select(PersonnelApprovalEffect).where(PersonnelApprovalEffect.id == effect_id)
        .with_for_update().execution_options(populate_existing=True))
    if row.status != 'pending' or row.effective_date > shanghai_today():
        return row
    emp = await _employee(db, row.employee_id)
    try:
        proof, detail, digest = _checked_proof(inst)
        if inst.status != 'approved' or not _matches(row, proof, detail, digest):
            raise CompletionError('原审批内容或人事安排不一致，请HR核对并重新审批。')
        reason = await _reason(db, inst, proof, emp, detail, scheduled=True)
    except (CompletionError, ValueError, TypeError, KeyError):
        reason = '原审批的生效信息无法核对，请HR取消原安排后重新审批。'
    if reason:
        row.status, row.message = 'needs_review', reason
        await db.flush()
        return row
    return await _apply(db, row, inst, emp, detail)


async def run_due(db, *, limit=100):
    """后台入口：上海日期到期即补办；调用方在成功后commit，失败rollback。

    每批最多1000条，单人条件改变只记needs_review，不阻断同批其他员工。
    真正数据库/运行故障继续抛出，不能伪装整批成功；下次会重新取未办理安排。
    """
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('每批办理人数应为1至1000')
    from app.services.direct_departure import apply_due_direct_departures
    direct = await apply_due_direct_departures(db, shanghai_today(), limit)
    due = (PersonnelApprovalEffect.status == 'pending',
           PersonnelApprovalEffect.effective_date <= shanghai_today())
    pending = await db.scalar(select(PersonnelApprovalEffect.id).where(*due).limit(1))
    if pending is None:
        return {'examined': direct, 'applied': direct, 'needs_review': 0}
    from app.services.attendance_freshness import lock_sources
    await lock_sources(db)
    ids = list((await db.scalars(select(PersonnelApprovalEffect.id).where(
        PersonnelApprovalEffect.status == 'pending', PersonnelApprovalEffect.effective_date <= shanghai_today())
        .order_by(PersonnelApprovalEffect.effective_date, PersonnelApprovalEffect.id).limit(limit))).all())
    result = {'examined': direct, 'applied': direct, 'needs_review': 0}
    for effect_id in ids:
        row = await apply_effect(db, effect_id)
        result['examined'] += 1
        if row.status in result:
            result[row.status] += 1
    return result


def view(row):
    return dict(id=row.id, instance_id=row.instance_id, employee_id=row.employee_id,
        business_type=row.business_type, effective_date=row.effective_date.isoformat(), status=row.status,
        last_work_date=row.source_snapshot.get('last_work_date'), last_pay_date=row.source_snapshot.get('last_pay_date'),
        target_department_id=row.target_department_id, target_position_id=row.target_position_id,
        message=row.message, applied_at=row.applied_at.isoformat() if row.applied_at else None,
        cancellation_reason=row.cancellation_reason)
