"""固定工资逐日出勤折算；只读取已保存的真实应上时段，不查当前时区。"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

from app.core.attendance_timezones import aware_to_utc
from app.services.payroll_insurance import PayrollBasisError


POLICY = 'fixed-salary-elapsed-day-v1'
ZERO, ONE = Decimal(0), Decimal(1)


def day_fraction(row, standard, actual):
    proof = getattr(row, 'normal_time_basis', None)
    if not isinstance(proof, dict):
        return None
    if proof.get('policy') != 'daily-elapsed-time-v1':
        if 'policy' in proof or 'planned_utc_intervals' in proof:
            raise PayrollBasisError('当天时区出勤依据的版本无法核对，请先核对日报再试算工资。')
        return None
    if getattr(row, 'public_result', None) is not None or getattr(row, 'exempt_result', None) is not None:
        raise PayrollBasisError('时区出勤与公出、豁免的工资组合尚待核对，请由薪资专员和考勤管理员确认。')
    try:
        if type(proof.get('standard_minutes')) is not int or proof['standard_minutes'] != standard or actual < 0:
            raise ValueError()
        raw = proof['planned_utc_intervals']
        if not isinstance(raw, list): raise ValueError()
        spans = []
        for pair in raw:
            if not isinstance(pair, list) or len(pair) != 2 or any(not isinstance(value, str) for value in pair):
                raise ValueError()
            start, end = [aware_to_utc(datetime.fromisoformat(value)) for value in pair]
            if end <= start or spans and start < spans[-1][1]: raise ValueError()
            spans.append((start, end))
        duration = sum((b-a for a,b in spans), timedelta())
        expected = Decimal(duration // timedelta(microseconds=1)) / Decimal(60_000_000)
        if not standard:
            if spans: raise ValueError()
            return ZERO
        if standard < 0 or expected <= 0: raise ValueError()
        return min(ONE, Decimal(actual) / expected)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise PayrollBasisError('当天真实应上时长的依据不完整，请先核对已保存的日报，再试算工资。') from None


@dataclass(frozen=True)
class FixedSalaryTotals:
    minutes: Decimal = ZERO
    days: Decimal = ZERO
    absence_minutes: Decimal = ZERO
    absence_days: Decimal = ZERO
    normal_minutes: Decimal = ZERO
    normal_days: Decimal = ZERO

    def restored(self, mode):
        if mode == 'absence':
            return replace(self, minutes=self.minutes+self.absence_minutes,
                           days=self.days+self.absence_days, absence_minutes=ZERO, absence_days=ZERO,
                           normal_minutes=max(ZERO,self.normal_minutes-self.absence_minutes),
                           normal_days=max(ZERO,self.normal_days-self.absence_days))
        if mode == 'all':
            return replace(self, minutes=self.minutes+self.normal_minutes,
                           days=self.days+self.normal_days, normal_minutes=ZERO, normal_days=ZERO,
                           absence_minutes=ZERO, absence_days=ZERO)
        raise ValueError('工资出勤还原方式无法核对。')


def contribution(standard, actual, fraction, legacy_days, absent_minutes, normal_extra):
    """只还原本日已扣部分，不把一天多出的真实时间移给其他日期。"""
    minutes = Decimal(standard)*fraction if fraction is not None else Decimal(actual)
    days = fraction if fraction is not None else Decimal(legacy_days)
    absence = max(ZERO, min(Decimal(absent_minutes), Decimal(standard)-minutes)) if standard else ZERO
    absence_days = min(max(ZERO, ONE-days), absence/standard) if standard else ZERO
    if fraction is not None and normal_extra > 0:
        normal = max(ZERO, Decimal(standard)-minutes)
        normal_days = max(ZERO, ONE-days)
    else:
        normal = max(ZERO, min(Decimal(normal_extra), Decimal(standard)-minutes)) if standard else ZERO
        normal_days = min(max(ZERO, ONE-days), normal/standard) if standard else ZERO
    return FixedSalaryTotals(minutes, days, absence, absence_days, normal, normal_days)


def combine(parts):
    parts = tuple(parts)
    return FixedSalaryTotals(*(sum((getattr(part, name) for part in parts), ZERO)
        for name in FixedSalaryTotals.__dataclass_fields__))


def fixed_minutes(attendance):
    fixed = getattr(attendance, 'fixed_salary', None)
    return fixed.minutes if fixed is not None else attendance.actual_minutes
