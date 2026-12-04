"""Compare one day's imported punches to an external snapshot without writing attendance."""
from dataclasses import asdict, dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.api.auth import ApiError
from app.api.deps import NotFound
from app.models.attendance import PunchRecord
from app.models.system import Employee
from app.core.attendance_timezones import AttendanceTimezoneError
from app.models.punch_source_time import PunchSourceTimeVersion
from app.services.punch_source_time import latest_source_time
from app.services.punch_time import load_group_timezones, normalize_punch_time
from app.services.attendance_import import ImportResult, parse_date, parse_time_minute

MAX_ROWS = 20_000
DETAIL_LIMIT = 1_000


def _invalid(index, detail):
    return ApiError('RECONCILIATION_INVALID_ROW', f'外部清单第 {index} 行{detail}，请修正后重新对账。', 422)


@dataclass(frozen=True)
class PunchValues:
    employee_no: str
    punch_minute: int
    punch_type: str
    occurred_at: datetime | None = None
    source_time_raw: str | None = field(default=None, compare=False)
    local_timezone: str | None = field(default=None, compare=False)


def _external_records(records, day, employee_ids, local, policies, latest, groups):
    result = ImportResult(batch_no='reconciliation')
    values = {}
    for index, row in enumerate(records, start=1):
        identity = row.get('external_id')
        employee_no = row.get('employee_no')
        kind = row.get('punch_type')
        if kind in (None, ''):
            kind = 'punch_in'
        minute = row.get('punch_minute')
        if not (isinstance(kind, str) and kind.strip() in ('punch_in', 'punch_out')):
            raise _invalid(index, '的打卡类型须为 punch_in 或 punch_out')
        if parse_date(row.get('work_date'), 'work_date', index, result) != day:
            raise _invalid(index, '的考勤日期与选择的日期不一致')
        identity = identity.strip()
        employee_no = employee_no.strip()
        raw = row.get('source_time')
        basis = None
        if raw not in (None, ''):
            history = groups.get(employee_ids[employee_no], ())
            found = local.get(identity)
            saved = found[0] if found and found[1] == employee_no else None
            if saved and saved.occurred_at is not None:
                policy = policies.get(saved.source_time_policy_id)
                group = next((entry for entry in history if entry.id == saved.group_timezone_history_id), None)
            else:
                policy = latest
                group = history[0] if history else None
            if policy is None or group is None:
                raise _invalid(index, '缺少打卡来源的时间设置或员工的分组时区')
            try:
                basis = normalize_punch_time(work_date=day, source_time=raw, policy=policy, group_timezone=group)
            except AttendanceTimezoneError as exc:
                raise _invalid(index, f'的打卡时间需要核对。{exc}') from exc
            minute = basis.punch_minute
        else:
            if type(minute) is bool:
                raise _invalid(index, '的打卡时间不正确')
            minute = parse_time_minute(minute, 'punch_minute', index, result)
            if minute is None or not 0 <= minute <= 2880:
                raise _invalid(index, '的打卡时间不正确')
        value = PunchValues(employee_no, minute, kind.strip(), basis.occurred_at if basis else None,
                            raw if basis else None, basis.local_timezone if basis else None)
        if identity in values and values[identity] != value:
            raise _invalid(index, '与外部清单中同一记录标识的内容不同')
        values[identity] = value
    return values


async def _local_records(db, access, day, source, external_ids):
    replacement = aliased(PunchRecord)
    query = (select(PunchRecord, Employee.employee_no, replacement).select_from(PunchRecord)
             .join(Employee, Employee.id == PunchRecord.employee_id)
             .outerjoin(replacement, (replacement.id == PunchRecord.replacement_punch_id)
                        & (replacement.employee_id == PunchRecord.employee_id)
                        & (replacement.work_date == PunchRecord.work_date)
                        & replacement.effective())
             .where(PunchRecord.work_date == day, PunchRecord.source_system == source, access.predicate(),
                    PunchRecord.effective() | PunchRecord.external_id.in_(external_ids)))
    rows = (await db.execute(query.order_by(PunchRecord.id).limit(MAX_ROWS + 1))).all()
    if len(rows) > MAX_ROWS:
        raise ApiError('RECONCILIATION_TOO_MANY_ROWS', '本次本地记录超过 20000 条，请按一个来源核对。', 422)
    return rows


