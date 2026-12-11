"""按已核对的病假分日依据计算工资差额，生成可由工资保存的计算依据。"""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction

from app.services.payroll_insurance import daily_rate
from app.services.rule_versions import digest
from app.services.sick_leave_pay import SickLeavePayConfigError, resolve_sick_leave_pay_basis


@dataclass(frozen=True)
class SickLeavePayDay:
    sick_day: date
    policy_code: str
    scheduled_minutes: int
    sick_minutes: int
    divisor: Decimal
    already_paid: Decimal | None
    attendance_ref: str
    region_ref: str
    divisor_ref: str
    paid_ref: str
    duration_mode: str
    duration_days: Decimal | None = None
    duration_ref: str | None = None


def _text(amount):
    if amount == 0:
        return '0'
    value = format(amount, 'f')
    return value.rstrip('0').rstrip('.') if '.' in value else value


def _money(cents):
    whole, rest = divmod(abs(cents), 100)
    sign = '-' if cents < 0 else ''
    return f'{sign}{whole}.{rest:02d}'


def _cents(amount):
    """对完整期间的非负应付额四舍五入到分，保留恰好半分的边界。"""
    cents, remainder = divmod(amount.numerator * 100, amount.denominator)
    return cents + int(2 * remainder >= amount.denominator)


def _reference(value, message):
    if not isinstance(value, str) or not value.strip():
        raise SickLeavePayConfigError(message)
    return value.strip()


def _check_day(day):
    if (type(day.scheduled_minutes) is not int or type(day.sick_minutes) is not int
            or not 0 < day.sick_minutes <= day.scheduled_minutes):
        raise SickLeavePayConfigError('病假净分钟必须大于零且不能超过当天净排班，请核对请假和排班。')
    if not isinstance(day.divisor, Decimal) or not day.divisor.is_finite() or day.divisor <= 0:
        raise SickLeavePayConfigError('缺少有效的工资方案折算天数，请由薪资专员核对。')
    if (not isinstance(day.already_paid, Decimal) or not day.already_paid.is_finite()
            or day.already_paid < 0 or (Fraction(day.already_paid) * 100).denominator != 1):
        raise SickLeavePayConfigError('请核对原工资已计入这段病假的金额，精确到分；确未计入时请明确核定为零。')
    return {
        'attendance_ref': _reference(day.attendance_ref, '缺少批准病假和排班依据，请由考勤管理员核对。'),
        'region_ref': _reference(day.region_ref, '缺少当天参保地依据，请由社保管理员核对。'),
        'divisor_ref': _reference(day.divisor_ref, '缺少工资方案折算依据，请由薪资专员核对。'),
        'paid_ref': _reference(day.paid_ref, '缺少原工资已经计入金额的核对依据，请由薪资专员补齐。'),
    }


