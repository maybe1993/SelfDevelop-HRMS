"""把已核对的公出批准来源转换为连续时段；不选择归属方案、不写考勤。"""
from dataclasses import dataclass
from datetime import date

from app.services.public_outing_completion import verify


@dataclass(frozen=True)
class ApprovedPublicSource:
    record_id: int
    instance_id: int
    source_id: str
    payload_hash: str
    employee_id: int
    kind: str
    start_date: date
    end_date: date
    start_minute: int
    end_minute: int


def validated(row, effect, instance):
    """原单、批准凭据、业务记录必须一致；取消单保留但不形成出勤。"""
    if row is None or effect is None or instance is None or instance.status != 'approved':
        raise ValueError('公出缺少完整的批准依据，请先核对原申请')
    if effect.special_record_id != row.id or row.approval_instance_id != instance.id:
        raise ValueError('公出记录与批准依据不一致，请先核对')
    verify(effect, row, instance)
    cancelled = effect.cancelled_at is not None
    if cancelled:
        if (type(effect.cancelled_by) is not int or effect.cancelled_by <= 0
                or not isinstance(effect.cancel_reason, str) or not effect.cancel_reason.strip()):
            raise ValueError('公出取消记录不完整，请先核对')
        return None
    if effect.cancelled_by is not None or effect.cancel_reason is not None:
        raise ValueError('公出取消记录不一致，请先核对')
    if row.special_type == 'business_trip' and effect.detail.get('time_mode') != 'specified':
        raise ValueError('出差原申请只有日期，不能按全天计出勤，请重新填写起止时刻')
    if (type(row.start_minute) is not int or type(row.end_minute) is not int
            or not 0 <= row.start_minute < 1440 or not 0 <= row.end_minute <= 1440
            or (row.end_date-row.start_date).days*1440+row.end_minute <= row.start_minute):
        raise ValueError('公出起止时刻无法核对，请先核对原申请')
    return ApprovedPublicSource(
        row.id, instance.id, effect.source_id, effect.payload_hash, row.employee_id,
        row.special_type, row.start_date, row.end_date, row.start_minute, row.end_minute,
    )


def on_axis(source, schedule_date):
    """调用方先核对已启用归属方案，再投影到明确排班日期的分钟轴。"""
    if type(schedule_date) is not date or not isinstance(source, ApprovedPublicSource):
        raise ValueError('请先核对批准来源和排班日期')
    return [((source.start_date-schedule_date).days*1440+source.start_minute,
             (source.end_date-schedule_date).days*1440+source.end_minute)]