async def local_report(db, access, day, source):
    query = select(PunchRecord.source_system, func.count(PunchRecord.id),
                   func.count(PunchRecord.id).filter(PunchRecord.manually_corrected.is_(True))
                   ).join(Employee, Employee.id == PunchRecord.employee_id).where(
                       PunchRecord.work_date == day, PunchRecord.effective(), access.predicate())
    if source is not None:
        query = query.where(PunchRecord.source_system == source)
    rows = (await db.execute(query.group_by(PunchRecord.source_system).order_by(PunchRecord.source_system))).all()
    return dict(work_date=day.isoformat(), source_system=source,
                source_systems=[name for name, _, _ in rows if name != 'makeup_approval'],
                local_rows=sum(count for _, count, _ in rows),
                manually_corrected_rows=sum(corrected for _, _, corrected in rows),
                external_rows=None, matched_rows=None, missing_in_local=None, missing_in_external=None,
                changed_rows=None, has_difference=None, resolution='manual_review', status='waiting_external',
                note='目前只有本地记录。请提供同一天、同来源及本人负责人员的完整外部清单后核对差异。')


def _punch_values(value):
    if value is None:
        return None
    return {key: item for key, item in asdict(value).items() if item is not None}


async def compare_report(db, access, day, source, records):
    wanted = set()
    identities = set()
    for index, row in enumerate(records, 1):
        number = row.get('employee_no')
        identity = row.get('external_id')
        if not isinstance(number, str) or not 1 <= len(number.strip()) <= 32:
            raise _invalid(index, '的工号为空或格式不正确')
        if not isinstance(identity, str) or not 1 <= len(identity.strip()) <= 128:
            raise _invalid(index, '的记录标识为空或超出长度')
        wanted.add(number.strip())
        identities.add(identity.strip())
    employee_ids = dict((await db.execute(select(Employee.employee_no, Employee.id).where(
        Employee.employee_no.in_(wanted), access.predicate()))).all()) if wanted else {}
    if wanted != employee_ids.keys():
        raise NotFound('外部清单含无法核对的工号或超出当前负责范围，请按同一天及本人负责人员分开核对。')
    loaded = await _local_records(db, access, day, source, identities)
    local = {row.external_id: (row, employee_no, replacement) for row, employee_no, replacement in loaded}
    policies, groups, latest = {}, {}, None
    if any(row.get('source_time') not in (None, '') for row in records):
        groups = await load_group_timezones(db, employee_ids.values(), day)
        latest = await latest_source_time(db, source)
        used_ids = {row.source_time_policy_id for row, _, _ in loaded if row.source_time_policy_id}
        if used_ids:
            versions = await db.scalars(select(PunchSourceTimeVersion).where(
                PunchSourceTimeVersion.source_system == source, PunchSourceTimeVersion.id.in_(used_ids)))
            policies = {version.id: version for version in versions}
    external = _external_records(records, day, employee_ids, local, policies, latest, groups)
    details = []
    counts = dict(matched=0, missing_in_local=0, missing_in_external=0, changed=0)
    for identity in sorted(external.keys() | local.keys()):
        expected = external.get(identity)
        found = local.get(identity)
        actual = None
        protected = False
        if found:
            original, employee_no, replacement = found
            protected = original.manually_corrected or bool(original.replacement_punch_id or original.makeup_revocation)
            current = replacement if original.replacement_punch_id else original
            if current and not original.makeup_revocation:
                actual = PunchValues(employee_no, current.punch_minute, current.punch_type, current.occurred_at,
                                     current.source_time_raw, current.local_timezone)
        if found is None:
            category = 'missing_in_local'
        elif expected is None:
            category = 'missing_in_external'
        elif actual != expected:
            category = 'changed'
        else:
            counts['matched'] += 1
            continue
        counts[category] += 1
        if len(details) < DETAIL_LIMIT:
            details.append(dict(external_id=identity, kind=category, external=_punch_values(expected),
                                local=_punch_values(actual), manually_corrected=protected))
    has_difference = any(counts[key] for key in ('missing_in_local', 'missing_in_external', 'changed'))
    return dict(work_date=day.isoformat(), source_system=source, local_rows=len(local), external_rows=len(external),
                duplicate_external_rows=len(records) - len(external), matched_rows=counts['matched'],
                missing_in_local=counts['missing_in_local'], missing_in_external=counts['missing_in_external'],
                changed_rows=counts['changed'], has_difference=has_difference, details=details,
                details_truncated=len(details) < sum(counts.values()) - counts['matched'],
                status='compared', resolution='manual_review',
                note='差异请考勤管理员核对原清单与系统记录后处理。此处只比较，不写入或替换打卡。')
