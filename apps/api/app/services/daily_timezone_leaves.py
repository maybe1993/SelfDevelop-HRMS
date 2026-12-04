"""普通时区日报的批准请假来源；只核对，不写申请、额度或审批。"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import or_, select

from app.core.attendance_timezones import AttendanceTimezoneError, local_to_utc
from app.models.approval import ApprovalBusinessEffect, FlowInstance
from app.models.attendance import LeaveRecord
from app.services.leave_work_minutes import LeaveInterval, leave_intervals_on_axis, union_intervals, work_intervals


POLICY = 'daily-timezone-leave-v1'


@dataclass(frozen=True)
class LeaveSources:
    records: dict
    effects: dict
    instances: dict
    owned_instances: dict


async def load(db, ids, first, last):
    if not ids:
        return LeaveSources({}, {}, {}, {})
    after = last + timedelta(days=1)
    rows = (await db.scalars(select(LeaveRecord).where(LeaveRecord.employee_id.in_(ids),
        LeaveRecord.start_date <= after, LeaveRecord.end_date >= first)
        .execution_options(populate_existing=True))).all()
    effects = (await db.scalars(select(ApprovalBusinessEffect).where(
        ApprovalBusinessEffect.leave_record_id.in_([row.id for row in rows]))
        .execution_options(populate_existing=True))).all() if rows else []
    refs = {row.approval_instance_id for row in rows if row.approval_instance_id is not None}
    text_ids = [str(eid) for eid in ids]
    instances = (await db.scalars(select(FlowInstance).where(FlowInstance.business_type == 'leave',
        FlowInstance.status == 'approved', or_(FlowInstance.id.in_(refs),
            FlowInstance.form_snapshot['_request']['owner_employee_id'].as_string().in_(text_ids),
            FlowInstance.form_snapshot['applicant_employee_id'].as_string().in_(text_ids)))
        .execution_options(populate_existing=True))).all()
    grouped, owned = {}, {}
    for row in rows:
        grouped.setdefault(row.employee_id, []).append(row)
    from app.services.public_outing_preview import rough
    selected = set(ids)
    for instance in instances:
        form = instance.form_snapshot if isinstance(instance.form_snapshot, dict) else {}
        meta = form.get('_request') if isinstance(form.get('_request'), dict) else {}
        for owner in {value for value in (meta.get('owner_employee_id'), form.get('applicant_employee_id'))
                      if type(value) is int and value in selected}:
            owned.setdefault(owner, []).append((instance, rough(form)))
    return LeaveSources(grouped, {item.leave_record_id: item for item in effects},
                        {item.id: item for item in instances}, owned)


def _relevant_instances(bundle, eid, day):
    out = []
    for instance, span in bundle.owned_instances.get(eid, ()):
        if span is None or span[0] <= day + timedelta(days=1) and span[1] >= day:
            out.append(instance)
    return out


def source_token(bundle, eid, day):
    effects = bundle.effects
    relevant = [row for row in bundle.records.get(eid, ())
                if row.start_date <= day + timedelta(days=1) and row.end_date >= day]
    instances = _relevant_instances(bundle, eid, day)
    if not relevant and not instances:
        return None
    return [POLICY,
        sorted([[row.id, row.status, row.approval_instance_id, row.leave_type, str(row.start_date),
            str(row.end_date), row.start_minute, row.end_minute, str(row.leave_days), row.reason]
            for row in relevant]),
        sorted([[row.id, effects[row.id].instance_id, effects[row.id].source_id,
                 effects[row.id].payload_hash] for row in relevant if row.id in effects]),
        sorted([[inst.id, inst.status, inst.business_id, inst.idempotency_key, inst.form_snapshot]
                for inst in instances], key=lambda item: item[0])]


@dataclass(frozen=True)
class VerifiedLeaveDay:
    wall_intervals: tuple
    utc_intervals: tuple
    wall_minutes: int
    expected_bounds: tuple | None
    source_basis: dict | None


def for_day(bundle, eid, day, shift, local_timezone):
    """先核对批准凭据，再转换相关净工作段；不借用原批准状态猜时间。"""
    from app.services.public_outing_preview import verify_leave
    from app.services.overtime_intervals import subtract
    from app.services.daily_time_intervals import merge
    effects, instances = bundle.effects, bundle.instances
    relevant = bundle.records.get(eid, ())
    handled = {row.approval_instance_id for row in relevant}
    if any(inst.id not in handled for inst in _relevant_instances(bundle, eid, day)):
        raise AttendanceTimezoneError('已批准请假缺少对应记录，请由考勤管理员核对原申请。')
    work = work_intervals(shift)
    accepted, references = [], []
    for row in relevant:
        if row.status == 'cancelled' or row.status != 'approved' and row.approval_instance_id not in instances:
            continue
        raw = list(leave_intervals_on_axis(day, [LeaveInterval(row.start_date, row.end_date,
                                                           row.start_minute, row.end_minute)]))
        clipped = [(max(a, x), min(b, y)) for a, b in work for x, y in raw if max(a, x) < min(b, y)]
        if not clipped:
            continue
        if row.status != 'approved':
            if row.approval_instance_id in instances:
                raise AttendanceTimezoneError('请假记录与批准状态不一致，请由考勤管理员核对。')
            continue
        try:
            verify_leave(row, effects.get(row.id), instances.get(row.approval_instance_id))
        except (ValueError, TypeError, KeyError, AttributeError):
            raise AttendanceTimezoneError('请假的原申请、批准记录和生效凭据无法对应，请由考勤管理员核对。') from None
        accepted.extend(clipped)
        references.append(dict(leave_record_id=row.id, instance_id=row.approval_instance_id,
            source_id=effects[row.id].source_id, payload_hash=effects[row.id].payload_hash))
    accepted = union_intervals(accepted)
    anchor = datetime.combine(day, time())
    actual = merge((local_to_utc(anchor + timedelta(minutes=a), local_timezone),
                    local_to_utc(anchor + timedelta(minutes=b), local_timezone)) for a, b in accepted)
    remaining = subtract(work, accepted)
    expected = (remaining[0][0], remaining[-1][1]) if remaining else None
    token = source_token(bundle, eid, day)
    from app.services.rule_versions import digest
    proof = dict(policy=POLICY, digest=digest(token), records=references) if token is not None else None
    return VerifiedLeaveDay(tuple(accepted), tuple(actual), sum(b - a for a, b in accepted), expected, proof)