async def _calculate_day(db, employee_id, day):
    refs = _check_day(day)
    policy_code = _reference(day.policy_code, '缺少病假当天的参保地，请由社保管理员核对。')
    if day.duration_days is not None and (not isinstance(day.duration_days, Decimal)
            or not day.duration_days.is_finite() or day.duration_days < 0):
        raise SickLeavePayConfigError('已核对的病假时长须为非负天数，请重新核对。')
    basis = await resolve_sick_leave_pay_basis(db, employee_id=employee_id, policy_code=policy_code,
                                              sick_day=day.sick_day, duration_days=day.duration_days)
    rule = basis.rule
    if day.duration_mode != rule.duration_mode:
        raise SickLeavePayConfigError('核对的病假时长口径与地区当天生效规则不同，请重新核对。')
    if rule.duration_mode == 'none':
        if day.duration_days is not None or day.duration_ref is not None:
            raise SickLeavePayConfigError('地区规则不分时长档，请核对本次提交的时长依据。')
    else:
        refs['duration_ref'] = _reference(day.duration_ref, '请补齐本次连续或自然年累计病假时长的核对依据。')
    assessment, band = basis.assessment, basis.band
    if not assessment.monthly_base.is_finite() or assessment.monthly_base < 0:
        raise SickLeavePayConfigError('已核定的病假工资基数无法使用，请由薪资专员重新核对。')
    if not band.pay_ratio.is_finite() or band.pay_ratio < 0:
        raise SickLeavePayConfigError('地区规则的病假工资比例无法使用，请联系 HR 核对。')
    try:
        per_day = daily_rate(assessment.monthly_base, day.divisor)
    except ArithmeticError:
        raise SickLeavePayConfigError('病假工资基数与折算天数无法核对，请由薪资专员检查。') from None
    target = Fraction(per_day) * Fraction(day.sick_minutes, day.scheduled_minutes) * Fraction(band.pay_ratio)
    paid_cents = int(Fraction(day.already_paid) * 100)
    row = {
        'sick_day': day.sick_day.isoformat(), 'policy_code': rule.policy_code,
        'scheduled_minutes': day.scheduled_minutes, 'sick_minutes': day.sick_minutes,
        'divisor': _text(day.divisor), 'daily_base': format(per_day, 'f'),
        'already_paid': _money(paid_cents), 'refs': refs,
        'duration_mode': rule.duration_mode,
        'duration_days': _text(day.duration_days) if day.duration_days is not None else None,
        'assessment_id': assessment.id, 'assessment_version': assessment.version,
        'assessment_effective_from': assessment.effective_from.isoformat(),
        'service_months': assessment.service_months, 'monthly_base': format(assessment.monthly_base, 'f'),
        'rule_id': rule.id, 'rule_version': rule.version, 'rule_effective_from': rule.effective_from.isoformat(),
        'band_id': band.id, 'pay_ratio': _text(band.pay_ratio),
        'service_from_months': band.service_from_months, 'service_to_months': band.service_to_months,
        'duration_from_days': _text(band.duration_from_days),
        'duration_to_days': _text(band.duration_to_days) if band.duration_to_days is not None else None,
        'target_exact': {'numerator': target.numerator, 'denominator': target.denominator},
    }
    return target, paid_cents, row


async def calculate_sick_leave_pay(db, *, employee_id: int, scheme_id: int, pay_month: str,
                                  days: list[SickLeavePayDay]) -> dict:
    """每人每天只收一份合并后的依据。精确合计病假应付，再到分并扣已计入金额。"""
    if (type(employee_id) is not int or employee_id <= 0 or type(scheme_id) is not int or scheme_id <= 0
            or not isinstance(pay_month, str) or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', pay_month)
            or pay_month.startswith('0000')):
        raise SickLeavePayConfigError('请核对员工、薪资方案及工资月份。')
    unique_days = {}
    for day in days:
        if type(day.sick_day) is not date:
            raise SickLeavePayConfigError('请核对病假实际发生日期。')
        if day.sick_day in unique_days and unique_days[day.sick_day] != day:
            raise SickLeavePayConfigError(f'{day.sick_day} 有多份不同的病假工资依据，请先按日合并核对。')
        unique_days[day.sick_day] = day
    if not unique_days:
        raise SickLeavePayConfigError('缺少已核对的分日病假工资依据。')

    target, paid = Fraction(0), 0
    items = []
    for sick_day, day in sorted(unique_days.items()):
        try:
            day_target, day_paid, row = await _calculate_day(db, employee_id, day)
        except SickLeavePayConfigError as exc:
            raise SickLeavePayConfigError(f'{sick_day}：{exc}') from None
        target += day_target
        paid += day_paid
        items.append(row)
    target_cents = _cents(target)
    result = {
        'version': 1, 'policy': 'sick-leave-pay-difference-v1',
        'employee_id': employee_id, 'scheme_id': scheme_id, 'pay_month': pay_month, 'days': items,
        'target_pay': _money(target_cents), 'already_paid': _money(paid),
        'adjustment': _money(target_cents - paid),
    }
    return {**result, 'digest': digest(result)}
