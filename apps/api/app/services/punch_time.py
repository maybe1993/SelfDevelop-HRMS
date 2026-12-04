"""在明确的排班归属日上解释来源时间，并保留实际时刻。"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import re

from sqlalchemy import select, text

from app.core.attendance_timezones import AttendanceTimezoneError, aware_to_utc, local_to_utc, parse_timezone
from app.models.group_timezone_history import AttendanceGroupTimezoneHistory
from app.models.punch_source_time import PunchSourceTimeVersion
from app.services.attendance_import import ImportResult, parse_time_minute
from app.services.group_timezone_history import timezone_record_for_schedule


SOURCE_TIME = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?'
    r'(?:[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?'
)


@dataclass(frozen=True)
class GroupTimezone:
    id: int
    timezone: str


@dataclass(frozen=True)
class PunchTimeBasis:
    punch_minute: int
    occurred_at: datetime
    source_time_raw: str
    source_time_policy_id: int
    group_timezone_history_id: int
    source_utc_offset_minutes: int
    local_timezone: str

    def record_fields(self) -> dict:
        return dict(occurred_at=self.occurred_at, source_time_raw=self.source_time_raw,
                    source_time_policy_id=self.source_time_policy_id, group_timezone_history_id=self.group_timezone_history_id,
                    source_utc_offset_minutes=self.source_utc_offset_minutes, local_timezone=self.local_timezone)


def normalize_punch_time(*, work_date: date, source_time: str, policy: PunchSourceTimeVersion,
                         group_timezone: AttendanceGroupTimezoneHistory | GroupTimezone) -> PunchTimeBasis:
    if not isinstance(source_time, str) or len(source_time) > 64 or not SOURCE_TIME.fullmatch(source_time.strip()):
        raise AttendanceTimezoneError('请输入完整的原始打卡日期和时间；需要明确时差时请填写数值偏移。')
    local_zone = parse_timezone(group_timezone.timezone)
    try:
        wall = datetime.fromisoformat(source_time.strip())
        if policy.time_mode == 'explicit_offset':
            instant = aware_to_utc(wall)
        elif policy.time_mode == 'beijing':
            if wall.tzinfo is not None:
                raise AttendanceTimezoneError('这个来源配置为北京时间，请提供未附带时差的日期和时间。')
            instant = local_to_utc(wall, 'UTC+8')
        elif policy.time_mode == 'employee_local':
            if wall.tzinfo is None:
                instant = local_to_utc(wall, local_zone)
            else:
                instant = aware_to_utc(wall)
                if instant.astimezone(local_zone.tzinfo).replace(tzinfo=None) != wall.replace(tzinfo=None):
                    raise AttendanceTimezoneError('原始打卡时差和该班次的当地时间不一致，请核对原始记录。')
        else:
            raise AttendanceTimezoneError('打卡来源的时间设置无法核对，请由考勤管理员重新确认。')
        local = instant.astimezone(local_zone.tzinfo)
    except AttendanceTimezoneError:
        raise
    except (ValueError, OverflowError):
        raise AttendanceTimezoneError('原始打卡日期或时间无法换算，请核对原始记录。') from None

    local_days = (local.date() - work_date).days
    if local_days not in (0, 1):
        raise AttendanceTimezoneError('换算后的当地日期不在该排班日或次日，请核对所属班次。')
    if wall.tzinfo is not None:
        offset = wall.utcoffset()
    elif policy.time_mode == 'beijing':
        offset = parse_timezone('UTC+8').tzinfo.utcoffset(None)
    else:
        offset = local.utcoffset()
    if offset.total_seconds() % 60:
        raise AttendanceTimezoneError('原始记录的时差不是整分钟，请核对设备记录。')

    return PunchTimeBasis(
        punch_minute=local_days * 1440 + local.hour * 60 + local.minute,
        occurred_at=instant, source_time_raw=source_time, source_time_policy_id=policy.id,
        group_timezone_history_id=group_timezone.id, source_utc_offset_minutes=int(offset.total_seconds() // 60),
        local_timezone=group_timezone.timezone,
    )


async def load_group_timezones(db, employee_ids, latest_date: date | None):
    """批次内共用历史记录，避免按打卡行数重复查询。"""
    groups = defaultdict(list)
    if employee_ids and latest_date is not None:
        model = AttendanceGroupTimezoneHistory
        rows = await db.scalars(select(model).where(model.employee_id.in_(employee_ids),
                                                    model.effective_date <= latest_date)
                                 .order_by(model.employee_id, model.effective_date.desc()))
        for row in rows:
            groups[row.employee_id].append(row)
    return groups


async def load_effective_group_timezones(db, employee_days):
    """对这一段尚未核对的员工及排班日，各取一条生效记录或空值。"""
    if not employee_days:
        return {}
    employee_ids, work_dates = zip(*employee_days)
    # 按 (employee_id, effective_date) 索引向前取最近一条，只读实际换算所需的两列。
    query = text("""
        SELECT wanted.employee_id, wanted.work_date, effective.id, effective.timezone
        FROM unnest(CAST(:employee_ids AS integer[]), CAST(:work_dates AS date[]))
             AS wanted(employee_id, work_date)
        LEFT JOIN LATERAL (
            SELECT h.id, h.timezone
            FROM attendance_group_timezone_history AS h
            WHERE h.employee_id = wanted.employee_id AND h.effective_date <= wanted.work_date
            ORDER BY h.effective_date DESC
            LIMIT 1
        ) AS effective ON TRUE
    """)
    rows = await db.execute(query, {'employee_ids': list(employee_ids), 'work_dates': list(work_dates)})
    return {(row.employee_id, row.work_date): GroupTimezone(row.id, row.timezone) if row.id is not None else None
            for row in rows}


def _effective_group_timezone(group_timezones, employee_id, work_date):
    return next((entry for entry in group_timezones.get(employee_id, ()) if entry.effective_date <= work_date), None)


def group_timezone_revision(group_timezones, employee_id, work_date):
    row = _effective_group_timezone(group_timezones, employee_id, work_date)
    return row.id if row else None


def time_context_token(source_system, policy, versions) -> str:
    """识别同一来源和本批员工排班日各自采用的历史配置。"""
    groups = [[employee_id, str(work_date), version_id]
              for (employee_id, work_date), version_id in sorted(versions.items())]
    basis = [source_system, policy.id if policy else None, groups]
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


async def parsed_punch_time(db, *, employee_id: int, work_date: date, row: dict,
                            policy: PunchSourceTimeVersion | None, group_timezones=None) -> tuple[int, PunchTimeBasis | None]:
    if group_timezones is None:
        history = await timezone_record_for_schedule(db, employee_id, work_date)
    else:
        history = _effective_group_timezone(group_timezones, employee_id, work_date)
    return resolve_punch_time(work_date=work_date, row=row, policy=policy, history=history)


def resolve_punch_time(*, work_date: date, row: dict, policy: PunchSourceTimeVersion | None,
                       history: AttendanceGroupTimezoneHistory | GroupTimezone | None) -> tuple[int, PunchTimeBasis | None]:
    if policy is None:
        if history is not None or row.get('source_time') not in (None, ''):
            raise AttendanceTimezoneError('请先设置这个打卡来源的时间形式，再提供完整实际日期和时间。')
        minute = parse_time_minute(row.get('punch_minute'), 'punch_minute', 1, ImportResult(batch_no='punch-time'))
        if minute is None:
            raise AttendanceTimezoneError('打卡时间无法识别，请核对。')
        return minute, None
    if history is None:
        raise AttendanceTimezoneError('这位员工在该排班日还没有明确的分组时区，请先登记。')
    basis = normalize_punch_time(work_date=work_date, source_time=row.get('source_time'), policy=policy, group_timezone=history)
    return basis.punch_minute, basis


def punch_identity(employee_id, work_date, punch_minute, punch_type, occurred_at=None) -> tuple:
    """原来的四项摘要保持；有实际瞬间时用统一 UTC 比较。"""
    fields = (employee_id, work_date, punch_minute, punch_type)
    return fields if occurred_at is None else (*fields, occurred_at.astimezone(timezone.utc))
