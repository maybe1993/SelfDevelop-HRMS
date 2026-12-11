"""病假工资配置、分档和历史版本；公司实际比例由 HR 提供。"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.insurance import EmployeeInsurance, SiPolicy
from app.services.sick_leave_pay import (
    SickLeavePayBandSpec, SickLeavePayConfigError, match_rule_band, resolve_sick_leave_pay_basis,
    save_employee_assessment, save_region_rule, validate_rule_bands,
)
from tests.test_hs02_sessions import accounts  # noqa: F401
from tests.test_payroll_transactions import payroll_transactions  # noqa: F401


def band(work_start, work_end, duration_start, duration_end, ratio):
    return SickLeavePayBandSpec(work_start, work_end, Decimal(duration_start),
                               Decimal(duration_end) if duration_end is not None else None, Decimal(ratio))


@pytest.mark.parametrize('mode', ['continuous', 'calendar_year'])
def test_adjacent_half_open_ranges_match_without_rounding_duration(mode):
    bands = validate_rule_bands(mode, [
        band(0, 36, '0', '10', '0.50'), band(36, None, '0', '10', '0.60'),
        band(36, None, '10', None, '0.70'),
    ])
    assert match_rule_band(mode, bands, service_months=35, duration_days=Decimal('9.99999999')) == bands[0]
    assert match_rule_band(mode, bands, service_months=36, duration_days=Decimal('9.99999999')) == bands[1]
    assert match_rule_band(mode, bands, service_months=36, duration_days=Decimal('10')) == bands[2]
    with pytest.raises(SickLeavePayConfigError, match='HR 补齐'):
        match_rule_band(mode, bands, service_months=35, duration_days=Decimal('10'))
    with pytest.raises(SickLeavePayConfigError, match='核对时长'):
        match_rule_band(mode, bands, service_months=36)


def test_overlap_and_hidden_duration_tiers_are_rejected():
    first = band(0, 36, '0', '10', '0.50')
    second = band(24, None, '5', None, '0.60')
    with pytest.raises(SickLeavePayConfigError, match='同时重叠'):
        validate_rule_bands('continuous', [first, second])
    with pytest.raises(SickLeavePayConfigError, match='多档比例'):
        match_rule_band('continuous', [first, second], service_months=25, duration_days=Decimal('5'))
    with pytest.raises(SickLeavePayConfigError, match='不分时长档'):
        validate_rule_bands('none', [first])
    unrestricted = band(0, None, '0', None, '0')
    assert match_rule_band('none', validate_rule_bands('none', [unrestricted]), service_months=36) == unrestricted


@pytest.mark.asyncio
async def test_configuration_selects_day_and_latest_same_day_version(payroll_transactions):
    s = payroll_transactions
    first, change = date(2026, 11, 1), date(2026, 11, 15)
    async with s.factory() as db:
        code = await db.scalar(select(SiPolicy.code).join(
            EmployeeInsurance, EmployeeInsurance.policy_id == SiPolicy.id,
        ).where(EmployeeInsurance.employee_id == s.eid))
        assert code
        read = dict(employee_id=s.eid, policy_code=code, sick_day=first)
        with pytest.raises(SickLeavePayConfigError, match='薪资专员核定'):
            await resolve_sick_leave_pay_basis(db, **read)
        base = dict(employee_id=s.eid, effective_from=first, service_months=36, monthly_base=Decimal('8000'),
                    source='核对演示工龄和薪资档案', reason='合成配置', actor_id=s.aid)
        assessment = await save_employee_assessment(db, **base)
        with pytest.raises(SickLeavePayConfigError, match='HR 补齐'):
            await resolve_sick_leave_pay_basis(db, **read)
        rule = dict(policy_code=code, effective_from=first, duration_mode='none',
                    bands=[band(0, None, '0', None, '0.50')], reason='合成配置', actor_id=s.aid)
        original = await save_region_rule(db, **rule)
        future = await save_region_rule(db, **(rule | dict(effective_from=change, bands=[band(0, None, '0', None, '0.75')])))
        with pytest.raises(SickLeavePayConfigError, match='新的病假工资资料'):
            await save_employee_assessment(db, **base)
        corrected = await save_employee_assessment(db, **(base | dict(expected_version_id=assessment.id,
                                                                       monthly_base=Decimal('9000'))))
        old_day = await resolve_sick_leave_pay_basis(db, **read)
        changed_day = await resolve_sick_leave_pay_basis(db, **(read | dict(sick_day=change)))
        assert (old_day.assessment.id, old_day.assessment.monthly_base, old_day.rule.id, old_day.band.pay_ratio) == (
            corrected.id, Decimal('9000'), original.id, Decimal('0.50'),
        )
        assert changed_day.rule.id == future.id and changed_day.band.pay_ratio == Decimal('0.75')
        assert assessment.monthly_base == Decimal('8000')
