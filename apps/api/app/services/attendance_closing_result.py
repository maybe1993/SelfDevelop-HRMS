"""缺卡结账的时段计算基础；确认与来源保护接入现有考勤锁定入口。

结账即锁定，不另设记录或入口；这里不自动结账、不写库，也不直接扣工资。
只接受已按排班、请假、公出和豁免核对的时段覆盖。
"""
from copy import deepcopy
import json

from app.services.public_attendance_intervals import coverage


ALGORITHM = 'attendance-closing-result-v1'


def canonical(value):
    return json.loads(json.dumps(value, sort_keys=True, allow_nan=False))


def calculate(verified_coverage, *, missing_punch, confirmed=False, punch_exempt=False):
    """只有明确确认结账后，剩余缺卡时间才转为旷工分钟。

    重新合并时段以核对传入合计，不把损坏或缺少时段的汇总当作依据。
    分钟保持原值；迟到早退但不缺卡的时间，不在这里再次记旷工。
    """
    if any(type(v) is not bool for v in (missing_punch, confirmed, punch_exempt)):
        raise ValueError('请明确缺卡状态、是否确认结账及打卡豁免设置')
    try:
        if any(type(v) is not int or v < 0 for k, v in verified_coverage.items()
               if k not in ('algorithm', 'intervals')):
            raise ValueError('分钟合计必须为非负整数')
        spans = verified_coverage['intervals']
        rebuilt = coverage(
            work=spans['work'], punch=spans['punch'], outings=spans['outing'],
            trips=spans['trip'], exempt_leave=spans['exempt_leave'],
            deducted_leave=spans['deducted_leave'], punch_exempt=punch_exempt,
            outside_work_punch=spans.get('outside_work_punch',()), schedule_default=spans.get('schedule_default',()),
        )
        if canonical(verified_coverage) != canonical(rebuilt):
            raise ValueError('时段合计与原始覆盖不一致')
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        raise ValueError('结账依据无法核对，请先补齐资料并重新计算考勤') from None

    remaining = rebuilt['unproved_minutes'] if missing_punch else 0
    absent = remaining if confirmed else 0
    pending = remaining if not confirmed else 0
    return dict(
        algorithm=ALGORITHM, phase='closed' if confirmed else 'pending',
        scheduled_minutes=rebuilt['scheduled_minutes'],
        actual_minutes=rebuilt['actual_minutes'],
        deducted_leave_minutes=rebuilt['deducted_leave_minutes'],
        unproved_minutes=rebuilt['unproved_minutes'],
        pending_makeup_minutes=pending, absent_minutes=absent,
        is_missing_punch=missing_punch, is_absent=absent > 0,
        coverage=deepcopy(rebuilt),
    )
