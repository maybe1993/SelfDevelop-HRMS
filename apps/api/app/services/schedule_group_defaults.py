"""Prepare explicit manual assignments from the stored scheduling-group defaults."""
import json
from datetime import timedelta

from sqlalchemy import select

from app.models.approval import FlowInstance
from app.models.attendance import AttendanceGroup, AttendanceShift, ShiftSchedule
from app.models.schedule_change import ScheduleChangeRequest
from app.models.system import Employee
from app.services import attendance_locks, schedule_changes
from app.services.employment_cutoffs import work_range
from app.services.rule_versions import digest
from app.services.schedule_assignments import AssignItem
from app.services.settings_access import visible_settings
from app.services.shift_definition import require_assignable

_SCOPE = {'employee': ('id', 3), 'position': ('position_id', 2), 'department': ('department_id', 1)}


def _configured_ids(value):
    try:
        ids = json.loads(value) if value is not None else []
    except (TypeError, json.JSONDecodeError):
        raise ValueError('排班分组的人员或班次资料格式有误，请先核对分组设置') from None
    if not isinstance(ids, list) or any(type(item) is not int or item < 1 for item in ids):
        raise ValueError('排班分组的人员或班次资料格式有误，请先核对分组设置')
    return set(ids)


def group_scope(group):
    if group.scope_type not in _SCOPE or group.scope_relation not in ('or', 'and'):
        raise ValueError('排班分组适用范围无法核对，请先检查分组设置')
    return _configured_ids(group.scope_values), _configured_ids(group.position_ids)


def group_rank(group, person, scope):
    values, positions = scope
    if not values:
        return 0
    attribute, rank = _SCOPE[group.scope_type]
    member = getattr(person, attribute) in values
    in_position = person.position_id in positions
    if positions and group.scope_relation == 'and' and not (member and in_position):
        return 0
    return max(rank if member else 0, 2 if in_position else 0)


def _default(person, groups, visible_ids, shifts):
    matched = [(rank, group) for group, scope in groups if (rank := group_rank(group, person, scope))]
    if not matched:
        return None, None, '请在排班分组中明确设置这名员工的适用范围'
    priority = max(rank for rank, _ in matched)
    best = [row for rank, row in matched if rank == priority]
    if len(best) != 1:
        return None, None, '同一优先级有多个适用分组，请核对分组，或手动选择班次'
    group = best[0]
    if group.id not in visible_ids:
        return None, None, '适用分组暂无法查看，请联系有权限的考勤管理员核对'
    shift = shifts.get(group.default_shift_id)
    if not shift:
        return group, None, '该分组尚未选择可用的默认班次'
    allowed = _configured_ids(group.shift_ids)
    if allowed and shift.id not in allowed:
        return group, None, '默认班次不在该分组的可用班次内'
    try:
        require_assignable([shift])
    except ValueError:
        return group, None, '该分组的默认班次已停用或尚不能安排，请先核对班次'
    return group, shift, None


async def preview(db, principal, ids, start, end):
    people = {row.id: row for row in (await db.scalars(select(Employee).where(Employee.id.in_(ids))
              .execution_options(populate_existing=True))).all()}
    if set(people) != set(ids):
        raise ValueError('有员工不存在或已无法核对，请重新选择人员')
    all_groups = (await db.scalars(select(AttendanceGroup).where(AttendanceGroup.status == 'active')
                  .execution_options(populate_existing=True))).all()
    groups = [(group, group_scope(group)) for group in all_groups]
    visible_ids = {row.id for row in await visible_settings(db, principal, all_groups)}
    shift_ids = {group.default_shift_id for group in all_groups if group.default_shift_id is not None}
    shifts = {row.id: row for row in (await db.scalars(select(AttendanceShift).where(AttendanceShift.id.in_(shift_ids)))).all()}
    existing = set((await db.execute(select(ShiftSchedule.employee_id, ShiftSchedule.work_date).where(
        ShiftSchedule.employee_id.in_(ids), ShiftSchedule.work_date.between(start, end)))).all())
    pending = set((await db.execute(select(ScheduleChangeRequest.employee_id, ScheduleChangeRequest.work_date)
                  .join(FlowInstance, FlowInstance.id == ScheduleChangeRequest.instance_id).where(
                      ScheduleChangeRequest.employee_id.in_(ids), ScheduleChangeRequest.work_date.between(start, end),
                      FlowInstance.status == 'pending', ScheduleChangeRequest.applied.is_(False)))).all())
    versions = await schedule_changes.active_versions(db, start, end)
    locks = [(set(row.employee_ids), row.start_date, row.end_date) for row, _ in await attendance_locks.active(db)
             if start <= row.end_date and end >= row.start_date and set(row.employee_ids).intersection(ids)]
    dates = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    proposals = []
    rows = []
    sources = []
    for employee_id in sorted(ids):
        person = people[employee_id]
        first, last = work_range(person, start, end)
        group, shift, issue = _default(person, groups, visible_ids, shifts)
        candidates = []
        statuses = []
        for day in dates:
            key = (employee_id, day)
            scheduled = key in existing
            locked = any(employee_id in owners and begin <= day <= finish for owners, begin, finish in locks)
            in_approval = key in pending
            approval_required = scheduled and schedule_changes.matching_version(versions, *key) is not None
            employed = first <= day <= last
            if scheduled or locked or in_approval or not employed:
                statuses.append(dict(date=day.isoformat(), scheduled=scheduled, locked=locked,
                                     pending_approval=in_approval, approval_required=approval_required,
                                     outside_employment=not employed))
            else:
                candidates.append(day)
        if shift:
            proposals.extend(AssignItem(employee_id=employee_id, work_date=day, shift_id=shift.id) for day in candidates)
            sources.append([group.id, str(group.updated_at), shift.id, str(shift.updated_at), person.department_id, person.position_id])
        rows.append(dict(employee_id=employee_id, employee_name=person.name,
            group_name=group.name if group else None, shift_name=shift.name if shift else None,
            dates=[day.isoformat() for day in candidates], statuses=statuses, issue=issue if candidates else None))
    report = dict(rows=rows, count=len(proposals), can_confirm=bool(proposals) and not any(row['issue'] for row in rows))
    report['digest'] = digest([start.isoformat(), end.isoformat(), report, sources,
                               [item.model_dump(mode='json') for item in proposals]])
    return report, proposals
