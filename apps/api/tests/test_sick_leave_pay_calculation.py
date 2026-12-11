"""病假差额用例只采用合成配置和已核对的分日来源。"""
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.insurance import EmployeeInsurance, SiPolicy
from app.services import sick_leave_pay_calculation as calculation
from app.services.rule_versions import digest
from app.services.sick_leave_pay import (
    SickLeavePayBandSpec, SickLeavePayConfigError, save_employee_assessment, save_region_rule,
)
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


D = Decimal
FIRST = date(2026, 11, 30)
SECOND = date(2026, 12, 1)
THIRD = date(2026, 12, 2)


def day(when=FIRST, code='CASE', **values):
    return calculation.SickLeavePayDay(**(dict(
        sick_day=when, policy_code=code, scheduled_minutes=480, sick_minutes=240, divisor=D('24'),
        already_paid=D('0'), attendance_ref=f'report-and-approved-leave-{when}', region_ref=f'insurance-{when}',
        divisor_ref='scheme-day-count', paid_ref=f'checked-payroll-entry-{when}', duration_mode='none',
    ) | values))


def request(days):
    return dict(employee_id=1, scheme_id=2, pay_month='2026-12', days=days)


def single_basis(monkeypatch):
    resolver = AsyncMock(return_value=SimpleNamespace(
        assessment=SimpleNamespace(id=1, version=1, effective_from=FIRST, service_months=36, monthly_base=D('100')),
        rule=SimpleNamespace(id=2, version=1, effective_from=FIRST, duration_mode='none', policy_code='CASE'),
        band=SimpleNamespace(id=3, pay_ratio=D('1'), service_from_months=0, service_to_months=None,
                             duration_from_days=D('0'), duration_to_days=None),
    ))
    monkeypatch.setattr(calculation, 'resolve_sick_leave_pay_basis', resolver)
    return resolver


@pytest.mark.asyncio
@pytest.mark.parametrize(('paid', 'difference'), [('0', '16.67'), ('5.00', '11.67'),
                                                 ('16.67', '0.00'), ('20.00', '-3.33')])
async def test_half_day_only_adds_or_deducts_the_cent_difference(monkeypatch, paid, difference):
    single_basis(monkeypatch)
    row = day(divisor=D('3'), already_paid=D(paid))
    result = await calculation.calculate_sick_leave_pay(None, **request([row]))
    assert result['target_pay'] == '16.67' and result['adjustment'] == difference
    assert result['days'][0]['daily_base'] == '33.33'
    assert result['days'][0]['target_exact'] == {'numerator': 3333, 'denominator': 200}


@pytest.mark.asyncio
async def test_period_rounds_once_and_reentry_does_not_repeat_a_day(monkeypatch):
    resolver = single_basis(monkeypatch)
    first, second = day(divisor=D('3')), day(SECOND, divisor=D('3'))
    result = await calculation.calculate_sick_leave_pay(None, **request([second, first, second]))
    assert resolver.await_count == 2
    assert result['target_pay'] == result['adjustment'] == '33.33'
    assert [row['sick_day'] for row in result['days']] == [str(FIRST), str(SECOND)]
    assert result['digest'] == digest({key: value for key, value in result.items() if key != 'digest'})
    assert result == await calculation.calculate_sick_leave_pay(None, **request([first, second]))
    with pytest.raises(SickLeavePayConfigError, match='多份不同的病假工资依据'):
        await calculation.calculate_sick_leave_pay(None, **request([first, replace(first, already_paid=D('1'))]))
    assert resolver.await_count == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(('invalid', 'message'), [
    ({'already_paid': None}, '已计入'), ({'already_paid': D('.001')}, '精确到分'),
    ({'paid_ref': ''}, '金额的核对依据'), ({'attendance_ref': ''}, '排班依据'),
    ({'region_ref': ''}, '参保地依据'), ({'policy_code': ''}, '当天的参保地'),
    ({'divisor': D(0)}, '有效的工资方案折算天数'), ({'sick_minutes': 481}, '超过当天净排班'),
])
async def test_missing_or_inconsistent_input_requires_review(monkeypatch, invalid, message):
    resolver = single_basis(monkeypatch)
    with pytest.raises(SickLeavePayConfigError, match=message):
        await calculation.calculate_sick_leave_pay(None, **request([day(**invalid)]))
    resolver.assert_not_awaited()


