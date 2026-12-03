"""每周和周期工时共用的超限处理；历史版本默认只提醒。"""
from app.api.auth import ApiError


def limit_action(snapshot):
    mode = snapshot.get('limit_action', 'warn')
    if mode not in ('warn', 'block'):
        raise ValueError('工时上限的处理方式无法核对，请联系考勤管理员。')
    return mode


def enforce(rows, *, shared_shift=False):
    for row in rows:
        if row['limit_action'] != 'block':
            continue
        if row['status'] == 'exceeded':
            detail = (f"{row['start_date']} 至 {row['end_date']} 的排班共 "
                      f"{row['known_hours']} 小时，超过方案上限 {row['threshold_hours']} 小时。")
        elif row['unverified']:
            detail = '现有班次工时、考勤周期或跨夜归属需要核对。'
        else:
            continue
        if shared_shift:
            detail = '这个班次已有员工使用，修改后无法符合已启用的工时上限。'
        raise ApiError('SCHEDULE_HOURS_LIMIT', detail + '本次修改未保存，请联系考勤管理员核对排班。', 409)


def warning_text(rows):
    if not rows:
        return ''
    descriptions = []
    for row in rows:
        if row['status'] == 'exceeded':
            descriptions.append(f"{row['start_date']} 至 {row['end_date']} 已排 {row['known_hours']} 小时，"
                                f"超过 {row['threshold_hours']} 小时的上限")
        else:
            descriptions.append(f"{row['start_date']} 至 {row['end_date']} 的排班工时还需核对")
    return '工时提醒：' + '；'.join(descriptions) + '。'
