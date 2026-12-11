"""维护并查找按日生效的病假工资依据，由调用方核对权限、时长来源并提交事务。"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import combinations

from sqlalchemy import select

from app.models.insurance import SiPolicy
from app.models.sick_leave_pay import SickLeavePayAssessment, SickLeavePayBand, SickLeavePayRule
from app.models.system import Employee
from app.services.attendance_freshness import lock_sources


DURATION_MODES = frozenset({'continuous', 'calendar_year', 'none'})


class SickLeavePayConfigError(ValueError):
    """资料未核定、匹配冲突或表单已变化。"""


@dataclass(frozen=True)
class SickLeavePayBandSpec:
    service_from_months: int
    service_to_months: int | None
    duration_from_days: Decimal
    duration_to_days: Decimal | None
    pay_ratio: Decimal


@dataclass(frozen=True)
class SickLeavePayBasis:
    assessment: SickLeavePayAssessment
    rule: SickLeavePayRule
    band: SickLeavePayBand


def _required_text(value, limit, field):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise SickLeavePayConfigError(f'请填写{field}，长度不得超过 {limit} 个字符。')
    return value.strip()


def _months(value):
    if type(value) is not int or not 0 <= value <= 2147483647:
        raise SickLeavePayConfigError('工龄请填写已核定的整月数。')
    return value


def _nonnegative_decimal(value, field):
    if not isinstance(value, bool) and isinstance(value, (str, int, Decimal)):
        try:
            number = Decimal(value)
            if number.is_finite() and number >= 0:
                return number
        except InvalidOperation:
            pass
    raise SickLeavePayConfigError(f'{field}须为非负数。')


def _decimal(value, digits, scale, field):
    number = _nonnegative_decimal(value, field)
    if (number < Decimal(10) ** (digits - scale)
            and number == number.quantize(Decimal(1).scaleb(-scale))):
        return number
    raise SickLeavePayConfigError(f'{field}超出可保存的数值范围或小数超过 {scale} 位。')


def _overlap(first_start, first_end, second_start, second_end):
    return ((second_end is None or first_start < second_end)
            and (first_end is None or second_start < first_end))


def validate_rule_bands(duration_mode, bands):
    if duration_mode not in DURATION_MODES:
        raise SickLeavePayConfigError('请选择单次连续、自然年累计或不分时长档。')
    checked = []
    for band in bands:
        service_from = _months(band.service_from_months)
        service_to = _months(band.service_to_months) if band.service_to_months is not None else None
        duration_from = _decimal(band.duration_from_days, 12, 6, '病假时长下限')
        duration_to = _decimal(band.duration_to_days, 12, 6, '病假时长上限') if band.duration_to_days is not None else None
        ratio = _decimal(band.pay_ratio, 12, 6, '病假工资支付比例')
        if service_to is not None and service_to <= service_from:
            raise SickLeavePayConfigError('工龄上限要大于下限。')
        if duration_to is not None and duration_to <= duration_from:
            raise SickLeavePayConfigError('病假时长上限要大于下限。')
        if duration_mode == 'none' and (duration_from != 0 or duration_to is not None):
            raise SickLeavePayConfigError('不分时长档时，请将下限填 0 并留空上限。')
        checked.append(SickLeavePayBandSpec(service_from, service_to, duration_from, duration_to, ratio))
    if not checked:
        raise SickLeavePayConfigError('请至少填写一档病假工资比例。')
    for a, b in combinations(checked, 2):
        if (_overlap(a.service_from_months, a.service_to_months, b.service_from_months, b.service_to_months)
                and _overlap(a.duration_from_days, a.duration_to_days, b.duration_from_days, b.duration_to_days)):
            raise SickLeavePayConfigError('工龄和病假时长同时重叠，同一时段只能采用一档比例。')
    return checked


def match_rule_band(duration_mode, bands, *, service_months, duration_days=None):
    """下限含本数，上限不含本数；上限留空表示不限。时长由已核对的考勤来源提供。"""
    work = _months(service_months)
    if duration_mode not in DURATION_MODES:
        raise SickLeavePayConfigError('这份病假工资规则的时长口径需要 HR 核对。')
    if duration_mode != 'none' and duration_days is None:
        raise SickLeavePayConfigError('请补齐本次连续病假或本自然年累计病假的核对时长。')
    duration = Decimal(0) if duration_mode == 'none' else _nonnegative_decimal(duration_days, '已核对的病假时长')
    matches = [b for b in bands if b.service_from_months <= work
               and (b.service_to_months is None or work < b.service_to_months)
               and b.duration_from_days <= duration
               and (b.duration_to_days is None or duration < b.duration_to_days)]
    if not matches:
        raise SickLeavePayConfigError('未找到适用该工龄和病假时长的支付比例，请联系 HR 补齐。')
    if len(matches) != 1:
        raise SickLeavePayConfigError('当前工龄和病假时长命中多档比例，请联系 HR 核对规则。')
    return matches[0]


def _next_version(previous, expected_version_id):
    if expected_version_id != (previous.id if previous is not None else None):
        raise SickLeavePayConfigError('同一生效日已有新的病假工资资料，请重新读取后再保存。')
    return previous.version + 1 if previous is not None else 1


async def save_employee_assessment(db, *, employee_id: int, effective_from: date, service_months: int,
                                   monthly_base: Decimal, source: str, reason: str, actor_id: int,
                                   expected_version_id: int | None = None):
    """同日更正须带当前版本 ID；由薪资专员核定，写入方先检查角色及员工范围。"""
    work = _months(service_months)
    base = _decimal(monthly_base, 14, 2, '病假月工资基数')
    explanation = _required_text(source, 500, '工龄与基数的核定依据')
    reason = _required_text(reason, 500, '核定原因')
    await lock_sources(db)
    if await db.get(Employee, employee_id) is None:
        raise SickLeavePayConfigError('员工记录不存在，请重新选择。')
    previous = await db.scalar(select(SickLeavePayAssessment).where(
        SickLeavePayAssessment.employee_id == employee_id, SickLeavePayAssessment.effective_from == effective_from,
    ).order_by(SickLeavePayAssessment.version.desc()).limit(1))
    row = SickLeavePayAssessment(
        employee_id=employee_id, effective_from=effective_from, version=_next_version(previous, expected_version_id),
        service_months=work, monthly_base=base, source=explanation, reason=reason, created_by=actor_id,
    )
    db.add(row)
    await db.flush()
    return row


async def save_region_rule(db, *, policy_code: str, effective_from: date, duration_mode: str,
                           bands, reason: str, actor_id: int, expected_version_id: int | None = None):
    """HR 保存该地区本生效日的整套分档；新版本不改原记录。"""
    code = _required_text(policy_code, 32, '社保参保地编号')
    reason = _required_text(reason, 500, '维护原因')
    checked = validate_rule_bands(duration_mode, bands)
    await lock_sources(db)
    if await db.scalar(select(SiPolicy.id).where(SiPolicy.code == code).limit(1)) is None:
        raise SickLeavePayConfigError('找不到这个社保参保地编号，请先核对参保地。')
    previous = await db.scalar(select(SickLeavePayRule).where(
        SickLeavePayRule.policy_code == code, SickLeavePayRule.effective_from == effective_from,
    ).order_by(SickLeavePayRule.version.desc()).limit(1))
    row = SickLeavePayRule(policy_code=code, effective_from=effective_from,
        version=_next_version(previous, expected_version_id), duration_mode=duration_mode,
        reason=reason, created_by=actor_id)
    db.add(row)
    await db.flush()
    db.add_all([SickLeavePayBand(rule_id=row.id, service_from_months=b.service_from_months,
        service_to_months=b.service_to_months, duration_from_days=b.duration_from_days,
        duration_to_days=b.duration_to_days, pay_ratio=b.pay_ratio) for b in checked])
    await db.flush()
    return row


async def load_employee_assessment(db, employee_id: int, sick_day: date):
    row = await db.scalar(select(SickLeavePayAssessment).where(
        SickLeavePayAssessment.employee_id == employee_id, SickLeavePayAssessment.effective_from <= sick_day,
    ).order_by(SickLeavePayAssessment.effective_from.desc(), SickLeavePayAssessment.version.desc()).limit(1)
        .execution_options(populate_existing=True))
    if row is None:
        raise SickLeavePayConfigError('缺少病假当天适用的工龄和病假工资基数，请由薪资专员核定。')
    return row


async def load_region_rule(db, policy_code: str, sick_day: date):
    """传入病假当天已查明的社保参保地编号；调用方可先读时长口径。"""
    code = _required_text(policy_code, 32, '病假当天的社保参保地编号')
    row = await db.scalar(select(SickLeavePayRule).where(
        SickLeavePayRule.policy_code == code, SickLeavePayRule.effective_from <= sick_day,
    ).order_by(SickLeavePayRule.effective_from.desc(), SickLeavePayRule.version.desc()).limit(1)
        .execution_options(populate_existing=True))
    if row is None:
        raise SickLeavePayConfigError('参保地没有病假当天生效的工资比例，请联系 HR 补齐。')
    return row


async def resolve_sick_leave_pay_basis(db, *, employee_id: int, policy_code: str, sick_day: date,
                                       duration_days: Decimal | None = None) -> SickLeavePayBasis:
    assessment = await load_employee_assessment(db, employee_id, sick_day)
    rule = await load_region_rule(db, policy_code, sick_day)
    bands = (await db.scalars(select(SickLeavePayBand).where(SickLeavePayBand.rule_id == rule.id)
                             .execution_options(populate_existing=True))).all()
    band = match_rule_band(rule.duration_mode, bands, service_months=assessment.service_months,
                           duration_days=duration_days)
    return SickLeavePayBasis(assessment, rule, band)
