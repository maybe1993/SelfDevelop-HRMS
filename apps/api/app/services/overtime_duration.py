"""Build separately auditable approval and punch durations for each attendance day."""
from datetime import date

from app.services.attendance_calc import pair_punches
from app.services.irregular_attendance import pairs
from app.services.leave_work_minutes import work_intervals
from app.services.overtime_intervals import merge, subtract
from app.services.punch_selection import select_cards

APPROVAL_ONLY = 'approval_only'
SHORTER = 'approval_n_punch_min'
POLICIES = {APPROVAL_ONLY: 'approved-duration-v1', SHORTER: 'approved-punch-shorter-v1'}


def minutes(spans):
    return sum(end - start for start, end in spans)


def approval_span(record, day):
    start, end = record['start_minute'], record['end_minute']
    if type(start) is not int or type(end) is not int or not 0 <= start < 1440 or not 0 <= end <= 1440:
        raise ValueError('审批时段的起止无法核对')
    if 'start_date' in record:
        start += (date.fromisoformat(record['start_date']) - day).days * 1440
        end += (date.fromisoformat(record['end_date']) - day).days * 1440
    if not 0 < end - start <= 1440:
        raise ValueError('审批区间须在明确开始时间后的24小时内，请核对')
    return start, end


def shift_spans(shift, offset=0):
    return [(offset + segment.start_minute, offset + segment.end_minute) for segment in shift.segments]


def overlaps(left, right):
    return any(max(a, c) < min(b, d) for a, b in left for c, d in right)


def punch_basis(rows, shift, *, cross_day):
    upper = 2880 if cross_day else 1439
    if any(type(row.punch_minute) is not int or not 0 <= row.punch_minute <= upper or
           row.punch_type not in ('punch_in', 'punch_out') for row in rows):
        raise ValueError('打卡时段或跨夜归属无法核对')
    planned = work_intervals(shift)
    boundaries = (planned[0][0], planned[-1][1]) if planned else None
    selected, selection = select_cards(rows, boundaries, irregular=shift.irregular)
    start, end = pair_punches(selected)
    if start is not None and start >= 1440:
        raise ValueError('上班卡归属不明确，请先核对考勤日期')
    if start is None or end is None:
        spans, incomplete = [], bool(selected)
    elif shift.irregular:
        spans, incomplete = pairs((card.punch_minute, card.punch_type) for card in selected)
        if any(start >= 1440 for start, _ in spans):
            raise ValueError('不定时班有次日开始的打卡区间，请核对归属')
    elif start < end <= start + 1440:
        spans, incomplete = [(start, end)], False
    else:
        raise ValueError('上下班卡未明确展开为同一考勤日的24小时内区间，请核对')
    records = [dict(record_id=card.record_id, source=card.source_system,
                    minute=card.punch_minute, side=card.punch_type)
               for card in sorted(selected, key=lambda card: (card.punch_minute, card.punch_type, card.record_id))]
    return spans, incomplete, records, selection


def calculate(mode, day, rows, shift, source, context):
    if source['errors']:
        raise ValueError(source['errors'][0])
    if shift.is_cross_day and not context:
        raise ValueError('跨夜加班请先在考勤设置启用明确的开始日归属方案')
    masks = shift_spans(shift)
    approved = []
    tails = []
    for record in source['records']:
        if record['status'] == 'approved':
            (tails if record.get('tail') else approved).append(approval_span(record, day))
    approved = subtract(approved, masks)

    actual = None
    if mode == SHORTER:
        spans, incomplete, records, selection = punch_basis(rows, shift, cross_day=bool(context))
        actual = subtract(spans, masks)
    if context:
        neighbors = [(delta, other_shift) for delta, other_shift in context['shifts'].items() if delta]
        for delta, other_shift in neighbors:
            occupied = shift_spans(other_shift, delta * 1440)
            if overlaps(masks, occupied):
                raise ValueError('相邻日期排班重叠，请先核对加班归属')
            if overlaps(approved + (actual or []), occupied):
                raise ValueError('加班延伸到相邻班次，请先核对归属')
            if actual:
                other_rows = context['punches'][delta]
                other_spans, other_incomplete, _, _ = punch_basis(other_rows, other_shift, cross_day=True)
                axis = [(delta * 1440 + start, delta * 1440 + end) for start, end in other_spans]
                if overlaps(spans, axis) or other_incomplete and any(
                    start < delta * 1440 + card.punch_minute < end for start, end in spans for card in other_rows
                ):
                    raise ValueError('相邻考勤日打卡存在重叠或归属不明，请先核对')
        if overlaps(approved, tails):
            raise ValueError('相邻日期批准的加班时段重叠，请先核对归属')

    approved_minutes = minutes(approved)
    result = dict(policy=POLICIES[mode], judge_mode=mode, raw_minutes=approved_minutes,
                  approval_intervals=approved, approval_minutes=approved_minutes, source_records=source['records'])
    note = '仅合计已批准的有效时段' if mode == APPROVAL_ONLY else '审批与实际打卡分别合计后，按分钟取较短的一项'
    if actual is not None:
        punch_minutes = minutes(actual)
        result.update(raw_minutes=min(approved_minutes, punch_minutes), punch_minutes=punch_minutes,
                      punch_intervals=actual, punch_records=records, punch_incomplete=incomplete)
        if incomplete:
            note += '；部分打卡无法完整配对，仅合计可核对的时段'
        if selection:
            result['punch_duration_selection'] = selection
    if context:
        result['ownership'] = context['token']
        note += f"；归属方案：{context['name']}，版本{context['token']['version']}"
    identifiers = ', '.join(str(record['instance_id']) for record in source['records']
                            if record['status'] == 'approved' and not record.get('tail'))
    result['basis'] = note + '；排班工作和休息段已剔除，重叠时段已合并；审批编号：' + (identifiers or '无有效审批')
    return result
