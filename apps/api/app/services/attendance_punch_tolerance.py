"""按重算请求的人员和排班日期读取已启用的打卡宽限规则。"""
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.attendance_punch_tolerance import (
    AttendancePunchTolerance as Rule,
    AttendancePunchToleranceEmployee as Member,
)


@dataclass(frozen=True)
class PunchTolerance:
    id: int
    name: str
    late_tolerance: int
    early_tolerance: int


def _active_members(employee_ids, start, end):
    return select(Rule, Member.employee_id).join(Member).where(
        Member.employee_id.in_(employee_ids), Rule.status == 'active',
        Rule.start_date <= end, Rule.end_date >= start,
    )


async def has_active_overlap(db: AsyncSession, employee_ids: Iterable[int], start: date, end: date) -> bool:
    return await db.scalar(_active_members(employee_ids, start, end).with_only_columns(Rule.id).limit(1)) is not None


async def load_active_tolerances(
    db: AsyncSession, employee_ids: Iterable[int], start: date, end: date,
) -> dict[tuple[int, date], PunchTolerance]:
    ids = set(employee_ids)
    if not ids or end < start:
        return {}
    result = {}
    for rule, employee_id in await db.execute(_active_members(ids, start, end)):
        selected = PunchTolerance(rule.id, rule.name, rule.late_tolerance, rule.early_tolerance)
        first = max(start, rule.start_date).toordinal()
        last = min(end, rule.end_date).toordinal()
        for ordinal in range(first, last + 1):
            key = (employee_id, date.fromordinal(ordinal))
            if key in result:
                from app.services.attendance_freshness import AttendanceInputError

                raise AttendanceInputError('同一员工同一排班日有多条已启用的打卡宽限规则，请由考勤管理员核对。')
            result[key] = selected
    return result
