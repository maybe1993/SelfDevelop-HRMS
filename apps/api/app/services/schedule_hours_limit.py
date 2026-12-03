"""每周和周期工时共用的超限处理；历史版本默认只提醒。"""
from app.api.auth import ApiError


def limit_action(snapshot):
    mode = snapshot.get('limit_action', 'warn')
    if mode not in ('warn', 'block'):
        raise ValueError('工时上限的处理方式无法核对，请联系考勤管理员。')
    return mode


def _period_key(row):
    return row['employee_id'], row['start_date'], row['end_date']


def _verifiable_excess(row):
    return row['limit_action'] == 'block' and row['status'] == 'exceeded' and not row['unverified']


def enforce(rows, *, before=(), shared_shift=False):
    prior = {_period_key(row): row['known_minutes'] for row in before if _verifiable_excess(row)}
    for row in rows:
        if row['limit_action'] != 'block':
            continue
        if row['status'] == 'exceeded':
            previous_minutes = prior.get(_period_key(row))
            if (previous_minutes is not None and _verifiable_excess(row)
                    and row['known_minutes'] < previous_minutes):
                continue
            detail = (f"{row['start_date']} 至 {row['end_date']} 的排班共 "
                      f"{row['known_hours']} 小时，超过方案上限 {row['threshold_hours']} 小时。")
        elif row['unverified']:
            detail = '现有班次工时、考勤周期或跨夜归属需要核对。'
        else:
            continue
        if shared_shift:
            detail = '这个班次已有员工使用，修改后无法符合已启用的工时上限。'
        raise ApiError('SCHEDULE_HOURS_LIMIT', detail + '本次修改未保存，请联系考勤管理员核对排班。', 409)


async def _proposed_warnings(db, evaluate, changes):
    rows = await evaluate(db, changes, proposed=changes)
    before = await evaluate(db, changes) if any(_verifiable_excess(row) for row in rows) else ()
    enforce(rows, before=before)
    return [row for row in rows if row['status'] != 'ok']


async def check_proposed(db, changes):
    from app.services import schedule_period, schedule_week

    weekly = await _proposed_warnings(db, schedule_week.evaluate, changes)
    period = await _proposed_warnings(db, schedule_period.evaluate, changes)
    return weekly, period


def excess_text(row):
    hours, minutes = divmod(row['known_minutes'] - row['threshold_minutes'], 60)
    parts = []
    if hours:
        parts.append(f'{hours} 小时')
    if minutes:
        parts.append(f'{minutes} 分钟')
    return '仍超出 ' + ' '.join(parts)


def _reduction_notice(rows):
    remaining = [row for row in rows if _verifiable_excess(row)]
    if not remaining:
        return ''
    if len(remaining) == 1:
        return f"；工时已减少，{excess_text(remaining[0])}，请继续调整"
    return f'；已有超限的 {len(remaining)} 个排班期间工时已减少，请查看各期仍超出的工时'


def save_notice(weekly, period):
    notice = ''
    if weekly:
        notice += '；有每周工时预警，请查看下方核对结果'
    if period:
        notice += '；有周期工时预警，请查看下方核对结果'
    return notice + _reduction_notice(weekly + period)


def warning_text(rows):
    if not rows:
        return ''
    descriptions = []
    for row in rows:
        if row['status'] == 'exceeded':
            descriptions.append(f"{row['start_date']} 至 {row['end_date']} 已排 {row['known_hours']} 小时，"
                                f"超过 {row['threshold_hours']} 小时的上限，{excess_text(row)}")
        else:
            descriptions.append(f"{row['start_date']} 至 {row['end_date']} 的排班工时还需核对")
    return '工时提醒：' + '；'.join(descriptions) + '。'