def band(rate, *, start='0', end=None):
    return SickLeavePayBandSpec(36, None, D(start), D(end) if end is not None else None, D(rate))


@pytest.mark.asyncio
async def test_uses_effective_assessment_and_region_rule_with_each_duration_mode(payroll_transactions):
    s = payroll_transactions
    async with s.factory() as db:
        region_1 = await db.scalar(select(SiPolicy.code).join(
            EmployeeInsurance, EmployeeInsurance.policy_id == SiPolicy.id,
        ).where(EmployeeInsurance.employee_id == s.eid))
        assert region_1
        region_2 = uuid4().hex
        db.add(SiPolicy(code=region_2, name='合成参保地区', status='active', effective_from=SECOND))
        await db.flush()
        first_base = await save_employee_assessment(db, employee_id=s.eid, effective_from=FIRST,
            service_months=36, monthly_base=D('7200'), source='合成原核定', reason='测试', actor_id=s.aid)
        newer_base = await save_employee_assessment(db, employee_id=s.eid, effective_from=SECOND,
            service_months=37, monthly_base=D('9600'), source='合成新核定', reason='测试', actor_id=s.aid)
        old_region = await save_region_rule(db, policy_code=region_1, effective_from=FIRST,
            duration_mode='none', bands=[band('0.50')], reason='合成规则', actor_id=s.aid)
        new_region = await save_region_rule(db, policy_code=region_2, effective_from=SECOND,
            duration_mode='continuous', bands=[band('0.50', end='4'), band('0.75', start='4')],
            reason='合成规则', actor_id=s.aid)
        new_version = await save_region_rule(db, policy_code=region_1, effective_from=THIRD,
            duration_mode='calendar_year', bands=[band('0.60', end='5'), band('0.80', start='5')],
            reason='合成规则', actor_id=s.aid)
        first = day(FIRST, region_1, already_paid=D('25'))
        second = day(SECOND, region_2, already_paid=D('150'), duration_mode='continuous',
                     duration_days=D('4'), duration_ref='checked-continuous-leave-course')
        third = day(THIRD, region_1, already_paid=D('180'), duration_mode='calendar_year',
                    duration_days=D('5'), duration_ref='checked-calendar-year-leave')
        args = dict(employee_id=s.eid, scheme_id=s.schemes[0], pay_month='2026-12')
        result = await calculation.calculate_sick_leave_pay(db, **args, days=[third, second, first])
        assert (result['target_pay'], result['already_paid'], result['adjustment']) == ('385.00', '355.00', '30.00')
        assert [(row['assessment_id'], row['rule_id'], row['pay_ratio']) for row in result['days']] == [
            (first_base.id, old_region.id, '0.5'), (newer_base.id, new_region.id, '0.75'),
            (newer_base.id, new_version.id, '0.8'),
        ]
        assert [row['duration_mode'] for row in result['days']] == ['none', 'continuous', 'calendar_year']
        assert [row['target_exact'] for row in result['days']] == [
            {'numerator': value, 'denominator': 1} for value in (75, 150, 160)
        ]
        assert result['days'][1]['duration_from_days'] == '4' and result['days'][1]['duration_to_days'] is None
        assert result['days'][1]['refs']['duration_ref'] == 'checked-continuous-leave-course'
        assert result['days'][0]['refs']['region_ref'] == first.region_ref
        with pytest.raises(SickLeavePayConfigError, match='适用的工龄和病假工资基数'):
            await calculation.calculate_sick_leave_pay(db, **args, days=[replace(first, sick_day=date(2026, 11, 29))])
        with pytest.raises(SickLeavePayConfigError, match='生效的工资比例'):
            await calculation.calculate_sick_leave_pay(db, **args, days=[replace(first, policy_code=region_2)])
        with pytest.raises(SickLeavePayConfigError, match='时长口径与地区'):
            await calculation.calculate_sick_leave_pay(db, **args, days=[replace(second, duration_mode='calendar_year')])
        with pytest.raises(SickLeavePayConfigError, match='累计病假时长的核对依据'):
            await calculation.calculate_sick_leave_pay(db, **args, days=[replace(third, duration_ref=None)])
        with pytest.raises(SickLeavePayConfigError, match='核对时长'):
            await calculation.calculate_sick_leave_pay(db, **args, days=[replace(second, duration_days=None)])
