"""时区加班上限在一个绝对时间轴合并，区间始终保留原归属日。"""
from datetime import date, datetime, time

from app.core.attendance_timezones import aware_to_utc, local_to_utc, parse_timezone
from app.services import overtime_duration, overtime_timezone
from app.services.daily_time_intervals import history_token
from app.services.overtime_intervals import merge, subtract


MINUTE = 60_000_000
POLICIES = {overtime_timezone.POLICY, overtime_timezone.APPROVAL_POLICY}


def point(value):
    value = aware_to_utc(value)
    return ((value.toordinal() * 1440 + value.hour * 60 + value.minute) * MINUTE
            + value.second * 1_000_000 + value.microsecond)


def minutes(spans):
    return sum(end - start for start, end in merge(spans)) // MINUTE


def intersect(left, right):
    return merge((max(a, c), min(b, d)) for a, b in left for c, d in right if max(a, c) < min(b, d))


def _utc_spans(basis, field):
    values = basis.get(field)
    if not isinstance(values, list):
        raise ValueError('日报缺少可核对的实际区间，无法合并去重，请先重算。')
    spans = []
    try:
        for start, end in values:
            a, b = point(datetime.fromisoformat(start)), point(datetime.fromisoformat(end))
            if b <= a:
                raise ValueError()
            spans.append((a, b))
    except (ValueError, TypeError, OverflowError):
        raise ValueError('日报实际区间的开始或结束时刻无法核对。') from None
    return merge(spans)


class EmployeeClock:
    def __init__(self, histories, *, timed):
        self.histories = histories
        self.timed = timed
        self.scale = MINUTE if timed else 1

    def today(self, day, instant):
        history = self.histories.get(day)
        return instant.astimezone(parse_timezone(history.timezone).tzinfo).date() if history else instant.date()

    def cutoff(self, instant):
        return point(instant) if self.timed else instant.toordinal() * 1440 + instant.hour * 60 + instant.minute

    def wall(self, owner, spans):
        if not spans or not self.timed:
            return spans
        history = self.histories.get(owner)
        if history is None:
            raise ValueError('归属日没有可核对的排班时区，旧时段不能与实际打卡区间合并。')
        zone = parse_timezone(history.timezone)
        converted = []
        for start, end in spans:
            pair = []
            for bound in (start, end):
                local_day, clock_minute = divmod(bound, 1440)
                wall = datetime.combine(date.fromordinal(local_day), time(clock_minute // 60, clock_minute % 60))
                pair.append(point(local_to_utc(wall, zone)))
            if pair[1] <= pair[0]:
                raise ValueError('实际加班区间结束时间须晚于开始时间。')
            converted.append(pair)
        return merge(converted)

    def daily(self, day, basis, snapshot, approved_refs):
        history = self.histories.get(day)
        if (history is None or basis.get('group_timezone_history_id') != history.id
                or basis.get('local_timezone') != history.timezone
                or basis.get('timezone_history') != history_token(history)):
            raise ValueError('日报采用的时区与已确认的排班日时区不一致，请先重算。')
        if basis.get('judge_mode') != snapshot['judge_mode']:
            raise ValueError('日报加班计时方式与已启用规则不一致，请先重算。')
        if basis['policy'] == overtime_timezone.POLICY:
            if snapshot['judge_mode'] != 'punch_only':
                raise ValueError('日报的实际打卡加班来源与已启用规则不一致。')
            return _punch_only(basis)
        return self.approval_day(day, basis, approved_refs)

    def approval_day(self, day, basis, approved_refs):
        approvals = _utc_spans(basis, 'approval_utc_intervals')
        approved_minutes = minutes(approvals)
        _same_minutes(basis, 'approval_minutes', approved_minutes)
        if approved_refs is not None:
            self.check_approved_sources(day, basis['source_records'], approved_refs, approvals)
        mode = basis['judge_mode']
        if mode == overtime_duration.APPROVAL_ONLY:
            _same_minutes(basis, 'raw_minutes', approved_minutes)
            if _utc_spans(basis, 'accepted_utc_intervals') != approvals:
                raise ValueError('日报批准区间与实际采用区间不一致，请核对。')
            return []
        if basis.get('punch_incomplete') is not False:
            raise ValueError('日报有打卡无法完整配对，须先核对实际时段。')
        punches = _utc_spans(basis, 'punch_utc_intervals')
        punch_minutes = minutes(punches)
        _same_minutes(basis, 'punch_minutes', punch_minutes)
        if mode == overtime_duration.SHORTER:
            _same_minutes(basis, 'raw_minutes', min(approved_minutes, punch_minutes))
            # 原上限比较完整的实际卡区间与有效申请，不裁出任意一段去代表较短分钟。
            return punches
        if mode != 'approval_n_punch_intersection':
            raise ValueError('日报审批加班计时方式无法核对。')
        actual = intersect(approvals, punches)
        if _utc_spans(basis, 'accepted_utc_intervals') != actual:
            raise ValueError('日报采用的审批与实际打卡交集无法核对。')
        _same_minutes(basis, 'raw_minutes', minutes(actual))
        return actual

    def check_approved_sources(self, day, records, approved_refs, approvals):
        used = set()
        verified = []
        for record in records:
            if record['status'] != 'approved' or record.get('tail'):
                continue
            key = record['instance_id']
            ref = approved_refs.get(key)
            start, end = overtime_duration.approval_span(record, day)
            offset = day.toordinal() * 1440
            span = [[offset + start, offset + end]]
            if (not ref or key in used or ref['source_id'] != record['source_id']
                    or ref['attribution_date'] != str(day) or ref['intervals'] != span):
                raise ValueError('日报采用的审批来源与本期有效申请不一致。')
            used.add(key)
            verified.extend(self.wall(day, span))
        if used != approved_refs.keys() or subtract(approvals, verified):
            raise ValueError('日报的审批区间无法由本期有效申请核对。')


def _same_minutes(basis, name, expected):
    value = basis.get(name)
    if type(value) is not int or value != expected:
        raise ValueError('日报中的实际区间与分钟不一致，请先核对并重算。')


def _punch_only(basis):
    net = _utc_spans(basis, 'net_punch_utc_intervals')
    planned = _utc_spans(basis, 'planned_utc_intervals')
    punches = _utc_spans(basis, 'punch_utc_intervals')
    rests = _utc_spans(basis, 'rest_utc_intervals')
    if net != subtract(punches, rests):
        raise ValueError('日报的实际打卡与扣除休息后的区间不一致，请先重算。')
    if basis.get('punch_incomplete') is not False:
        raise ValueError('日报有打卡无法完整配对，须先核对实际时段。')
    difference = sum(end - start for start, end in net) - sum(end - start for start, end in planned)
    raw = max(0, difference) // MINUTE
    _same_minutes(basis, 'raw_minutes', raw)
    if not raw:
        return []
    if subtract(planned, net):
        raise ValueError('只记录了扣除缺勤后的加班分钟，无法确定哪些时刻应与申请合并，请核对。')
    return subtract(net, planned)
