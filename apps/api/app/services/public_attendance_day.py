"""按已经核对的排班日合并公出出勤；版本和批准来源须由调用方先核对。"""
from datetime import date

from app.services.attendance_calc import pair_punches
from app.services.actual_attendance_shifts import late_span
from app.services.leave_work_minutes import work_intervals
from app.services.overtime_intervals import merge, subtract
from app.services.public_attendance_intervals import approved_coverage, coverage, intersect, minutes, normalized
from app.services.public_attendance_source import ApprovedPublicSource, on_axis
from app.services.punch_selection import select_cards


ALGORITHM = 'public-attendance-day-v1'


def _pair(cards, expected, *, irregular=False):
    selected, evidence = select_cards(cards, expected, irregular=irregular)
    start, end = pair_punches(selected)
    if start is not None and end is not None and not 0 <= start < end <= min(2880, start+1440):
        raise ValueError('打卡起止或跨天归属无法核对，请先核对原卡和排班日期')
    return start, end, [r.record_id for r in selected], evidence


def evaluate(*, employee_id, day, shift, cards, sources, punch_required,
             exempt_leave=(), deducted_leave=(), punch_exempt=False, approved_leave=()):
    """每种用途分别选卡，单侧卡不能证明未被公出覆盖的其他工作时间。

    sources 只接受经过可信批准核对的对象。打卡也必须已明确归属本排班日。
    本层不推定启用版本、假别豁免或跨天归属，不读取最短/取整/上限参数。
    """
    if type(employee_id) is not int or employee_id <= 0 or type(day) is not date:
        raise ValueError('请先核对员工和排班日期')
    if not isinstance(punch_required, dict) or any(
        k not in ('outing', 'business_trip') or type(v) is not bool
        for k, v in punch_required.items()
    ):
        raise ValueError('请明确每种公出是否需要打卡')
    if type(punch_exempt) is not bool:
        raise ValueError('请先核对打卡豁免设置')
    work = normalized(work_intervals(shift))
    cards = list(cards)
    if any(r.employee_id != employee_id or r.work_date != day
           or r.punch_type not in ('punch_in', 'punch_out')
           or type(r.punch_minute) is not int or not 0 <= r.punch_minute <= 2880
           for r in cards):
        raise ValueError('打卡员工、日期或时刻不一致，请先核对归属')
    exempt = normalized(exempt_leave)
    deducted = normalized(deducted_leave)
    # 沿用分段基础对豁免重叠和时间格式的检查，不能静默选择优先级。
    coverage(work=work, exempt_leave=exempt, deducted_leave=deducted,
             punch_exempt=punch_exempt)
    late_window = late_span(shift)
    excused_late = list(approved_leave)
    public = {'outing': [], 'business_trip': []}
    evidence = []
    identities = {}
    missing_public = False
    public_needs_cards = []
    for source in sources:
        if (not isinstance(source, ApprovedPublicSource) or source.employee_id != employee_id
                or source.kind not in punch_required):
            raise ValueError('公出员工或打卡要求无法核对，请先核对已批准申请和方案')
        identity = (source.kind, source.record_id)
        if identity in identities:
            if identities[identity] != source:
                raise ValueError('同一公出来源有不同内容，请先核对')
            continue
        identities[identity] = source
        declared = on_axis(source, day)
        approved = intersect(work, declared)
        late_part = intersect(late_window, declared)
        if not approved and not late_part:
            continue
        start = end = None
        selected = []
        selection = []
        if punch_required[source.kind]:
            public_needs_cards.extend(approved)
            required_spans = normalized(approved + late_part)
            start, end, selected, selection = _pair(cards, (required_spans[0][0], required_spans[-1][1]), irregular=shift.irregular)
        if late_part:
            excused_late.extend(approved_coverage(late_part, punch_required=punch_required[source.kind],
                punch_start=start, punch_end=end)['intervals'])
        accepted = approved_coverage(approved, punch_required=punch_required[source.kind],
                                     punch_start=start, punch_end=end)
        if shift.irregular and punch_required[source.kind] and approved:
            from app.services.irregular_attendance import pairs, net_intervals
            picked, selection = select_cards(cards, (approved[0][0], approved[-1][1]), irregular=True)
            spans, pending = pairs(((card.punch_minute,card.punch_type) for card in picked))
            selected = [card.record_id for card in picked]
            accepted['intervals'] = intersect(approved, net_intervals(shift,spans))
            accepted['missing_punch'] = pending and bool(subtract(approved,accepted['intervals']))
        missing_public |= accepted['missing_punch']
        public[source.kind] += accepted['intervals']
        evidence.append(dict(kind=source.kind, record_id=source.record_id,
                             instance_id=source.instance_id, source_id=source.source_id,
                             payload_hash=source.payload_hash, approved_intervals=approved,
                             accepted_intervals=accepted['intervals'],
                             punch_required=punch_required[source.kind],
                             missing_punch=accepted['missing_punch'],
                             selected_card_ids=selected, selection_basis=selection))
    required = subtract(subtract(work, merge(exempt+deducted)),
                        merge(public['outing']+public['business_trip']))
    start = end = None
    selected = []
    selection = []
    punch = []
    outside = []
    unpaired = False
    if shift.irregular and shift.punch_required and not punch_exempt and work:
        from app.services.irregular_attendance import pairs, net_intervals
        chosen, selection = select_cards(cards, (work[0][0], work[-1][1]) if not required else (required[0][0],required[-1][1]), irregular=True)
        spans, unpaired = pairs(((card.punch_minute,card.punch_type) for card in chosen))
        punch = net_intervals(shift, spans)
        outside = subtract(punch, work)
        selected = [card.record_id for card in chosen]
        if spans:start,end=spans[0][0],spans[-1][1]
    elif required and shift.punch_required and not punch_exempt:
        start, end, selected, selection = _pair(cards, (required[0][0], required[-1][1]))
        if start is not None and end is not None:
            punch = [(start, end)]
    scheduled = subtract(work, public_needs_cards) if not shift.punch_required and not punch_exempt else []
    value = coverage(work=work, punch=punch, outings=public['outing'],
                     trips=public['business_trip'], exempt_leave=exempt,
                     deducted_leave=deducted, punch_exempt=punch_exempt, outside_work_punch=outside, schedule_default=scheduled)
    extra = {}
    if shift.irregular or not shift.punch_required:extra['skip_punctuality'] = True
    if shift.latest_arrival is not None and start is not None and required and not punch_exempt:
        extra['flex_late_minutes'] = minutes(subtract(late_window,merge(excused_late)))
    return dict(**extra, algorithm=ALGORITHM, coverage=value,
                normal_punch_bounds=[start, end], normal_selected_card_ids=selected,
                normal_selection_basis=selection, public_sources=evidence,
                normal_missing_punch=bool(required) and shift.punch_required and not punch_exempt and (unpaired or start is None or end is None),
                public_missing_punch=missing_public, punch_exempt=punch_exempt)
