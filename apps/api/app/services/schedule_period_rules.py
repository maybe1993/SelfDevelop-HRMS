"""完整考勤周期的排班净工时预警；不推定未知资料。"""
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from app.services.makeup_completion import current_period_window, period_for_employee


def threshold(value):
    if not isinstance(value, str):
        raise ValueError('周期预警小时数无法核对，请联系管理员')
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError('周期预警小时数无法核对，请联系管理员') from None
    if not number.is_finite() or not Decimal('0') < number <= Decimal('744') or number * 10 != (number * 10).to_integral_value():
        raise ValueError('周期预警请填写大于0、不超过744的小时数，最多一位小数')
    return int(number * 60)


def ids(value):
    try:
        result = json.loads(value or '[]')
    except (TypeError, ValueError):
        raise ValueError('考勤周期的适用名单无法核对，请联系HR检查周期设置') from None
    if not isinstance(result, list) or any(type(i) is not int or i < 1 for i in result) or len(result) != len(set(result)):
        raise ValueError('考勤周期的适用名单无法核对')
    return sorted(result)


def period_snapshot(period):
    if period.scope_type not in ('all', 'department', 'position'):
        raise ValueError('该考勤周期的员工类型范围暂无法核对，请先由HR核对周期设置')
    values = ids(period.scope_values)
    if period.scope_type != 'all' and not values:
        raise ValueError('考勤周期的部门或职位范围不能为空')
    return dict(id=period.id, start_day=period.start_day, end_day=period.end_day,
                cross_month=period.cross_month, scope_type=period.scope_type, scope_values=values,
                exclude_employee_ids=ids(period.exclude_employee_ids), is_default=period.is_default,
                status=period.status)


def complete_window(period, start, end):
    if end < start or (end-start).days > 61:
        raise ValueError('请选择一个完整考勤周期，最长62天')
    for offset in range((end-start).days+1):
        try:
            actual = current_period_window(period, start+timedelta(days=offset))
        except ValueError:
            raise ValueError('考勤周期日期有空档、重叠或设置无法核对，请联系HR') from None
        if actual != (start, end):
            raise ValueError(f'请填写一个完整考勤周期：{actual[0]} 至 {actual[1]}')


def check_period(snapshot, periods, employee, start, end):
    if employee is None or employee.status != 'active':
        raise ValueError('员工已停用或资料无法核对')
    # 先核对全部启用周期，未知范围不推定为无关范围。
    for period in periods:
        period_snapshot(period)
    chosen = period_for_employee(periods, employee)
    if period_snapshot(chosen) != snapshot.get('period'):
        raise ValueError('员工适用的考勤周期或范围已变化，请停止旧版本并另存新版本核对')
    complete_window(chosen, start, end)
    return chosen


def summarize(minutes, limit, issues):
    if not 1 <= len(minutes) <= 62 or any(v is not None and (type(v) is not int or v < 0) for v in minutes):
        raise ValueError('周期排班分钟无法核对')
    known = sum(v for v in minutes if v is not None)
    missing = sum(v is None for v in minutes)
    state = 'exceeded' if known > limit else 'needs_review' if missing or issues else 'ok'
    return dict(status=state, known_minutes=known, threshold_minutes=limit, missing_days=missing,
                known_hours=f'{Decimal(known)/60:.2f}', threshold_hours=f'{Decimal(limit)/60:.2f}')
