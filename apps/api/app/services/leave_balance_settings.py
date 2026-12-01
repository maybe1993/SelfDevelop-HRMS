"""额度账本保留原天数，按假别设置显示和检查申请。"""
from decimal import Decimal

HOURS_PER_DAY = Decimal(8)


def settings(row):
    comp = row.special_kind == 'compensatory'
    unit = row.balance_unit or ('hour' if comp else row.unit)
    step = row.balance_step
    if comp and step is None:
        step = Decimal('.5') if unit == 'hour' else Decimal('.0625')
    return dict(balance_unit=unit, balance_step=step, allow_overdraft=bool(row.allow_overdraft),
                overdraft_limit=row.overdraft_limit or Decimal(0))


def apply_settings(row, payload):
    for key in ('balance_unit', 'balance_step', 'allow_overdraft', 'overdraft_limit',
                'comp_expiry_mode', 'comp_expiry_month', 'comp_expiry_anchor_year'):
        if key in payload.model_fields_set:
            setattr(row, key, getattr(payload, key))
    if row.key in ('annual', 'maternity'):
        if row.special_kind == 'compensatory' or payload.is_public_rest:
            raise ValueError('法定年休假和产假需要保留各自的假别。')
        if row.key == 'annual':
            if not row.paid:
                raise ValueError('法定年休假期间按正常工作期间计薪，请选择带薪。')
            row.count_mode = 'workday'
        else:
            if row.max_continuous_days and row.max_continuous_days < 98:
                raise ValueError('基本产假为98天，请核对单次上限及员工适用的延长天数。')
            row.count_mode = 'natural_day'
    config = settings(row)
    if row.special_kind == 'compensatory':
        from app.services.comp_expiry_policy import validate
        validate(row)
        if config['balance_step'] * (1 if config['balance_unit'] == 'hour' else HOURS_PER_DAY) < Decimal('.5'):
            raise ValueError('调休每次最少申请半小时，请调整申请步长。')
    if config['allow_overdraft'] and config['overdraft_limit'] <= 0:
        raise ValueError('允许透支时，请填写大于零的透支上限。')
    if not config['allow_overdraft']:
        row.overdraft_limit = Decimal(0)


def day_factor(row):
    return HOURS_PER_DAY if settings(row)['balance_unit'] == 'hour' else Decimal(1)


def overdraft_days(row):
    return row.overdraft_limit / day_factor(row) if row.allow_overdraft else Decimal(0)


def display_amounts(quota, row):
    config = settings(row) if row else dict(balance_unit='day', balance_step=None, allow_overdraft=False, overdraft_limit=0)
    factor = day_factor(row) if row else Decimal(1)
    amounts = dict(granted=quota.granted_days, used=quota.used_days, reserved=quota.reserved_days,
                   remaining=quota.granted_days - quota.used_days - quota.reserved_days)
    return {**config, **{key + '_amount': float(value * factor) for key, value in amounts.items()}}
